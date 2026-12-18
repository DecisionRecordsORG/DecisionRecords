"""
The decision integrity rules through the web app's routes (Community Edition).

The contract these tests pin is written down for the web UI in
ee/docs/plans/decision-integrity-api-contract.md:

- PUT /api/decisions/<id> ignores a status equal to the current one and refuses
  a different one (400, code use_status_route);
- POST /api/decisions/<id>/status changes the status by the rules;
- POST /api/decisions/<id>/undo-supersede removes the supersedes link(s);
- GET /api/decisions/<id>/status-rules and the `status_rules` field of the
  decision payload say what the signed-in user may do;
- GET/PUT /api/tenant/governance read and change the three settings (admins);
- creating refuses a duplicate title within a minute (409, code duplicate)
  unless allow_duplicate is true, and refuses statuses other than proposed
  and accepted;
- deleting a superseding decision restores what it superseded.

Each value of each governance setting is exercised through the web routes.
"""
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from models import (
    db, ArchitectureDecision, AuditLog, DecisionHistory, DecisionRelationship, TenantSettings,
)
from tests.test_api_integration import (  # noqa: F401  (fixtures)
    api_app, api_client, master_account, master_client, test_tenant, test_user, admin_user, user_client,
    admin_client, steward_user, steward_client,
)


def _entries(decision_id):
    return DecisionHistory.query.filter_by(decision_id=decision_id).order_by(DecisionHistory.id).all()


def _create(client, expect=201, **body):
    body.setdefault('title', f'Decision {datetime.now().timestamp()}')
    response = client.post('/api/decisions', json=body)
    assert response.status_code == expect, response.get_json()
    return response.get_json()


def _set(client, decision_id, status, note=None, expect=200):
    body = {'status': status}
    if note is not None:
        body['note'] = note
    with patch('app.notify_subscribers_decision_updated'):
        response = client.post(f'/api/decisions/{decision_id}/status', json=body)
    assert response.status_code == expect, response.get_json()
    return response.get_json()


def _settings(tenant, **values):
    settings = TenantSettings.query.filter_by(tenant_id=tenant.id).first()
    if settings is None:
        settings = TenantSettings(tenant_id=tenant.id)
        db.session.add(settings)
    for name, value in values.items():
        setattr(settings, name, value)
    db.session.commit()


def _supersede(client, newer_id, older_id, note=None):
    body = {'relationships': [{'relationship_type': 'supersedes', 'target_decision_id': older_id}]}
    if note:
        body['change_reason'] = note
    return client.put(f'/api/decisions/{newer_id}', json=body)


class TestStatusInTheEditRoute:

    def test_same_status_is_ignored_and_the_edit_is_saved(self, user_client):
        created = _create(user_client)
        response = user_client.put(f"/api/decisions/{created['id']}",
                                   json={'title': 'Renamed', 'status': 'proposed'})
        assert response.status_code == 200
        assert response.get_json()['title'] == 'Renamed'
        assert [e.event_type for e in _entries(created['id'])] == ['created', 'edited']

    def test_a_different_status_is_refused_and_nothing_is_saved(self, user_client):
        created = _create(user_client)
        response = user_client.put(f"/api/decisions/{created['id']}",
                                   json={'title': 'Renamed', 'status': 'accepted'})
        assert response.status_code == 400
        body = response.get_json()
        assert body['code'] == 'use_status_route'
        assert body['status_route'] == f"/api/decisions/{created['id']}/status"
        assert (body['current'], body['requested']) == ('proposed', 'accepted')
        assert f"POST /api/decisions/{created['id']}/status" in body['error']
        decision = db.session.get(ArchitectureDecision, created['id'])
        assert (decision.title, decision.status) == (created['title'], 'proposed')
        assert len(_entries(created['id'])) == 1

    def test_invalid_status_is_still_invalid(self, user_client):
        created = _create(user_client)
        response = user_client.put(f"/api/decisions/{created['id']}", json={'status': 'done'})
        assert response.status_code == 400
        assert 'Invalid status' in response.get_json()['error']


