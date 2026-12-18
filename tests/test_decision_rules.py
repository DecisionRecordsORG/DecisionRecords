"""
The decision integrity rules, switched on for every channel (step 1b), in
decision_lifecycle.py itself (Community Edition).

Covers, at the level of the module:
1. Status rules: the allowed moves, 'superseded' never settable, a superseded
   decision with an active link does not move, a legacy superseded decision
   moves like an archived one and the entry says so, refusals name the current,
   requested and allowed statuses, the same status is a no-op (also twice).
2. Status at creation: proposed or accepted only.
3. Notes: required for AI clients, for people only when the organisation says so.
4. Authority (C): each value of status_change_authority, the provisional admin
   in a bootstrap organisation, creating as accepted, adding and removing a
   supersedes link.
5. Locked text (D): each value of accepted_text_policy.
6. The duplicate guard (59 and 61 seconds) and idempotency keys (repeat, after
   24 hours, the retention run clearing them without moving updated_at).
7. Removing links: a non-last supersedes link, deleting a superseding decision.
8. Readers: one page of history, related decisions and client names looked up
   in the decision's organisation only, and without a query per row.

The channel tests are in test_decision_rules_web.py and
test_decision_rules_channels.py.
"""
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

import decision_lifecycle as lifecycle
from decision_lifecycle import LifecycleError
from models import (
    db, ArchitectureDecision, DecisionHistory, DecisionRelationship, GlobalRole, MaturityState,
    Tenant, TenantMembership, TenantSettings, User, sync_decision_relationships,
)

WEB = lifecycle.CHANNEL_WEB
MCP = lifecycle.CHANNEL_MCP


def _entries(decision_id):
    return DecisionHistory.query.filter_by(decision_id=decision_id).order_by(DecisionHistory.id).all()


def _member(tenant, email, role=GlobalRole.USER):
    user = User(email=email, sso_domain=tenant.domain, auth_type='local', email_verified=True)
    user.set_name(first_name='Some', last_name='One')
    db.session.add(user)
    db.session.flush()
    db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=role))
    db.session.commit()
    return user


def _settings(tenant, **values):
    settings = TenantSettings.query.filter_by(tenant_id=tenant.id).first()
    if settings is None:
        settings = TenantSettings(tenant_id=tenant.id)
        db.session.add(settings)
    for name, value in values.items():
        setattr(settings, name, value)
    db.session.commit()
    return settings


def _create(tenant, actor, title='Use PostgreSQL', status='proposed', channel=WEB, **kwargs):
    outcome = lifecycle.create_decision(
        domain=tenant.domain, tenant_id=tenant.id, title=title, context='Context', decision='Decision',
        consequences='Consequences', status=status, actor=actor, channel=channel, **kwargs)
    db.session.commit()
    return outcome


def _at_status(tenant, actor, status, title=None):
    """A decision that has `status`, reached by the allowed moves."""
    decision = _create(tenant, actor, title=title or f'Decision {status} {datetime.now().timestamp()}',
                       allow_duplicate=True).decision
    if status == 'accepted':
        lifecycle.change_status(decision, 'accepted', actor=actor, channel=WEB)
    elif status == 'archived':
        lifecycle.change_status(decision, 'archived', actor=actor, channel=WEB)
    db.session.commit()
    return decision


def _supersede(newer, older, actor, channel=WEB, note=None):
    sync_decision_relationships(newer, [{'relationship_type': 'supersedes', 'target_decision_id': older.id}],
                                actor=actor, channel=channel, note=note)
    db.session.commit()


def _legacy_superseded(tenant, actor):
    """A decision marked superseded with no link (the web app allowed that before step 1b)."""
    decision = _create(tenant, actor, title='Legacy superseded', allow_duplicate=True).decision
    lifecycle.change_status(decision, 'superseded', actor=actor, channel=WEB, policy=lifecycle.CURRENT_POLICY)
    db.session.commit()
    return decision


# ---------------------------------------------------------------------------
# 1. Status rules
# ---------------------------------------------------------------------------

class TestEveryChannelUsesTheRules:

    @pytest.mark.parametrize('channel', ['web', 'slack', 'teams'])
    def test_people_get_the_strict_policy(self, channel):
        assert lifecycle.policy_for_channel(channel) is lifecycle.STRICT_POLICY

    @pytest.mark.parametrize('channel', ['mcp', 'api'])
    def test_ai_clients_get_the_strict_ai_policy(self, channel):
        policy = lifecycle.policy_for_channel(channel)
        assert policy is lifecycle.STRICT_AI_CLIENT_POLICY
        assert policy.require_note and policy.idempotency and policy.enforce_transitions

    def test_change_status_without_a_policy_uses_the_channels(self, session, sample_tenant, sample_user,
                                                               sample_membership):
        decision = _at_status(sample_tenant, sample_user, 'proposed')
        with pytest.raises(LifecycleError) as refused:
            lifecycle.change_status(decision, 'superseded', actor=sample_user, channel=WEB)
        assert refused.value.code == LifecycleError.SUPERSEDED_NOT_SETTABLE


