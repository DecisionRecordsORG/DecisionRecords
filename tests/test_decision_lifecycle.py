"""
decision_lifecycle.py: the one module that creates a decision, changes its
status, edits its text and records deletion and restoration (Community Edition).

Covers:
1. Each function writes exactly one history entry with the event fields, and
   nothing when nothing changes.
2. The module flushes and never commits: the caller's rollback undoes it.
3. Supersede and its undo through sync_decision_relationships.
4. The rules are policy switches; every channel uses them from step 1b (the
   old policies are kept only to show what changed).
5. Event fields for history rows written before 2.10.0 are derived when read
   and never written back.
6. The append-only guard on decision history.

They use the shared `app` fixture, so CI also runs them on PostgreSQL.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

import decision_lifecycle as lifecycle
from decision_lifecycle import LifecycleError
from models import (
    db, ArchitectureDecision, DecisionHistory, DecisionRelationship, GlobalRole, HistoryIsAppendOnly,
    TenantMembership, TenantSettings, User, save_history, sync_decision_relationships,
)


def _entries(decision_id):
    return DecisionHistory.query.filter_by(decision_id=decision_id).order_by(DecisionHistory.id).all()


def _create(tenant, actor, title='Use PostgreSQL', status='proposed', **kwargs):
    kwargs.setdefault('channel', lifecycle.CHANNEL_WEB)
    return lifecycle.create_decision(
        domain=tenant.domain, tenant_id=tenant.id, title=title, context='Context', decision='Decision',
        consequences='Consequences', status=status, actor=actor, **kwargs)


def _member(tenant, email, role=GlobalRole.USER):
    user = User(email=email, sso_domain=tenant.domain, auth_type='local', email_verified=True)
    user.set_name(first_name='Some', last_name='One')
    db.session.add(user)
    db.session.flush()
    db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=role))
    db.session.commit()
    return user


# ---------------------------------------------------------------------------
# Creating
# ---------------------------------------------------------------------------

class TestCreate:

    def test_create_numbers_the_decision_and_writes_a_created_entry(self, session, sample_tenant, sample_user):
        outcome = _create(sample_tenant, sample_user, client_ref=lifecycle.ClientRef('api_key', 7),
                          channel=lifecycle.CHANNEL_API)
        session.commit()

        decision = outcome.decision
        assert outcome.created and outcome.changed
        assert decision.decision_number == 1
        assert decision.created_by_id == decision.updated_by_id == sample_user.id
        [entry] = _entries(decision.id)
        assert entry.event_type == 'created'
        assert entry.previous_status is None
        assert entry.new_status == 'proposed'
        assert entry.changed_fields is None
        assert entry.channel == 'api'
        assert (entry.client_ref_kind, entry.client_ref_id) == ('api_key', 7)
        # For `created` the snapshot is the record as created
        assert (entry.title, entry.status, entry.decision_text) == ('Use PostgreSQL', 'proposed', 'Decision')
        assert entry.changed_by_id == sample_user.id

    def test_next_number_follows_the_highest_in_the_tenant_or_domain(self, session, sample_tenant, sample_user):
        _create(sample_tenant, sample_user)
        # A decision of the same domain stored without a tenant id (before 1.5) still counts
        session.add(ArchitectureDecision(title='Old', context='', decision='', consequences='',
                                         domain=sample_tenant.domain, decision_number=9))
        session.commit()
        assert _create(sample_tenant, sample_user, title='Next').decision.decision_number == 10

    def test_create_can_leave_updated_by_empty_and_take_a_creation_time(self, session, sample_tenant, sample_user):
        when = datetime(2026, 1, 2, 3, 4, 5)
        decision = _create(sample_tenant, sample_user, record_updated_by=False, created_at=when,
                           channel=lifecycle.CHANNEL_TEAMS).decision
        session.commit()
        assert decision.updated_by_id is None
        assert decision.created_at.replace(tzinfo=None) == when

    def test_create_without_an_actor(self, session, sample_tenant):
        decision = _create(sample_tenant, None, channel=lifecycle.CHANNEL_TEAMS).decision
        session.commit()
        assert decision.created_by_id is None
        assert _entries(decision.id)[0].changed_by_id is None

    def test_create_refuses_an_unknown_status(self, session, sample_tenant, sample_user):
        with pytest.raises(LifecycleError) as refused:
            _create(sample_tenant, sample_user, status='done')
        assert refused.value.code == LifecycleError.INVALID_STATUS
        assert ArchitectureDecision.query.count() == 0

    def test_create_refuses_an_unknown_channel(self, session, sample_tenant, sample_user):
        with pytest.raises(ValueError):
            _create(sample_tenant, sample_user, channel='fax')

    def test_the_module_never_commits(self, session, sample_tenant, sample_user):
        _create(sample_tenant, sample_user)
        session.rollback()
        assert ArchitectureDecision.query.count() == 0
        assert DecisionHistory.query.count() == 0

    def test_creation_status_before_and_after_step_1b(self, session, sample_tenant, sample_user):
        """Step 1b: every channel creates as proposed or accepted only. The old policy
        (CURRENT_POLICY, no longer used by any channel) accepted all four statuses."""
        for status in ArchitectureDecision.VALID_STATUSES:
            outcome = _create(sample_tenant, sample_user, title=status, status=status,
                              policy=lifecycle.CURRENT_POLICY)
            assert outcome.decision.status == status
        for channel in lifecycle.CHANNELS:
            for status in ('archived', 'superseded'):
                with pytest.raises(LifecycleError):
                    _create(sample_tenant, sample_user, title=f'{channel}-{status}', status=status, channel=channel)


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

class TestChangeStatus:

    def test_status_change_writes_one_entry_with_the_event_fields(self, session, sample_decision, sample_user):
        outcome = lifecycle.change_status(sample_decision, 'accepted', actor=sample_user,
                                          channel=lifecycle.CHANNEL_SLACK, note='Agreed')
        session.commit()

        assert outcome.changed and outcome.status_changed and outcome.previous_status == 'proposed'
        [entry] = _entries(sample_decision.id)
        assert entry.event_type == 'status_changed'
        assert (entry.previous_status, entry.new_status) == ('proposed', 'accepted')
        assert json.loads(entry.changed_fields) == []
        assert entry.channel == 'slack'
        assert entry.change_reason == 'Agreed'
        assert entry.status == 'proposed', 'the snapshot is the state before'
        assert sample_decision.status == 'accepted'
        assert sample_decision.updated_by_id == sample_user.id

    def test_the_same_status_writes_nothing(self, session, sample_decision, sample_user):
        outcome = lifecycle.change_status(sample_decision, 'proposed', actor=sample_user,
                                          channel=lifecycle.CHANNEL_WEB)
        assert not outcome.changed
        assert _entries(sample_decision.id) == []

    def test_ai_channels_cannot_set_superseded_people_can(self, session, sample_decision, sample_user):
        with pytest.raises(LifecycleError) as refused:
            lifecycle.change_status(sample_decision, 'superseded', actor=sample_user, channel=lifecycle.CHANNEL_MCP)
        assert refused.value.code == LifecycleError.SUPERSEDED_NOT_SETTABLE
        assert _entries(sample_decision.id) == []

        # Step 1b: people cannot set it either (before, web, Slack and Teams could)
        for channel in (lifecycle.CHANNEL_WEB, lifecycle.CHANNEL_SLACK, lifecycle.CHANNEL_TEAMS):
            assert lifecycle.policy_for_channel(channel) is lifecycle.STRICT_POLICY
            with pytest.raises(LifecycleError):
                lifecycle.change_status(sample_decision, 'superseded', actor=sample_user, channel=channel)
        # The old policy, kept for comparison, could
        lifecycle.change_status(sample_decision, 'superseded', actor=sample_user, channel=lifecycle.CHANNEL_WEB,
                                policy=lifecycle.CURRENT_POLICY)
        assert sample_decision.status == 'superseded'

    @pytest.mark.parametrize('status', ['done', '', None, 3, 'ACCEPTED'])
    def test_invalid_status_is_refused(self, session, sample_decision, sample_user, status):
        with pytest.raises(LifecycleError) as refused:
            lifecycle.change_status(sample_decision, status, actor=sample_user, channel=lifecycle.CHANNEL_WEB)
        assert refused.value.code == LifecycleError.INVALID_STATUS
        assert 'Invalid status. Must be one of:' in refused.value.message


# ---------------------------------------------------------------------------
# Editing
# ---------------------------------------------------------------------------

class TestEdit:

    def test_text_edit_is_edited_with_the_changed_fields(self, session, sample_decision, sample_user):
        outcome = lifecycle.edit_decision(
            sample_decision, {'title': 'New title', 'context': sample_decision.context, 'consequences': 'More'},
            actor=sample_user, channel=lifecycle.CHANNEL_WEB, note='Clarified')
        session.commit()

        assert outcome.event_type == 'edited' and not outcome.status_changed
        [entry] = _entries(sample_decision.id)
        assert entry.event_type == 'edited'
        assert json.loads(entry.changed_fields) == ['title', 'consequences']
        assert entry.previous_status is None and entry.new_status is None
        assert entry.title == 'Test Decision'
        assert sample_decision.title == 'New title'

    def test_text_and_status_together_is_a_status_change_listing_the_text(self, session, sample_decision, sample_user):
        outcome = lifecycle.edit_decision(sample_decision, {'decision': 'Changed', 'status': 'accepted'},
                                          actor=sample_user, channel=lifecycle.CHANNEL_WEB)
        session.commit()

        assert outcome.status_changed
        [entry] = _entries(sample_decision.id)
        assert entry.event_type == 'status_changed'
        assert (entry.previous_status, entry.new_status) == ('proposed', 'accepted')
        assert json.loads(entry.changed_fields) == ['decision']

    def test_relationships_only_is_a_relationship_change(self, session, sample_decision, sample_user):
        outcome = lifecycle.edit_decision(sample_decision, {}, also_changed=['relationships'],
                                          actor=sample_user, channel=lifecycle.CHANNEL_WEB)
        assert outcome.event_type == 'relationship_changed'

    def test_owner_and_spaces_are_listed(self, session, sample_decision, sample_user):
        lifecycle.edit_decision(sample_decision, {'decision_type': 'Policy'}, also_changed=['spaces', 'owner'],
                                actor=sample_user, channel=lifecycle.CHANNEL_WEB)
        assert json.loads(_entries(sample_decision.id)[0].changed_fields) == ['decision_type', 'owner', 'spaces']

    def test_no_change_writes_nothing(self, session, sample_decision, sample_user):
        outcome = lifecycle.edit_decision(sample_decision, {'title': sample_decision.title, 'status': 'proposed'},
                                          actor=sample_user, channel=lifecycle.CHANNEL_WEB)
        assert not outcome.changed
        assert _entries(sample_decision.id) == []

    def test_unknown_fields_are_refused(self, session, sample_decision, sample_user):
        with pytest.raises(ValueError):
            lifecycle.edit_decision(sample_decision, {'domain': 'x'}, actor=sample_user, channel='web')
        with pytest.raises(ValueError):
            lifecycle.edit_decision(sample_decision, {}, also_changed=['colour'], actor=sample_user, channel='web')


# ---------------------------------------------------------------------------
# Supersede, delete, restore
# ---------------------------------------------------------------------------

class TestSupersedeDeleteRestore:

    def test_supersede_and_undo_write_entries_on_the_older_decision(self, session, sample_tenant, sample_user):
        older = _create(sample_tenant, sample_user, title='Older', status='accepted').decision
        newer = _create(sample_tenant, sample_user, title='Newer').decision
        session.commit()

        sync_decision_relationships(newer, [{'relationship_type': 'supersedes', 'target_decision_id': older.id}],
                                    actor=sample_user, channel=lifecycle.CHANNEL_MCP,
                                    client_ref=lifecycle.ClientRef('oauth_grant', 3), note='Replaced')
        session.commit()
        superseded = _entries(older.id)[-1]
        assert older.status == 'superseded'
        assert superseded.event_type == 'superseded'
        assert (superseded.previous_status, superseded.new_status) == ('accepted', 'superseded')
        assert superseded.related_decision_id == newer.id
        assert superseded.channel == 'mcp'
        assert (superseded.client_ref_kind, superseded.client_ref_id) == ('oauth_grant', 3)
        assert superseded.change_reason.startswith('Superseded by ')

        sync_decision_relationships(newer, [], actor=sample_user, channel=lifecycle.CHANNEL_WEB)
        session.commit()
        undone = _entries(older.id)[-1]
        assert older.status == 'accepted'
        assert undone.event_type == 'supersede_undone'
        assert (undone.previous_status, undone.new_status) == ('superseded', 'accepted')
        assert undone.related_decision_id == newer.id
        assert undone.change_reason.startswith('Restored after removing superseding relationship from ')
        assert [e.event_type for e in _entries(older.id)] == ['created', 'superseded', 'supersede_undone']

    def test_delete_and_restore(self, session, sample_decision, admin_user):
        now = datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)
        lifecycle.delete_decision(sample_decision, actor=admin_user, channel=lifecycle.CHANNEL_WEB, now=now)
        session.commit()
        assert sample_decision.deleted_at.replace(tzinfo=None) == now.replace(tzinfo=None)
        assert sample_decision.deleted_by_id == admin_user.id
        assert sample_decision.deletion_expires_at.replace(tzinfo=None) == (now + timedelta(days=30)).replace(tzinfo=None)

        lifecycle.restore_decision(sample_decision)
        session.commit()
        assert sample_decision.deleted_at is None and sample_decision.deleted_by_id is None
        deleted, restored = _entries(sample_decision.id)
        assert (deleted.event_type, deleted.channel, deleted.previous_status) == ('deleted', 'web', 'proposed')
        assert (restored.event_type, restored.channel, restored.changed_by_id) == ('restored', 'system', None)


# ---------------------------------------------------------------------------
# The stricter rules: present, off by default, working when on
# ---------------------------------------------------------------------------

class TestPolicyHooks:

    def test_every_channel_uses_the_rules(self):
        """Step 1b: was test_every_channel_uses_todays_rules (every switch off)."""
        for channel in lifecycle.CHANNELS:
            policy = lifecycle.policy_for_channel(channel)
            assert policy.enforce_transitions
            assert policy.use_tenant_settings
            assert policy.duplicate_guard_seconds == 60
            assert policy.require_note is policy.idempotency is (channel in lifecycle.AI_CHANNELS)

    def test_transitions(self, session, sample_decision, sample_user):
        sample_decision.status = 'archived'
        session.commit()
        lifecycle.change_status(sample_decision, 'accepted', actor=sample_user, channel='web',
                                policy=lifecycle.STRICT_POLICY)
        with pytest.raises(LifecycleError) as refused:
            lifecycle.change_status(sample_decision, 'superseded', actor=sample_user, channel='web',
                                    policy=lifecycle.STRICT_POLICY)
        assert refused.value.code == LifecycleError.SUPERSEDED_NOT_SETTABLE

    def test_a_superseded_decision_with_a_link_cannot_move(self, session, sample_tenant, sample_user):
        older = _create(sample_tenant, sample_user, title='Older', status='accepted').decision
        newer = _create(sample_tenant, sample_user, title='Newer').decision
        sync_decision_relationships(newer, [{'relationship_type': 'supersedes', 'target_decision_id': older.id}],
                                    actor=sample_user, channel='web')
        session.commit()

        with pytest.raises(LifecycleError) as refused:
            lifecycle.change_status(older, 'accepted', actor=sample_user, channel='web',
                                    policy=lifecycle.STRICT_POLICY)
        assert refused.value.code == LifecycleError.IS_SUPERSEDED
        assert 'Remove that link' in refused.value.message
        # The old policy (before step 1b) let it move
        lifecycle.change_status(older, 'accepted', actor=sample_user, channel='web', policy=lifecycle.CURRENT_POLICY)
        assert older.status == 'accepted'

    def test_a_legacy_superseded_decision_without_a_link_may_move(self, session, sample_decision, sample_user):
        sample_decision.status = 'superseded'
        session.commit()
        assert lifecycle.allowed_next_statuses(sample_decision) == ('proposed', 'accepted', 'archived')
        lifecycle.change_status(sample_decision, 'archived', actor=sample_user, channel='web',
                                policy=lifecycle.STRICT_POLICY)
        assert sample_decision.status == 'archived'

    def test_note_required_for_ai_clients_and_by_setting(self, session, sample_decision, sample_user, sample_tenant):
        with pytest.raises(LifecycleError) as refused:
            lifecycle.change_status(sample_decision, 'accepted', actor=sample_user, channel='mcp',
                                    policy=lifecycle.STRICT_AI_CLIENT_POLICY)
        assert refused.value.code == LifecycleError.NOTE_REQUIRED

        # People: optional unless the organisation requires it
        settings = TenantSettings(tenant_id=sample_tenant.id, status_change_note_required=True)
        session.add(settings)
        session.commit()
        with pytest.raises(LifecycleError):
            lifecycle.change_status(sample_decision, 'accepted', actor=sample_user, channel='web',
                                    policy=lifecycle.STRICT_POLICY)
        lifecycle.change_status(sample_decision, 'accepted', actor=sample_user, channel='web',
                                policy=lifecycle.STRICT_POLICY, note='Agreed')
        assert sample_decision.status == 'accepted'

    @pytest.mark.parametrize('authority, role, owner, allowed', [
        ('members', GlobalRole.USER, False, True),
        ('owner_and_stewards', GlobalRole.USER, False, False),
        ('owner_and_stewards', GlobalRole.USER, True, True),
        ('owner_and_stewards', GlobalRole.STEWARD, False, True),
        ('stewards', GlobalRole.USER, True, False),
        ('stewards', GlobalRole.ADMIN, False, True),
        ('stewards', GlobalRole.PROVISIONAL_ADMIN, False, True),  # the tenant is in its bootstrap state
    ])
    def test_authority(self, session, sample_tenant, sample_decision, authority, role, owner, allowed):
        actor = _member(sample_tenant, f'{role.value}-{owner}@example.com', role)
        if owner:
            sample_decision.owner_id = actor.id
        session.add(TenantSettings(tenant_id=sample_tenant.id, status_change_authority=authority))
        session.commit()

        assert lifecycle.may_change_status(sample_decision, actor) is allowed
        if allowed:
            lifecycle.change_status(sample_decision, 'accepted', actor=actor, channel='web',
                                    policy=lifecycle.STRICT_POLICY)
        else:
            with pytest.raises(LifecycleError) as refused:
                lifecycle.change_status(sample_decision, 'accepted', actor=actor, channel='web',
                                        policy=lifecycle.STRICT_POLICY)
            assert refused.value.code == LifecycleError.NOT_PERMITTED
            # The old policy (before step 1b) let anyone
            lifecycle.change_status(sample_decision, 'accepted', actor=actor, channel='web',
                                    policy=lifecycle.CURRENT_POLICY)

    def test_settings_default_without_a_row_or_with_nulls(self, session, sample_decision, sample_tenant):
        expected = {'status_change_authority': 'members', 'status_change_note_required': False,
                    'accepted_text_policy': 'editable'}
        assert lifecycle.tenant_settings_for(sample_decision) == expected
        session.add(TenantSettings(tenant_id=sample_tenant.id, status_change_authority=None,
                                   status_change_note_required=None, accepted_text_policy=None))
        session.commit()
        assert lifecycle.tenant_settings_for(sample_decision) == expected

    def test_locked_text(self, session, sample_decision, sample_user, sample_tenant):
        sample_decision.status = 'accepted'
        session.add(TenantSettings(tenant_id=sample_tenant.id, accepted_text_policy='locked'))
        session.commit()

        with pytest.raises(LifecycleError) as refused:
            lifecycle.edit_decision(sample_decision, {'title': 'Changed'}, actor=sample_user, channel='web',
                                    policy=lifecycle.STRICT_POLICY)
        assert refused.value.code == LifecycleError.TEXT_LOCKED
        assert 'Reopen it' in refused.value.message
        # Owner, spaces, type and relationships stay editable
        lifecycle.edit_decision(sample_decision, {'decision_type': 'Policy'}, also_changed=['owner'],
                                actor=sample_user, channel='web', policy=lifecycle.STRICT_POLICY)
        # The old policy (before step 1b) did not lock
        lifecycle.edit_decision(sample_decision, {'title': 'Changed'}, actor=sample_user, channel='web',
                                policy=lifecycle.CURRENT_POLICY)
        assert sample_decision.title == 'Changed'

    def test_duplicate_guard(self, session, sample_tenant, sample_user):
        first = _create(sample_tenant, sample_user, title='Hire a nurse').decision
        session.commit()

        with pytest.raises(LifecycleError) as refused:
            _create(sample_tenant, sample_user, title='  hire a NURSE ', policy=lifecycle.STRICT_POLICY)
        assert refused.value.code == LifecycleError.DUPLICATE
        assert refused.value.details['existing_id'] == first.id
        assert _create(sample_tenant, sample_user, title='Hire a nurse', policy=lifecycle.STRICT_POLICY,
                       allow_duplicate=True).created
        # The old policy (before step 1b) had no guard
        assert _create(sample_tenant, sample_user, title='Hire a nurse', policy=lifecycle.CURRENT_POLICY).created

    def test_idempotency_key(self, session, sample_tenant, sample_user):
        policy = lifecycle.STRICT_AI_CLIENT_POLICY
        first = _create(sample_tenant, sample_user, idempotency_key='k-1', policy=policy, channel='mcp')
        session.commit()
        again = _create(sample_tenant, sample_user, idempotency_key='k-1', policy=policy, channel='mcp')

        assert first.created and not again.created
        assert again.decision.id == first.decision.id
        assert ArchitectureDecision.query.count() == 1
        assert first.decision.idempotency_key == 'k-1' and first.decision.idempotency_key_at is not None

    def test_idempotency_key_is_unique_per_tenant_in_the_database(self, session, sample_tenant, sample_user):
        for title in ('One', 'Two'):
            session.add(ArchitectureDecision(title=title, context='', decision='', consequences='',
                                             domain=sample_tenant.domain, tenant_id=sample_tenant.id,
                                             idempotency_key='same'))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
        # Without a key there is no limit
        for title in ('One', 'Two'):
            session.add(ArchitectureDecision(title=title, context='', decision='', consequences='',
                                             domain=sample_tenant.domain, tenant_id=sample_tenant.id))
        session.commit()


# ---------------------------------------------------------------------------
# Reading: old rows are derived, never written back
# ---------------------------------------------------------------------------

class TestOldRowsAreDerived:

    def _legacy(self, decision, reason, user, at):
        entry = save_history(decision, reason, user)
        entry.changed_at = at
        return entry

    def test_each_old_row_is_compared_with_the_next_and_the_newest_with_the_record(
            self, session, sample_decision, sample_user):
        base = datetime(2026, 1, 1, 9, 0, 0)
        first = self._legacy(sample_decision, 'Edit', sample_user, base)
        sample_decision.context = 'New context'
        session.flush()
        second = self._legacy(sample_decision, None, sample_user, base + timedelta(hours=1))
        sample_decision.status = 'accepted'
        session.flush()
        third = self._legacy(sample_decision, 'Updated relationship relates_to to ADR-002', sample_user,
                             base + timedelta(hours=2))
        session.flush()
        fourth = self._legacy(sample_decision, 'Owner changed', sample_user, base + timedelta(hours=3))
        session.commit()

        events = lifecycle.describe_history(sample_decision)

        assert events[first.id]['event_type'] == 'edited'
        assert events[first.id]['changed_fields'] == ['context']
        assert events[second.id]['event_type'] == 'status_changed'
        assert (events[second.id]['previous_status'], events[second.id]['new_status']) == ('proposed', 'accepted')
        assert events[third.id]['event_type'] == 'relationship_changed'
        assert events[third.id]['changed_fields'] == ['relationships']
        assert events[fourth.id]['event_type'] == 'edited'
        assert events[fourth.id]['details_recorded'] is False
        assert all(event['derived'] for event in events.values())
        assert all(event['channel'] is None for event in events.values())

        session.expire_all()
        assert all(row.event_type is None and row.changed_fields is None
                   for row in DecisionHistory.query.all()), 'derived values are never written back'

    def test_same_time_rows_are_ordered_by_id(self, session, sample_decision, sample_user):
        at = datetime(2026, 1, 1, 9, 0, 0)
        first = self._legacy(sample_decision, None, sample_user, at)
        sample_decision.title = 'Renamed'
        session.flush()
        second = self._legacy(sample_decision, None, sample_user, at)
        session.commit()

        events = lifecycle.describe_history(sample_decision)
        assert events[first.id]['changed_fields'] == ['title']
        assert events[second.id]['changed_fields'] == []

    def test_old_supersede_rows_are_recognised_by_their_reason(self, session, sample_decision, sample_user):
        at = datetime(2026, 1, 1, 9, 0, 0)
        row = self._legacy(sample_decision, 'Superseded by ADR-002', sample_user, at)
        sample_decision.status = 'superseded'
        session.flush()
        undo = self._legacy(sample_decision, 'Restored after removing superseding relationship from ADR-002',
                            sample_user, at + timedelta(minutes=1))
        sample_decision.status = 'proposed'
        session.commit()

        events = lifecycle.describe_history(sample_decision)
        assert events[row.id]['event_type'] == 'superseded'
        assert events[undo.id]['event_type'] == 'supersede_undone'

    def test_an_old_row_followed_by_a_new_one_is_compared_with_it(self, session, sample_decision, sample_user):
        old = self._legacy(sample_decision, None, sample_user, datetime(2026, 1, 1, 9, 0, 0))
        sample_decision.title = 'Renamed'
        session.flush()
        lifecycle.change_status(sample_decision, 'accepted', actor=sample_user, channel='web')
        session.commit()

        events = lifecycle.describe_history(sample_decision)
        assert events[old.id]['changed_fields'] == ['title']
        assert events[old.id]['previous_status'] is None, 'the status moved in the next event, not this one'
        new = _entries(sample_decision.id)[-1]
        assert events[new.id]['derived'] is False and events[new.id]['event_type'] == 'status_changed'

    def test_readers_return_the_fields(self, session, sample_decision, sample_user):
        lifecycle.change_status(sample_decision, 'accepted', actor=sample_user, channel='mcp',
                                client_ref=lifecycle.ClientRef('api_key', 999999), note='Agreed')
        session.commit()
        [item] = sample_decision.to_dict_with_history()['history']
        assert item['event_type'] == 'status_changed'
        assert item['channel'] == 'mcp'
        assert item['client'] == {'kind': 'api_key', 'id': 999999, 'name': 'an AI client'}
        assert item['changed_fields'] == []
        assert item['derived'] is False


# ---------------------------------------------------------------------------
# Append-only
# ---------------------------------------------------------------------------

class TestAppendOnly:

    def test_an_orm_update_is_refused(self, session, sample_decision, sample_user):
        lifecycle.change_status(sample_decision, 'accepted', actor=sample_user, channel='web')
        session.commit()
        entry = _entries(sample_decision.id)[0]
        entry.change_reason = 'Rewritten'
        with pytest.raises(HistoryIsAppendOnly):
            session.flush()
        session.rollback()
        assert _entries(sample_decision.id)[0].change_reason is None

    def test_an_orm_delete_is_refused(self, session, sample_decision, sample_user):
        lifecycle.change_status(sample_decision, 'accepted', actor=sample_user, channel='web')
        session.commit()
        session.delete(_entries(sample_decision.id)[0])
        with pytest.raises(HistoryIsAppendOnly):
            session.flush()
        session.rollback()
        assert len(_entries(sample_decision.id)) == 1

    def test_deleting_a_decision_through_the_orm_does_not_touch_its_history(
            self, session, sample_decision, sample_user):
        lifecycle.change_status(sample_decision, 'accepted', actor=sample_user, channel='web')
        session.commit()
        decision_id = sample_decision.id
        assert len(sample_decision.history) == 1  # loaded, so the ORM would otherwise null its key

        session.delete(sample_decision)
        try:
            session.flush()  # SQLite without foreign keys lets it through; PostgreSQL refuses
        except IntegrityError:
            pass
        session.rollback()

        rows = db.session.execute(sa.text('SELECT decision_id FROM decision_history')).fetchall()
        assert [row[0] for row in rows] in ([decision_id], [])
        assert all(row[0] is not None for row in rows), 'no history row had its decision id cleared'

    def test_bulk_deletes_still_work(self, session, sample_tenant, sample_user):
        import retention
        first = _create(sample_tenant, sample_user, title='One').decision
        second = _create(sample_tenant, sample_user, title='Two').decision
        session.commit()
        first_id, second_id = first.id, second.id
        session.expunge_all()

        counts = retention._delete_decisions([first_id])
        DecisionHistory.query.filter_by(decision_id=second_id).delete()
        session.commit()

        assert counts['decision_history'] == 1
        assert DecisionHistory.query.count() == 0


# ---------------------------------------------------------------------------
# What retention keeps of a permanently removed decision
# ---------------------------------------------------------------------------

class TestRetentionRecord:

    def test_the_erasure_record_keeps_the_status_at_deletion_and_who_deleted_it(
            self, session, sample_tenant, sample_user, admin_user):
        import retention
        from models import RetentionErasure, RetentionRun
        decision = _create(sample_tenant, sample_user, title='Private title', status='accepted').decision
        long_ago = datetime.now(timezone.utc) - timedelta(days=30, minutes=5)
        lifecycle.delete_decision(decision, actor=admin_user, channel=lifecycle.CHANNEL_WEB, now=long_ago)
        session.commit()
        decision_id = decision.id

        result = retention.run_retention(RetentionRun.TRIGGER_AUTOMATIC, categories=[retention.DECISIONS])

        assert result['results']['decisions']['affected'] == 1, result
        assert db.session.get(ArchitectureDecision, decision_id) is None
        record = RetentionErasure.query.one()
        assert (record.status_at_deletion, record.deleted_by_id) == ('accepted', admin_user.id)
        assert record.counts['decision_history'] == 2  # created and deleted, removed in bulk
        assert 'Private title' not in json.dumps(record.to_dict())