class TestStatusRoute:

    def test_changes_the_status_with_a_note(self, user_client, test_user):
        created = _create(user_client)
        with patch('app.notify_subscribers_decision_updated') as email, \
                patch('app.is_slack_enabled', return_value=False):
            response = user_client.post(f"/api/decisions/{created['id']}/status",
                                        json={'status': 'accepted', 'note': 'Agreed on Monday'})
        assert response.status_code == 200
        body = response.get_json()
        assert body['changed'] is True and body['previous_status'] == 'proposed'
        assert body['message'].endswith('changed from proposed to accepted')
        assert body['decision']['status'] == 'accepted'
        assert body['decision']['status_rules']['allowed_statuses'] == ['archived', 'proposed']
        assert body['decision']['history'][0]['event_type'] == 'status_changed'
        entry = _entries(created['id'])[-1]
        assert (entry.previous_status, entry.new_status, entry.channel) == ('proposed', 'accepted', 'web')
        assert entry.change_reason == 'Agreed on Monday'
        email.assert_called_once()
        assert email.call_args.args[3:] == ('Agreed on Monday', True)

    def test_same_status_twice_is_a_noop_that_says_so(self, user_client):
        created = _create(user_client)
        with patch('app.notify_subscribers_decision_updated') as email:
            for _ in range(2):
                response = user_client.post(f"/api/decisions/{created['id']}/status", json={'status': 'proposed'})
                assert response.status_code == 200
                assert response.get_json()['changed'] is False
                assert response.get_json()['message'].startswith('No change')
        email.assert_not_called()
        assert len(_entries(created['id'])) == 1

    def test_superseded_is_refused(self, user_client):
        created = _create(user_client)
        body = _set(user_client, created['id'], 'superseded', expect=400)
        assert body['code'] == 'superseded_not_settable'
        assert (body['current'], body['requested'], body['allowed']) == ('proposed', 'superseded',
                                                                         ['accepted', 'archived'])

    def test_a_move_that_is_not_allowed_is_refused(self, user_client):
        """There is no move from proposed that is refused, so check a superseded decision."""
        older = _create(user_client, title='Older')
        newer = _create(user_client, title='Newer')
        assert _supersede(user_client, newer['id'], older['id']).status_code == 200
        body = _set(user_client, older['id'], 'accepted', expect=409)
        assert body['code'] == 'is_superseded'
        assert body['superseded_by'] == newer['id']
        assert body['superseded_by_display_id'] == newer['display_id']
        assert (body['current'], body['requested'], body['allowed']) == ('superseded', 'accepted', [])
        assert body['error'].startswith(f"{older['display_id']} is superseded by {newer['display_id']}.")

    @pytest.mark.parametrize('body,code', [
        ({}, 'invalid_status'),
        ({'status': 'done'}, 'invalid_status'),
        ({'status': 'accepted', 'note': 'x' * 501}, 'note_too_long'),
        ({'status': 'accepted', 'note': 5}, 'invalid_note'),
    ])
    def test_bad_requests(self, user_client, body, code):
        created = _create(user_client)
        response = user_client.post(f"/api/decisions/{created['id']}/status", json=body)
        assert response.status_code == 400
        assert response.get_json()['code'] == code

    def test_another_organisations_decision_is_not_found(self, user_client, api_app):
        from models import Tenant, User, MaturityState
        other = Tenant(domain='other.org', name='Other', status='active', maturity_state=MaturityState.BOOTSTRAP)
        db.session.add(other)
        db.session.commit()
        foreign = ArchitectureDecision(title='Foreign', context='', decision='', consequences='', status='proposed',
                                       domain='other.org', tenant_id=other.id, decision_number=1)
        db.session.add(foreign)
        db.session.commit()
        response = user_client.post(f'/api/decisions/{foreign.id}/status', json={'status': 'accepted'})
        assert response.status_code == 404
        assert db.session.get(ArchitectureDecision, foreign.id).status == 'proposed'

    def test_legacy_superseded_moves_and_the_history_says_so(self, user_client):
        created = _create(user_client)
        decision = db.session.get(ArchitectureDecision, created['id'])
        import decision_lifecycle
        decision_lifecycle.change_status(decision, 'superseded', actor=None, channel='web',
                                         policy=decision_lifecycle.CURRENT_POLICY)
        db.session.commit()

        rules = user_client.get(f"/api/decisions/{created['id']}/status-rules").get_json()
        assert rules['superseded_without_link'] is True
        assert rules['allowed_statuses'] == ['proposed', 'accepted', 'archived']
        body = _set(user_client, created['id'], 'archived', note='Tidy up')
        assert body['decision']['history'][0]['superseded_without_link'] is True
        assert body['decision']['history'][0]['change_reason'] == \
            'Was superseded without a supersedes link. Tidy up'