class TestTransitions:

    @pytest.mark.parametrize('start,target', [
        ('proposed', 'accepted'), ('proposed', 'archived'),
        ('accepted', 'archived'), ('accepted', 'proposed'),
        ('archived', 'proposed'), ('archived', 'accepted'),
    ])
    def test_allowed_moves(self, session, sample_tenant, sample_user, sample_membership, start, target):
        decision = _at_status(sample_tenant, sample_user, start)
        outcome = lifecycle.change_status(decision, target, actor=sample_user, channel=WEB, note='Why')
        session.commit()
        assert outcome.changed and decision.status == target
        entry = _entries(decision.id)[-1]
        assert (entry.event_type, entry.previous_status, entry.new_status) == ('status_changed', start, target)
        assert entry.change_reason == 'Why'

    @pytest.mark.parametrize('channel', ['web', 'slack', 'teams', 'mcp', 'api'])
    def test_superseded_is_never_settable(self, session, sample_tenant, sample_user, sample_membership, channel):
        decision = _at_status(sample_tenant, sample_user, 'accepted')
        before = len(_entries(decision.id))
        with pytest.raises(LifecycleError) as refused:
            lifecycle.change_status(decision, 'superseded', actor=sample_user, channel=channel, note='n')
        assert refused.value.code == LifecycleError.SUPERSEDED_NOT_SETTABLE
        assert 'supersede' in refused.value.message and 'archived' in refused.value.message
        # It names where the decision is and where it may go
        assert refused.value.details == {'current': 'accepted', 'requested': 'superseded',
                                         'allowed': ['archived', 'proposed']}
        assert decision.status == 'accepted' and len(_entries(decision.id)) == before

    def test_superseded_with_an_active_link_does_not_move(self, session, sample_tenant, sample_user,
                                                          sample_membership):
        older = _at_status(sample_tenant, sample_user, 'accepted', 'Older')
        newer = _at_status(sample_tenant, sample_user, 'accepted', 'Newer')
        _supersede(newer, older, sample_user)
        for target in ('proposed', 'accepted', 'archived'):
            with pytest.raises(LifecycleError) as refused:
                lifecycle.change_status(older, target, actor=sample_user, channel=WEB)
            error = refused.value
            assert error.code == LifecycleError.IS_SUPERSEDED
            assert error.message.startswith(
                f'{older.get_display_id()} is superseded by {newer.get_display_id()}. Remove that link')
            assert error.details['superseded_by'] == newer.id
            assert error.details['current'] == 'superseded' and error.details['requested'] == target
            assert error.details['allowed'] == []
        assert older.status == 'superseded'

    def test_a_refused_move_names_current_requested_and_allowed(self, session, sample_tenant, sample_user,
                                                                 sample_membership):
        decision = _at_status(sample_tenant, sample_user, 'proposed')
        decision_id = decision.get_display_id()
        with pytest.raises(LifecycleError) as refused:
            # proposed -> proposed is a no-op, so test archived -> nothing invalid: use a direct check
            lifecycle._check_transition(decision, 'superseded', lifecycle.STRICT_POLICY)
        assert refused.value.code == LifecycleError.TRANSITION_NOT_ALLOWED
        assert refused.value.message == (f'{decision_id} is proposed; it cannot move to superseded. '
                                         'Allowed from here: accepted, archived.')
        assert refused.value.details == {'current': 'proposed', 'requested': 'superseded',
                                         'allowed': ['accepted', 'archived']}

    @pytest.mark.parametrize('bad', ['done', 'Accepted', '', None, 3])
    def test_invalid_status(self, session, sample_tenant, sample_user, sample_membership, bad):
        decision = _at_status(sample_tenant, sample_user, 'proposed')
        with pytest.raises(LifecycleError) as refused:
            lifecycle.change_status(decision, bad, actor=sample_user, channel=WEB)
        assert refused.value.code == LifecycleError.INVALID_STATUS
        assert refused.value.message == 'Invalid status. Must be one of: proposed, accepted, archived'

    def test_same_status_is_a_noop_twice(self, session, sample_tenant, sample_user, sample_membership):
        decision = _at_status(sample_tenant, sample_user, 'accepted')
        before = len(_entries(decision.id))
        updated_at = decision.updated_at
        for _ in range(2):
            outcome = lifecycle.change_status(decision, 'accepted', actor=sample_user, channel=MCP)
            session.commit()
            assert not outcome.changed and outcome.previous_status == 'accepted'
        assert len(_entries(decision.id)) == before
        assert decision.updated_at == updated_at

    def test_same_status_needs_no_note_or_authority(self, session, sample_tenant, sample_user,
                                                    sample_membership):
        decision = _at_status(sample_tenant, sample_user, 'accepted')
        _settings(sample_tenant, status_change_authority='stewards')
        outcome = lifecycle.change_status(decision, 'accepted', actor=sample_user, channel=MCP)
        assert outcome.changed is False


class TestLegacySuperseded:

    @pytest.mark.parametrize('target', ['proposed', 'accepted', 'archived'])
    def test_moves_like_an_archived_decision_and_the_entry_says_so(self, session, sample_tenant, sample_user,
                                                                   sample_membership, target):
        decision = _legacy_superseded(sample_tenant, sample_user)
        assert lifecycle.is_legacy_superseded(decision)
        assert lifecycle.allowed_next_statuses(decision) == ('proposed', 'accepted', 'archived')

        lifecycle.change_status(decision, target, actor=sample_user, channel=WEB, note='Cleaning up')
        session.commit()

        entry = _entries(decision.id)[-1]
        assert (entry.previous_status, entry.new_status) == ('superseded', target)
        assert entry.change_reason == 'Was superseded without a supersedes link. Cleaning up'
        assert lifecycle.stored_event_fields(entry)['superseded_without_link'] is True

    def test_without_a_note_the_entry_still_says_so(self, session, sample_tenant, sample_user,
                                                    sample_membership):
        decision = _legacy_superseded(sample_tenant, sample_user)
        lifecycle.change_status(decision, 'archived', actor=sample_user, channel=WEB)
        assert _entries(decision.id)[-1].change_reason == lifecycle.LEGACY_SUPERSEDED_NOTE

    def test_an_ordinary_change_is_not_marked(self, session, sample_tenant, sample_user, sample_membership):
        decision = _at_status(sample_tenant, sample_user, 'proposed')
        lifecycle.change_status(decision, 'accepted', actor=sample_user, channel=WEB, note='Agreed')
        assert lifecycle.stored_event_fields(_entries(decision.id)[-1])['superseded_without_link'] is False

    def test_a_long_note_is_cut_to_the_column(self, session, sample_tenant, sample_user, sample_membership):
        decision = _legacy_superseded(sample_tenant, sample_user)
        lifecycle.change_status(decision, 'archived', actor=sample_user, channel=WEB, note='x' * 500)
        reason = _entries(decision.id)[-1].change_reason
        assert len(reason) == 500 and reason.startswith(lifecycle.LEGACY_SUPERSEDED_NOTE)


# ---------------------------------------------------------------------------
# 2. Status at creation
# ---------------------------------------------------------------------------

class TestCreationStatus:

    @pytest.mark.parametrize('channel', ['web', 'slack', 'teams', 'mcp', 'api'])
    @pytest.mark.parametrize('status', ['archived', 'superseded', 'done'])
    def test_only_proposed_or_accepted(self, session, sample_tenant, sample_user, sample_membership,
                                       channel, status):
        with pytest.raises(LifecycleError) as refused:
            _create(sample_tenant, sample_user, status=status, channel=channel)
        assert refused.value.code == LifecycleError.INVALID_STATUS
        assert refused.value.message == 'Invalid status. A new decision must be one of: proposed, accepted'
        assert ArchitectureDecision.query.count() == 0

    @pytest.mark.parametrize('status', ['proposed', 'accepted'])
    def test_proposed_and_accepted_are_created(self, session, sample_tenant, sample_user, sample_membership,
                                               status):
        assert _create(sample_tenant, sample_user, status=status).decision.status == status


# ---------------------------------------------------------------------------
# 3. Notes
# ---------------------------------------------------------------------------

class TestNotes:

    @pytest.mark.parametrize('channel', ['mcp', 'api'])
    @pytest.mark.parametrize('note', [None, '', '   '])
    def test_ai_clients_must_give_a_note(self, session, sample_tenant, sample_user, sample_membership,
                                         channel, note):
        decision = _at_status(sample_tenant, sample_user, 'proposed')
        with pytest.raises(LifecycleError) as refused:
            lifecycle.change_status(decision, 'accepted', actor=sample_user, channel=channel, note=note)
        assert refused.value.code == LifecycleError.NOTE_REQUIRED
        assert decision.status == 'proposed'

    @pytest.mark.parametrize('channel', ['web', 'slack', 'teams'])
    def test_people_need_no_note_by_default(self, session, sample_tenant, sample_user, sample_membership,
                                            channel):
        decision = _at_status(sample_tenant, sample_user, 'proposed')
        assert lifecycle.change_status(decision, 'accepted', actor=sample_user, channel=channel).changed

    @pytest.mark.parametrize('channel', ['web', 'slack', 'teams'])
    def test_people_need_a_note_when_the_organisation_says_so(self, session, sample_tenant, sample_user,
                                                              sample_membership, channel):
        _settings(sample_tenant, status_change_note_required=True)
        decision = _at_status(sample_tenant, sample_user, 'proposed')
        with pytest.raises(LifecycleError) as refused:
            lifecycle.change_status(decision, 'accepted', actor=sample_user, channel=channel)
        assert refused.value.code == LifecycleError.NOTE_REQUIRED
        assert 'organisation' in refused.value.message
        assert lifecycle.change_status(decision, 'accepted', actor=sample_user, channel=channel,
                                       note='Agreed').changed

    def test_note_too_long(self, session, sample_tenant, sample_user, sample_membership):
        decision = _at_status(sample_tenant, sample_user, 'proposed')
        with pytest.raises(LifecycleError) as refused:
            lifecycle.change_status(decision, 'accepted', actor=sample_user, channel=WEB, note='x' * 501)
        assert refused.value.code == LifecycleError.NOTE_TOO_LONG

    def test_ai_supersede_needs_a_note_and_records_it(self, session, sample_tenant, sample_user,
                                                      sample_membership):
        older = _at_status(sample_tenant, sample_user, 'accepted', 'Older')
        newer = _at_status(sample_tenant, sample_user, 'accepted', 'Newer')
        with pytest.raises(LifecycleError) as refused:
            _supersede(newer, older, sample_user, channel=MCP)
        assert refused.value.code == LifecycleError.NOTE_REQUIRED
        session.rollback()
        _supersede(newer, older, sample_user, channel=MCP, note='Replaced after the review')
        entry = _entries(older.id)[-1]
        assert entry.event_type == 'superseded'
        assert entry.change_reason == f'Superseded by {newer.get_display_id()}: Replaced after the review'