class TestUndoSupersede:

    def test_undo_restores_the_previous_status(self, user_client):
        older = _create(user_client, title='Older', status='accepted')
        newer = _create(user_client, title='Newer')
        assert _supersede(user_client, newer['id'], older['id']).status_code == 200
        rules = user_client.get(f"/api/decisions/{older['id']}").get_json()['status_rules']
        assert rules['superseded_by'][0]['id'] == newer['id']
        assert rules['superseded_by'][0]['display_id'] == newer['display_id']
        assert rules['can_undo_supersede'] is True and rules['can_change_status'] is False

        with patch('app.notify_subscribers_decision_updated') as email:
            response = user_client.post(f"/api/decisions/{older['id']}/undo-supersede",
                                        json={'note': 'Linked by mistake'})
        assert response.status_code == 200, response.get_json()
        body = response.get_json()
        assert (body['previous_status'], body['restored_status']) == ('superseded', 'accepted')
        assert body['removed_links'] == [{'id': newer['id'], 'display_id': newer['display_id']}]
        assert body['decision']['status_rules']['superseded_by'] == []
        assert body['decision']['history'][0]['event_type'] == 'supersede_undone'
        email.assert_called_once()
        assert _entries(newer['id'])[-1].event_type == 'relationship_changed'
        assert DecisionRelationship.query.filter_by(target_decision_id=older['id'], deleted_at=None).count() == 0

    def test_undo_on_a_decision_that_is_not_superseded(self, user_client):
        created = _create(user_client)
        response = user_client.post(f"/api/decisions/{created['id']}/undo-supersede", json={})
        assert response.status_code == 409
        assert response.get_json()['code'] == 'not_superseded'

    def test_undo_needs_a_note_when_the_organisation_requires_one(self, user_client, test_tenant):
        older = _create(user_client, title='Older', status='accepted')
        newer = _create(user_client, title='Newer')
        _supersede(user_client, newer['id'], older['id'], note='Replaced')
        _settings(test_tenant, status_change_note_required=True)
        response = user_client.post(f"/api/decisions/{older['id']}/undo-supersede", json={})
        assert response.status_code == 400
        assert response.get_json()['code'] == 'note_required'
        assert db.session.get(ArchitectureDecision, older['id']).status == 'superseded'

    @pytest.mark.parametrize('authority,allowed', [
        ('members', True), ('owner_and_stewards', False), ('stewards', False)])
    def test_undo_needs_authority(self, user_client, steward_client, test_tenant, authority, allowed):
        older = _create(steward_client, title='Older', status='accepted')
        newer = _create(steward_client, title='Newer')
        _supersede(steward_client, newer['id'], older['id'])
        _settings(test_tenant, status_change_authority=authority)
        response = user_client.post(f"/api/decisions/{older['id']}/undo-supersede", json={'note': 'n'})
        assert response.status_code == (200 if allowed else 403)
        if not allowed:
            assert response.get_json()['code'] == 'not_permitted'