# ---------------------------------------------------------------------------
# 4. Authority
# ---------------------------------------------------------------------------

@pytest.fixture
def people(session, sample_tenant):
    """A plain member, the decision's owner, a steward, an admin and a provisional admin."""
    return {
        'member': _member(sample_tenant, 'member@example.com'),
        'owner': _member(sample_tenant, 'owner@example.com'),
        'steward': _member(sample_tenant, 'steward@example.com', GlobalRole.STEWARD),
        'admin': _member(sample_tenant, 'admin@example.com', GlobalRole.ADMIN),
        'provisional': _member(sample_tenant, 'provisional@example.com', GlobalRole.PROVISIONAL_ADMIN),
    }


# Who may change a status under each value (the sample tenant is in its bootstrap state)
AUTHORITY = {
    'members': {'member', 'owner', 'steward', 'admin', 'provisional'},
    'owner_and_stewards': {'owner', 'steward', 'admin', 'provisional'},
    'stewards': {'steward', 'admin', 'provisional'},
}


class TestAuthority:

    def _owned(self, sample_tenant, people):
        # Created by an admin, who may name the owner under every setting
        decision = _create(sample_tenant, people['admin'], title='Owned', owner_id=people['owner'].id,
                           allow_duplicate=True).decision
        return decision

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    @pytest.mark.parametrize('who', ['member', 'owner', 'steward', 'admin', 'provisional'])
    @pytest.mark.parametrize('channel', ['web', 'slack', 'teams', 'mcp', 'api'])
    def test_status_change(self, session, sample_tenant, people, authority, who, channel):
        _settings(sample_tenant, status_change_authority=authority)
        decision = self._owned(sample_tenant, people)
        allowed = who in AUTHORITY[authority]
        rules = lifecycle.status_rules_for(decision, people[who], channel)
        assert rules['can_change_status'] is allowed
        if allowed:
            assert lifecycle.change_status(decision, 'accepted', actor=people[who], channel=channel,
                                           note='n').changed
        else:
            with pytest.raises(LifecycleError) as refused:
                lifecycle.change_status(decision, 'accepted', actor=people[who], channel=channel, note='n')
            assert refused.value.code == LifecycleError.NOT_PERMITTED
            assert 'Ask one of them' in refused.value.message
            assert rules['allowed_statuses'] == [] and rules['cannot_change_status_reason']

    def test_provisional_admin_counts_only_in_a_bootstrap_organisation(self, session, sample_tenant, people):
        _settings(sample_tenant, status_change_authority='stewards')
        sample_tenant.maturity_state = MaturityState.MATURE
        session.commit()
        decision = self._owned(sample_tenant, people)
        with pytest.raises(LifecycleError):
            lifecycle.change_status(decision, 'accepted', actor=people['provisional'], channel=WEB)
        assert lifecycle.change_status(decision, 'accepted', actor=people['admin'], channel=WEB).changed

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    @pytest.mark.parametrize('who', ['member', 'steward'])
    def test_creating_as_accepted(self, session, sample_tenant, people, authority, who):
        _settings(sample_tenant, status_change_authority=authority)
        if who in AUTHORITY[authority]:
            assert _create(sample_tenant, people[who], status='accepted').decision.status == 'accepted'
        else:
            with pytest.raises(LifecycleError) as refused:
                _create(sample_tenant, people[who], status='accepted')
            assert refused.value.code == LifecycleError.NOT_PERMITTED
        # Proposed stays open to every member
        assert _create(sample_tenant, people[who], title='Proposed one', status='proposed').created

    def test_naming_yourself_owner_does_not_let_you_create_as_accepted(self, session, sample_tenant, people):
        """Security review: 'as accepted' is judged with no owner, so a member who names
        themselves owner is refused (rewritten on purpose: it used to pass)."""
        _settings(sample_tenant, status_change_authority='owner_and_stewards')
        with pytest.raises(LifecycleError) as refused:
            _create(sample_tenant, people['member'], status='accepted', owner_id=people['member'].id)
        assert refused.value.code == LifecycleError.NOT_PERMITTED
        session.rollback()
        # Final review: naming yourself owner of a proposed decision is refused too under
        # 'owner_and_stewards' (the owner may accept it); without an owner it is open
        with pytest.raises(LifecycleError) as refused:
            _create(sample_tenant, people['member'], status='proposed', owner_id=people['member'].id)
        assert refused.value.code == LifecycleError.NOT_PERMITTED
        assert refused.value.details == {'action': 'change_owner'}
        session.rollback()
        assert _create(sample_tenant, people['member'], status='proposed').decision.status == 'proposed'

    @pytest.mark.parametrize('authority', sorted(AUTHORITY))
    def test_adding_and_removing_a_supersedes_link(self, session, sample_tenant, people, authority):
        _settings(sample_tenant, status_change_authority=authority)
        older = self._owned(sample_tenant, people)
        newer = _create(sample_tenant, people['member'], title='Newer', allow_duplicate=True).decision
        member = people['member']
        if 'member' in AUTHORITY[authority]:
            _supersede(newer, older, member)
            assert older.status == 'superseded'
            link = lifecycle.active_supersedes_links(older)[0]
            lifecycle.remove_relationship(link, actor=member, channel=WEB)
            session.commit()
            assert older.status == 'proposed'
        else:
            with pytest.raises(LifecycleError) as refused:
                _supersede(newer, older, member)
            assert refused.value.code == LifecycleError.NOT_PERMITTED
            session.rollback()
            assert db.session.get(ArchitectureDecision, older.id).status == 'proposed'
            # A steward adds it; the member cannot take it away
            _supersede(newer, older, people['steward'])
            link = lifecycle.active_supersedes_links(older)[0]
            with pytest.raises(LifecycleError):
                lifecycle.remove_relationship(link, actor=member, channel=WEB)
            session.rollback()
            assert db.session.get(ArchitectureDecision, older.id).status == 'superseded'

    def test_authority_is_over_the_superseded_decision(self, session, sample_tenant, people):
        """The member owns the older decision, so may supersede it even with a newer one owned by others."""
        _settings(sample_tenant, status_change_authority='owner_and_stewards')
        # A steward made the member the owner
        older = _create(sample_tenant, people['steward'], title='Mine', owner_id=people['member'].id).decision
        newer = self._owned(sample_tenant, people)
        _supersede(newer, older, people['member'])
        assert older.status == 'superseded'