class TestStatusRules:

    def test_fields(self, user_client):
        created = _create(user_client)
        rules = user_client.get(f"/api/decisions/{created['id']}/status-rules").get_json()
        assert rules == {
            'status': 'proposed',
            'can_change_status': True,
            'allowed_statuses': ['accepted', 'archived'],
            'cannot_change_status_reason': None,
            'note_required': False,
            'note_max_length': 500,
            'text_locked': False,
            'text_locked_reason': None,
            'superseded_by': [],
            'superseded_without_link': False,
            'can_undo_supersede': False,
            'can_supersede': True,
            'cannot_supersede_reason': None,
            'can_change_owner': True,
            'cannot_change_owner_reason': None,
            'settings': {'status_change_authority': 'members', 'status_change_note_required': False,
                         'accepted_text_policy': 'editable'},
        }
        assert user_client.get(f"/api/decisions/{created['id']}").get_json()['status_rules'] == rules
        assert created['status_rules'] == rules

    def test_master_account_is_refused(self, master_client, user_client):
        created = _create(user_client)
        assert master_client.get(f"/api/decisions/{created['id']}/status-rules").status_code == 403


class TestCreating:

    @pytest.mark.parametrize('status', ['archived', 'superseded'])
    def test_only_proposed_or_accepted(self, user_client, status):
        body = _create(user_client, expect=400, status=status)
        assert body['code'] == 'invalid_status'
        assert body['allowed'] == ['proposed', 'accepted']

    def test_duplicate_within_a_minute(self, user_client):
        first = _create(user_client, title='Use PostgreSQL')
        body = _create(user_client, expect=409, title=' use postgresql')
        assert body == {
            'error': f"{first['display_id']} with this title was created a moment ago. "
                     'Open it, or create this one anyway.',
            'code': 'duplicate',
            'existing_id': first['id'],
            'existing_display_id': first['display_id'],
        }
        assert ArchitectureDecision.query.count() == 1
        assert _create(user_client, title='Use PostgreSQL', allow_duplicate=True)['id'] != first['id']

    @pytest.mark.parametrize('seconds,created', [(59, False), (61, True)])
    def test_duplicate_window(self, user_client, seconds, created, monkeypatch):
        import decision_lifecycle
        first = _create(user_client, title='Use PostgreSQL')
        decision = db.session.get(ArchitectureDecision, first['id'])
        # The clock is held still: on the real one, 59 seconds left one second
        # for the request, and a busy runner used it up.
        moment = datetime.now(timezone.utc)
        decision.created_at = (moment - timedelta(seconds=seconds)).replace(tzinfo=None)
        db.session.commit()
        monkeypatch.setattr(decision_lifecycle, '_now', lambda: moment)
        _create(user_client, expect=201 if created else 409, title='Use PostgreSQL')

    def test_allow_duplicate_must_be_a_boolean(self, user_client):
        _create(user_client, expect=400, title='X', allow_duplicate='yes')

    @pytest.mark.parametrize('authority,allowed', [
        ('members', True), ('owner_and_stewards', False), ('stewards', False)])
    def test_creating_as_accepted_needs_authority(self, user_client, test_tenant, authority, allowed):
        _settings(test_tenant, status_change_authority=authority)
        body = _create(user_client, expect=201 if allowed else 403, status='accepted')
        if not allowed:
            assert body['code'] == 'not_permitted'
        _create(user_client, status='proposed')

    def test_naming_yourself_owner_does_not_let_you_create_as_accepted(self, user_client, test_tenant, test_user):
        """Security review: rewritten on purpose; it used to pass."""
        _settings(test_tenant, status_change_authority='owner_and_stewards')
        body = _create(user_client, expect=403, status='accepted', owner_id=test_user.id)
        assert body['code'] == 'not_permitted'
        # Final review: naming yourself owner of a proposed decision is refused too, as the
        # owner may accept it (test_decision_owner_at_creation.py)
        body = _create(user_client, expect=403, status='proposed', owner_id=test_user.id)
        assert body['code'] == 'not_permitted' and body['action'] == 'change_owner'
        assert _create(user_client, status='proposed')['owner_id'] is None


@pytest.mark.parametrize('authority', ['members', 'owner_and_stewards', 'stewards'])
class TestAuthorityThroughTheWeb:

    def test_member(self, user_client, steward_client, test_tenant, authority):
        created = _create(steward_client)
        _settings(test_tenant, status_change_authority=authority)
        rules = user_client.get(f"/api/decisions/{created['id']}/status-rules").get_json()
        if authority == 'members':
            assert rules['can_change_status'] is True
            _set(user_client, created['id'], 'accepted')
        else:
            assert rules['can_change_status'] is False and rules['allowed_statuses'] == []
            assert rules['cannot_change_status_reason'].startswith('You cannot change the status')
            body = _set(user_client, created['id'], 'accepted', expect=403)
            assert body['code'] == 'not_permitted'

    def test_owner(self, user_client, steward_client, test_tenant, test_user, authority):
        created = _create(steward_client, owner_id=test_user.id)
        _settings(test_tenant, status_change_authority=authority)
        _set(user_client, created['id'], 'accepted', expect=403 if authority == 'stewards' else 200)

    def test_steward(self, user_client, steward_client, test_tenant, authority):
        created = _create(user_client)
        _settings(test_tenant, status_change_authority=authority)
        _set(steward_client, created['id'], 'accepted')

    def test_admin(self, user_client, admin_client, test_tenant, authority):
        created = _create(user_client)
        _settings(test_tenant, status_change_authority=authority)
        _set(admin_client, created['id'], 'archived')

    def test_supersede_through_the_edit_form(self, user_client, steward_client, test_tenant, authority):
        older = _create(steward_client, title='Older')
        newer = _create(user_client, title='Newer')
        _settings(test_tenant, status_change_authority=authority)
        response = _supersede(user_client, newer['id'], older['id'])
        if authority == 'members':
            assert response.status_code == 200
            assert db.session.get(ArchitectureDecision, older['id']).status == 'superseded'
        else:
            assert response.status_code == 403
            assert response.get_json()['code'] == 'not_permitted'
            assert db.session.get(ArchitectureDecision, older['id']).status == 'proposed'


@pytest.mark.parametrize('required', [False, True])
def test_note_setting_through_the_web(user_client, test_tenant, required):
    _settings(test_tenant, status_change_note_required=required)
    created = _create(user_client)
    rules = user_client.get(f"/api/decisions/{created['id']}/status-rules").get_json()
    assert rules['note_required'] is required
    if required:
        assert _set(user_client, created['id'], 'accepted', expect=400)['code'] == 'note_required'
        _set(user_client, created['id'], 'accepted', note='   ', expect=400)
    _set(user_client, created['id'], 'accepted', note='Agreed')


@pytest.mark.parametrize('policy', ['editable', 'locked'])
class TestLockedTextThroughTheWeb:

    @pytest.mark.parametrize('field', ['title', 'context', 'decision', 'consequences'])
    def test_text_of_an_accepted_decision(self, user_client, test_tenant, policy, field):
        _settings(test_tenant, accepted_text_policy=policy)
        created = _create(user_client, status='accepted')
        rules = user_client.get(f"/api/decisions/{created['id']}/status-rules").get_json()
        assert rules['text_locked'] is (policy == 'locked')
        response = user_client.put(f"/api/decisions/{created['id']}", json={field: 'Changed text'})
        if policy == 'locked':
            assert response.status_code == 409
            body = response.get_json()
            assert body['code'] == 'text_locked' and body['fields'] == [field]
            assert 'Reopen it to change it' in body['error']
            assert rules['text_locked_reason'] == body['error']
        else:
            assert response.status_code == 200

    def test_proposed_text_stays_editable(self, user_client, test_tenant, policy):
        _settings(test_tenant, accepted_text_policy=policy)
        created = _create(user_client)
        assert user_client.put(f"/api/decisions/{created['id']}", json={'title': 'New'}).status_code == 200

    def test_owner_and_relationships_stay_editable(self, user_client, test_tenant, test_user, policy):
        _settings(test_tenant, accepted_text_policy=policy)
        created = _create(user_client, status='accepted')
        other = _create(user_client, title='Other')
        response = user_client.put(f"/api/decisions/{created['id']}", json={
            'owner_id': test_user.id, 'title': created['title'],
            'relationships': [{'relationship_type': 'depends_on', 'target_decision_id': other['id']}],
        })
        assert response.status_code == 200, response.get_json()
        body = response.get_json()
        assert body['owner_id'] == test_user.id
        assert len(body['outgoing_relationships']) == 1

    def test_reopen_edit_accept(self, user_client, test_tenant, policy):
        _settings(test_tenant, accepted_text_policy=policy)
        created = _create(user_client, status='accepted')
        _set(user_client, created['id'], 'proposed', note='Fix the consequences')
        assert user_client.put(f"/api/decisions/{created['id']}", json={'consequences': 'Fixed'}).status_code == 200
        _set(user_client, created['id'], 'accepted', note='Agreed again')