# ---------------------------------------------------------------------------
# 5. Locked text
# ---------------------------------------------------------------------------

class TestLockedText:

    @pytest.mark.parametrize('policy', ['editable', 'locked'])
    @pytest.mark.parametrize('status', ['proposed', 'accepted', 'archived', 'superseded'])
    @pytest.mark.parametrize('field', ['title', 'context', 'decision', 'consequences'])
    def test_text_of_an_agreed_decision(self, session, sample_tenant, sample_user, sample_membership,
                                        policy, status, field):
        _settings(sample_tenant, accepted_text_policy=policy)
        if status == 'superseded':
            decision = _legacy_superseded(sample_tenant, sample_user)
        else:
            decision = _at_status(sample_tenant, sample_user, status)
        locked = policy == 'locked' and status != 'proposed'
        assert lifecycle.status_rules_for(decision, sample_user)['text_locked'] is locked
        if locked:
            with pytest.raises(LifecycleError) as refused:
                lifecycle.edit_decision(decision, {field: 'Changed'}, actor=sample_user, channel=WEB)
            assert refused.value.code == LifecycleError.TEXT_LOCKED
            assert refused.value.details == {'fields': [field]}
            if status == 'accepted':
                assert refused.value.message == (
                    f'{decision.get_display_id()} is accepted and locked. Reopen it to change it, '
                    'or record a new decision that supersedes it.')
        else:
            assert lifecycle.edit_decision(decision, {field: 'Changed'}, actor=sample_user, channel=WEB).changed

    def test_other_fields_stay_editable_when_locked(self, session, sample_tenant, sample_user,
                                                    sample_membership):
        _settings(sample_tenant, accepted_text_policy='locked')
        decision = _at_status(sample_tenant, sample_user, 'accepted')
        outcome = lifecycle.edit_decision(decision, {'decision_type': 'Policy'}, also_changed=['owner', 'spaces'],
                                          actor=sample_user, channel=WEB)
        assert outcome.changed_fields == ['decision_type', 'owner', 'spaces']

    def test_reopen_edit_accept(self, session, sample_tenant, sample_user, sample_membership):
        _settings(sample_tenant, accepted_text_policy='locked')
        decision = _at_status(sample_tenant, sample_user, 'accepted')
        lifecycle.change_status(decision, 'proposed', actor=sample_user, channel=WEB, note='Fix a typo')
        lifecycle.edit_decision(decision, {'title': 'Fixed'}, actor=sample_user, channel=WEB)
        lifecycle.change_status(decision, 'accepted', actor=sample_user, channel=WEB, note='Agreed again')
        session.commit()
        assert [e.event_type for e in _entries(decision.id)][-3:] == ['status_changed', 'edited', 'status_changed']


# ---------------------------------------------------------------------------
# 6. Duplicate guard and idempotency
# ---------------------------------------------------------------------------

def _age(decision, seconds, monkeypatch=None):
    """Make the decision `seconds` old; with `monkeypatch`, by a clock the test holds still.

    The duplicate guard compares against `lifecycle._now()`. With the real
    clock, 59 seconds left one second for the rest of the test, and a busy
    runner used it up (deploy pre-flight, 2026-12-18).
    """
    moment = datetime.now(timezone.utc)
    decision.created_at = (moment - timedelta(seconds=seconds)).replace(tzinfo=None)
    db.session.commit()
    if monkeypatch is not None:
        monkeypatch.setattr(lifecycle, '_now', lambda: moment)