class TestGovernanceSettings:

    def test_defaults(self, admin_client):
        response = admin_client.get('/api/tenant/governance')
        assert response.status_code == 200
        body = response.get_json()
        assert body['settings'] == body['defaults'] == {
            'status_change_authority': 'members', 'status_change_note_required': False,
            'accepted_text_policy': 'editable'}
        assert body['options'] == {
            'status_change_authority': ['members', 'owner_and_stewards', 'stewards'],
            'status_change_note_required': [True, False],
            'accepted_text_policy': ['editable', 'locked'],
        }

    @pytest.mark.parametrize('name,value', [
        ('status_change_authority', 'owner_and_stewards'), ('status_change_authority', 'stewards'),
        ('status_change_note_required', True), ('accepted_text_policy', 'locked')])
    def test_change_is_saved_and_audited(self, admin_client, admin_user, test_tenant, name, value):
        response = admin_client.put('/api/tenant/governance', json={name: value})
        assert response.status_code == 200, response.get_json()
        body = response.get_json()
        assert body['settings'][name] == value and body['changed'] == [name]
        assert body['message'] == 'Decision rules saved'
        [entry] = AuditLog.query.filter_by(action_type='update_decision_governance').all()
        assert entry.actor_user_id == admin_user.id and entry.tenant_id == test_tenant.id
        details = entry.details if isinstance(entry.details, dict) else json.loads(entry.details)
        assert details['setting'] == name and details['value'] == value

    def test_unchanged_value_writes_no_audit_entry(self, admin_client):
        response = admin_client.put('/api/tenant/governance', json={'accepted_text_policy': 'editable'})
        assert response.get_json()['changed'] == [] and response.get_json()['message'] == 'No change'
        assert AuditLog.query.filter_by(action_type='update_decision_governance').count() == 0

    def test_two_changes_two_entries(self, admin_client):
        admin_client.put('/api/tenant/governance', json={'accepted_text_policy': 'locked',
                                                          'status_change_note_required': True})
        assert AuditLog.query.filter_by(action_type='update_decision_governance').count() == 2

    @pytest.mark.parametrize('body', [
        {}, {'status_change_authority': 'everyone'}, {'status_change_note_required': 'yes'},
        {'accepted_text_policy': 'frozen'}, {'something_else': 1}])
    def test_invalid(self, admin_client, body):
        assert admin_client.put('/api/tenant/governance', json=body).status_code == 400

    def test_members_and_stewards_may_not(self, user_client, steward_client):
        for client in (user_client, steward_client):
            assert client.get('/api/tenant/governance').status_code == 403
            assert client.put('/api/tenant/governance', json={'accepted_text_policy': 'locked'}).status_code == 403
        assert TenantSettings.query.filter_by(accepted_text_policy='locked').count() == 0

    def test_master_account_may_not(self, master_client):
        assert master_client.get('/api/tenant/governance').status_code == 403


class TestDeletingASupersedingDecision:

    def test_restores_what_it_superseded(self, admin_client):
        older = _create(admin_client, title='Older', status='accepted')
        newer = _create(admin_client, title='Newer', status='accepted')
        assert _supersede(admin_client, newer['id'], older['id']).status_code == 200
        assert admin_client.delete(f"/api/decisions/{newer['id']}").status_code == 200
        older_now = admin_client.get(f"/api/decisions/{older['id']}").get_json()
        assert older_now['status'] == 'accepted'
        entry = older_now['history'][0]
        assert entry['event_type'] == 'supersede_undone'
        assert entry['change_reason'].endswith('The superseding decision was deleted.')
        assert older_now['status_rules']['superseded_by'] == []