class TestDuplicateGuard:

    @pytest.mark.parametrize('channel', ['web', 'slack', 'teams', 'mcp', 'api'])
    def test_same_title_within_a_minute_is_refused(self, session, sample_tenant, sample_user,
                                                   sample_membership, channel, monkeypatch):
        first = _create(sample_tenant, sample_user, title='Use PostgreSQL').decision
        _age(first, 59, monkeypatch)
        with pytest.raises(LifecycleError) as refused:
            _create(sample_tenant, sample_user, title='  use postgresql ', channel=channel)
        error = refused.value
        assert error.code == LifecycleError.DUPLICATE
        assert error.details == {'existing_id': first.id, 'existing_display_id': first.get_display_id()}
        assert error.message.startswith(f'{first.get_display_id()} with this title was created a moment ago')
        assert ArchitectureDecision.query.count() == 1

    def test_after_61_seconds_it_is_created(self, session, sample_tenant, sample_user, sample_membership,
                                            monkeypatch):
        first = _create(sample_tenant, sample_user, title='Use PostgreSQL').decision
        _age(first, 61, monkeypatch)
        assert _create(sample_tenant, sample_user, title='Use PostgreSQL').created

    def test_allow_duplicate(self, session, sample_tenant, sample_user, sample_membership):
        _create(sample_tenant, sample_user, title='Use PostgreSQL')
        assert _create(sample_tenant, sample_user, title='Use PostgreSQL', allow_duplicate=True).created

    def test_other_organisation_and_deleted_decisions_do_not_count(self, session, sample_tenant, sample_user,
                                                                   sample_membership):
        other = Tenant(domain='other.org', name='Other', status='active', maturity_state=MaturityState.BOOTSTRAP)
        session.add(other)
        session.commit()
        outsider = _member(other, 'someone@other.org')
        _create(other, outsider, title='Use PostgreSQL')
        first = _create(sample_tenant, sample_user, title='Use PostgreSQL').decision
        lifecycle.delete_decision(first, actor=sample_user, channel=WEB)
        session.commit()
        assert _create(sample_tenant, sample_user, title='Use PostgreSQL').created

    def test_every_create_locks_the_organisation(self, session, sample_tenant, sample_user, sample_membership,
                                                 monkeypatch):
        locked = []
        monkeypatch.setattr(lifecycle, '_lock_tenant', lambda tenant_id: locked.append(tenant_id))
        _create(sample_tenant, sample_user, title='One', channel=WEB)
        _create(sample_tenant, sample_user, title='Two', channel=WEB, allow_duplicate=True)
        assert locked == [sample_tenant.id, sample_tenant.id]


class TestIdempotency:

    def test_repeat_within_24_hours_returns_the_decision(self, session, sample_tenant, sample_user,
                                                         sample_membership):
        first = _create(sample_tenant, sample_user, channel=MCP, idempotency_key='key-1')
        again = _create(sample_tenant, sample_user, channel=MCP, idempotency_key='key-1', title='Other title')
        assert first.created and not again.created and not again.changed
        assert again.decision.id == first.decision.id
        assert ArchitectureDecision.query.count() == 1
        assert len(_entries(first.decision.id)) == 1

    def test_repeat_after_24_hours_creates_a_new_record(self, session, sample_tenant, sample_user,
                                                        sample_membership):
        first = _create(sample_tenant, sample_user, channel=MCP, idempotency_key='key-1').decision
        first.idempotency_key_at = (datetime.now(timezone.utc) - timedelta(hours=24, seconds=1)).replace(tzinfo=None)
        _age(first, 3600 * 25)
        updated_at = first.updated_at
        second = _create(sample_tenant, sample_user, channel=MCP, idempotency_key='key-1')
        assert second.created and second.decision.id != first.id
        session.refresh(first)
        assert first.idempotency_key is None and first.updated_at == updated_at
        assert second.decision.idempotency_key == 'key-1'

    def test_a_deleted_decision_is_not_returned(self, session, sample_tenant, sample_user, sample_membership):
        first = _create(sample_tenant, sample_user, channel=MCP, idempotency_key='key-1').decision
        lifecycle.delete_decision(first, actor=sample_user, channel=MCP)
        session.commit()
        second = _create(sample_tenant, sample_user, channel=MCP, idempotency_key='key-1', allow_duplicate=True)
        assert second.created and second.decision.id != first.id

    def test_keys_are_per_organisation(self, session, sample_tenant, sample_user, sample_membership):
        other = Tenant(domain='other.org', name='Other', status='active', maturity_state=MaturityState.BOOTSTRAP)
        session.add(other)
        session.commit()
        outsider = _member(other, 'someone@other.org')
        mine = _create(sample_tenant, sample_user, channel=MCP, idempotency_key='same').decision
        theirs = _create(other, outsider, channel=MCP, idempotency_key='same').decision
        assert mine.id != theirs.id

    def test_people_channels_ignore_a_key(self, session, sample_tenant, sample_user, sample_membership):
        decision = _create(sample_tenant, sample_user, channel=WEB, idempotency_key='key-1').decision
        assert decision.idempotency_key is None

    def test_too_long_key(self, session, sample_tenant, sample_user, sample_membership):
        with pytest.raises(LifecycleError) as refused:
            _create(sample_tenant, sample_user, channel=MCP, idempotency_key='k' * 201)
        assert refused.value.code == LifecycleError.INVALID_IDEMPOTENCY_KEY

    def test_retention_clears_old_keys_without_moving_updated_at(self, session, sample_tenant, sample_user,
                                                                 sample_membership):
        import retention
        old = _create(sample_tenant, sample_user, channel=MCP, idempotency_key='old').decision
        new = _create(sample_tenant, sample_user, channel=MCP, idempotency_key='new', title='New').decision
        old.idempotency_key_at = (datetime.now(timezone.utc) - timedelta(hours=25)).replace(tzinfo=None)
        session.commit()
        updated_at = old.updated_at

        assert retention.clear_expired_idempotency_keys() == 1
        session.expire_all()
        old = db.session.get(ArchitectureDecision, old.id)
        assert old.idempotency_key is None and old.idempotency_key_at is None
        assert old.updated_at == updated_at
        assert db.session.get(ArchitectureDecision, new.id).idempotency_key == 'new'

    def test_the_retention_run_clears_them_even_when_everything_is_held_back(
            self, session, sample_tenant, sample_user, sample_membership, monkeypatch):
        import retention
        old = _create(sample_tenant, sample_user, channel=MCP, idempotency_key='old').decision
        old.idempotency_key_at = (datetime.now(timezone.utc) - timedelta(days=3)).replace(tzinfo=None)
        session.commit()
        monkeypatch.setattr(retention, '_hold_reason', lambda *args: 'held back for the test')
        retention.run_retention('manual')
        session.expire_all()
        assert db.session.get(ArchitectureDecision, old.id).idempotency_key is None


# ---------------------------------------------------------------------------
# 7. Removing links
# ---------------------------------------------------------------------------

class TestRemovingLinks:

    def test_removing_a_non_last_supersedes_link_keeps_it_superseded(self, session, sample_tenant, sample_user,
                                                                     sample_membership):
        older = _at_status(sample_tenant, sample_user, 'accepted', 'Older')
        first = _at_status(sample_tenant, sample_user, 'accepted', 'First newer')
        second = _at_status(sample_tenant, sample_user, 'accepted', 'Second newer')
        _supersede(first, older, sample_user)
        # A second active link, as data from before the guard against it can hold
        session.add(DecisionRelationship(tenant_id=sample_tenant.id, source_decision_id=second.id,
                                         target_decision_id=older.id, relationship_type='supersedes',
                                         target_previous_status='superseded'))
        session.commit()

        link = lifecycle.find_relationship(first, older, 'supersedes')
        outcome = lifecycle.remove_relationship(link, actor=sample_user, channel=MCP, note='Wrong one')
        session.commit()
        assert outcome.target_restored is False
        assert older.status == 'superseded'
        assert link.deleted_at is not None
        assert _entries(first.id)[-1].event_type == 'relationship_changed'
        assert _entries(older.id)[-1].event_type == 'superseded'

        # The second link recorded 'superseded' as the status before it: the record
        # gets exactly that back (rewritten on purpose after the security review; it
        # used to become 'accepted', a status nobody gave it), and the entry says so
        last = lifecycle.find_relationship(second, older, 'supersedes')
        outcome = lifecycle.remove_relationship(last, actor=sample_user, channel=MCP, note='Undo')
        session.commit()
        assert outcome.target_restored and older.status == 'superseded'
        assert outcome.restored_status is None
        entry = _entries(older.id)[-1]
        assert entry.event_type == 'supersede_undone' and entry.change_reason.endswith(': Undo')
        assert (entry.previous_status, entry.new_status) == ('superseded', 'superseded')
        assert lifecycle.LEGACY_SUPERSEDED_KEPT in entry.change_reason
        assert lifecycle.is_legacy_superseded(older)

    def test_ai_must_give_a_note_to_remove_a_supersedes_link(self, session, sample_tenant, sample_user,
                                                             sample_membership):
        older = _at_status(sample_tenant, sample_user, 'accepted', 'Older')
        newer = _at_status(sample_tenant, sample_user, 'accepted', 'Newer')
        _supersede(newer, older, sample_user)
        link = lifecycle.find_relationship(newer, older, 'supersedes')
        with pytest.raises(LifecycleError) as refused:
            lifecycle.remove_relationship(link, actor=sample_user, channel=MCP)
        assert refused.value.code == LifecycleError.NOTE_REQUIRED
        assert older.status == 'superseded' and link.deleted_at is None

    def test_deleting_a_superseding_decision_restores_what_it_superseded(self, session, sample_tenant,
                                                                         sample_user, sample_membership):
        older = _at_status(sample_tenant, sample_user, 'accepted', 'Older')
        newer = _at_status(sample_tenant, sample_user, 'accepted', 'Newer')
        _supersede(newer, older, sample_user)

        lifecycle.delete_decision(newer, actor=sample_user, channel=WEB)
        session.commit()

        assert older.status == 'accepted'
        entry = _entries(older.id)[-1]
        assert entry.event_type == 'supersede_undone'
        assert entry.related_decision_id == newer.id
        assert entry.change_reason.endswith(lifecycle.SUPERSEDING_DELETED_NOTE)
        assert lifecycle.active_supersedes_links(older) == []

    def test_deleting_an_organisation_leaves_supersedes_alone(self, session, sample_tenant, sample_user,
                                                              sample_membership):
        older = _at_status(sample_tenant, sample_user, 'accepted', 'Older')
        newer = _at_status(sample_tenant, sample_user, 'accepted', 'Newer')
        _supersede(newer, older, sample_user)
        lifecycle.delete_decision(newer, actor=None, channel=lifecycle.CHANNEL_SYSTEM, undo_supersedes=False)
        session.commit()
        assert older.status == 'superseded'


# ---------------------------------------------------------------------------
# 8. Readers
# ---------------------------------------------------------------------------

def _count_queries():
    statements = []

    def before(conn, cursor, statement, *args):
        statements.append(statement)
    return statements, before


class TestReaders:

    def _history(self, sample_tenant, sample_user, changes=8):
        decision = _at_status(sample_tenant, sample_user, 'proposed')
        for index in range(changes):
            target = 'accepted' if decision.status == 'proposed' else 'proposed'
            lifecycle.change_status(decision, target, actor=sample_user, channel=WEB, note=f'#{index}')
            db.session.commit()
        return decision

    @pytest.mark.parametrize('offset,limit', [(0, 3), (2, 3), (3, 20), (8, 5), (20, 5)])
    def test_a_page_matches_the_whole_history(self, session, sample_tenant, sample_user, sample_membership,
                                              offset, limit):
        decision = self._history(sample_tenant, sample_user)
        # Older rows (before 2.10.0) are derived from their neighbours
        session.execute(sa.update(DecisionHistory.__table__).where(
            DecisionHistory.__table__.c.decision_id == decision.id).values(event_type=None))
        session.commit()
        session.expire_all()

        whole = lifecycle.describe_history(decision)
        page, events, total = lifecycle.history_page(decision, offset=offset, limit=limit)
        newest_first = sorted(whole, key=lambda i: -i)
        assert total == 9
        assert [row.id for row in page] == newest_first[offset:offset + limit]
        for row in page:
            assert events[row.id] == whole[row.id]

    def test_page_reads_only_what_it_needs(self, session, sample_tenant, sample_user, sample_membership):
        decision = self._history(sample_tenant, sample_user, changes=30)
        statements, before = _count_queries()
        sa.event.listen(db.engine, 'before_cursor_execute', before)
        try:
            page, _, _ = lifecycle.history_page(decision, offset=5, limit=3)
        finally:
            sa.event.remove(db.engine, 'before_cursor_execute', before)
        assert len(page) == 3
        # a count and one page query (plus the decision's own prefix at most)
        assert len([s for s in statements if 'decision_history' in s]) == 2

    def test_related_decisions_are_looked_up_once_not_per_row(self, session, sample_tenant, sample_user,
                                                              sample_membership):
        older = _at_status(sample_tenant, sample_user, 'accepted', 'Older')
        for index in range(5):
            newer = _at_status(sample_tenant, sample_user, 'accepted', f'Newer {index}')
            _supersede(newer, older, sample_user)
            link = lifecycle.find_relationship(newer, older, 'supersedes')
            lifecycle.remove_relationship(link, actor=sample_user, channel=WEB)
            session.commit()
        session.expire_all()
        older = db.session.get(ArchitectureDecision, older.id)
        rows = lifecycle.ordered_history(older.id)
        statements, before = _count_queries()
        sa.event.listen(db.engine, 'before_cursor_execute', before)
        try:
            events = lifecycle.describe_history(older, rows)
        finally:
            sa.event.remove(db.engine, 'before_cursor_execute', before)
        assert sum(1 for e in events.values() if e['related_decision']) == 10
        assert len([s for s in statements if 'FROM architecture_decisions' in s]) == 1
        assert all(e['related_decision']['display_id'] for e in events.values() if e['related_decision'])

    def test_related_decision_of_another_organisation_is_not_named(self, session, sample_tenant, sample_user,
                                                                   sample_membership):
        other = Tenant(domain='other.org', name='Other', status='active', maturity_state=MaturityState.BOOTSTRAP)
        session.add(other)
        session.commit()
        foreign = _create(other, _member(other, 'x@other.org'), title='Foreign').decision
        assert lifecycle._related(foreign.id, sample_tenant.id) == {'id': foreign.id, 'display_id': None}
        assert lifecycle._related(foreign.id, other.id)['display_id'] == foreign.get_display_id()

    def test_api_key_name_is_looked_up_in_the_organisation_only(self, session, sample_tenant, sample_user,
                                                                sample_membership):
        from models import AIApiKey
        other = Tenant(domain='other.org', name='Other', status='active', maturity_state=MaturityState.BOOTSTRAP)
        session.add(other)
        session.commit()
        key = AIApiKey(user_id=sample_user.id, tenant_id=other.id, name='Their key', key_hash='h' * 64,
                       key_prefix='adr_xxxx', scopes=['read'])
        session.add(key)
        session.commit()
        assert lifecycle._api_key_name(key.id, other.id) == 'Their key'
        assert lifecycle._api_key_name(key.id, sample_tenant.id) is None
        assert lifecycle.client_name('api_key', key.id, sample_tenant.id) == lifecycle.UNNAMED_CLIENT
