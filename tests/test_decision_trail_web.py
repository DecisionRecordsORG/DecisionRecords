"""
The trail entries the web app writes, through the real routes (Community Edition).

Each web event writes exactly one history entry on the decision it happened
to, with channel 'web' (or 'system' for the super admin's deletion and
restore of an organisation), and the history readers return the event fields.

Step 1a fixed an edit that changed the text and the status together (no status
notification was sent). From step 1b an edit cannot change the status at all;
the status has its own route, which notifies once.
"""
import json
from unittest.mock import patch

import pytest

from models import db, ArchitectureDecision, DecisionHistory, DecisionRelationship
from tests.test_api_integration import (  # noqa: F401  (fixtures)
    api_app, api_client, master_account, master_client, test_tenant, test_user, admin_user, user_client,
    admin_client,
)


def _entries(decision_id):
    return DecisionHistory.query.filter_by(decision_id=decision_id).order_by(DecisionHistory.id).all()


def _create(client, **body):
    body.setdefault('title', 'Use PostgreSQL')
    response = client.post('/api/decisions', json=body)
    assert response.status_code == 201, response.get_json()
    return response.get_json()


class TestWebTrail:

    def test_create_writes_one_created_entry(self, user_client, test_user):
        created = _create(user_client, context='Why', status='accepted')

        [entry] = _entries(created['id'])
        assert entry.event_type == 'created'
        assert (entry.previous_status, entry.new_status) == (None, 'accepted')
        assert entry.channel == 'web'
        assert entry.client_ref_kind is None
        assert entry.changed_by_id == test_user.id
        assert entry.title == 'Use PostgreSQL' and entry.context == 'Why'

    def test_text_edit_writes_one_edited_entry(self, user_client):
        created = _create(user_client)
        response = user_client.put(f"/api/decisions/{created['id']}",
                                   json={'title': 'Use PostgreSQL 16', 'change_reason': 'Version'})
        assert response.status_code == 200

        entry = _entries(created['id'])[-1]
        assert entry.event_type == 'edited'
        assert json.loads(entry.changed_fields) == ['title']
        assert entry.change_reason == 'Version'
        assert entry.title == 'Use PostgreSQL', 'the snapshot is the state before'
        history = response.get_json()['history']
        assert history[0]['event_type'] == 'edited' and history[0]['channel'] == 'web'

    def test_status_change_writes_a_status_change(self, user_client):
        """Step 1b: the status changes through POST /api/decisions/<id>/status (was PUT)."""
        created = _create(user_client)
        with patch('app.notify_subscribers_decision_updated') as email:
            user_client.post(f"/api/decisions/{created['id']}/status", json={'status': 'accepted'})

        entry = _entries(created['id'])[-1]
        assert entry.event_type == 'status_changed'
        assert (entry.previous_status, entry.new_status) == ('proposed', 'accepted')
        assert json.loads(entry.changed_fields) == []
        assert email.call_args.args[4] is True

    def test_text_and_status_together_is_refused_and_writes_nothing(self, user_client):
        """Step 1b replaces the 1a fix (an edit changing text and status notified as a status change):
        an edit can no longer change the status, so text and status cannot change together."""
        created = _create(user_client)
        with patch('app.notify_subscribers_decision_updated') as email:
            response = user_client.put(f"/api/decisions/{created['id']}",
                                       json={'title': 'Renamed', 'status': 'archived'})
        assert response.status_code == 400
        assert response.get_json()['code'] == 'use_status_route'
        assert [e.event_type for e in _entries(created['id'])] == ['created']
        email.assert_not_called()

    def test_a_status_change_notifies_subscribers_and_slack_once(self, user_client):
        slack_service = pytest.importorskip('ee.backend.slack.slack_service')
        created = _create(user_client)
        with patch('app.notify_subscribers_decision_updated') as email, \
                patch('app.is_slack_enabled', return_value=True), \
                patch.object(slack_service, 'notify_decision_status_changed') as slack:
            user_client.put(f"/api/decisions/{created['id']}", json={'title': 'Renamed'})
            user_client.post(f"/api/decisions/{created['id']}/status", json={'status': 'archived'})
        slack.assert_called_once()
        assert [call.args[4] for call in email.call_args_list] == [False, True]

    def test_an_unchanged_save_writes_nothing(self, user_client):
        created = _create(user_client)
        user_client.put(f"/api/decisions/{created['id']}", json={'title': 'Use PostgreSQL', 'status': 'proposed'})
        assert len(_entries(created['id'])) == 1

    def test_supersede_through_the_edit_form(self, user_client):
        older = _create(user_client, title='Older', status='accepted')
        newer = _create(user_client, title='Newer')

        user_client.put(f"/api/decisions/{newer['id']}", json={'supersedes_decision_id': older['id']})
        newer_entry = _entries(newer['id'])[-1]
        older_entry = _entries(older['id'])[-1]
        assert newer_entry.event_type == 'relationship_changed'
        assert json.loads(newer_entry.changed_fields) == ['relationships']
        assert older_entry.event_type == 'superseded'
        assert (older_entry.previous_status, older_entry.new_status) == ('accepted', 'superseded')
        assert older_entry.related_decision_id == newer['id']
        assert older_entry.channel == 'web'

        # Removing the link restores the older decision's status
        user_client.put(f"/api/decisions/{newer['id']}", json={'relationships': []})
        undone = _entries(older['id'])[-1]
        assert undone.event_type == 'supersede_undone'
        assert (undone.previous_status, undone.new_status) == ('superseded', 'accepted')
        assert db.session.get(ArchitectureDecision, older['id']).status == 'accepted'

    def test_create_superseding_a_decision(self, user_client):
        older = _create(user_client, title='Older', status='accepted')
        newer = _create(user_client, title='Newer', supersedes_decision_id=older['id'])

        assert [e.event_type for e in _entries(newer['id'])] == ['created']
        assert [e.event_type for e in _entries(older['id'])] == ['created', 'superseded']

    def test_delete_writes_a_deleted_entry(self, admin_client, admin_user):
        created = _create(admin_client)
        response = admin_client.delete(f"/api/decisions/{created['id']}")
        assert response.status_code == 200

        entry = _entries(created['id'])[-1]
        assert (entry.event_type, entry.channel, entry.changed_by_id) == ('deleted', 'web', admin_user.id)
        assert entry.previous_status == 'proposed'
        decision = db.session.get(ArchitectureDecision, created['id'])
        assert decision.deleted_by_id == admin_user.id
        assert decision.deletion_expires_at is not None

    def test_organisation_delete_and_restore_write_system_entries(self, user_client, master_client, test_tenant):
        created = _create(user_client)

        assert master_client.delete(f'/api/tenants/{test_tenant.domain}',
                                    json={'confirm_delete': True}).status_code == 200
        assert master_client.post(f'/api/tenants/{test_tenant.domain}/restore').status_code == 200

        created_entry, deleted, restored = _entries(created['id'])
        assert (deleted.event_type, deleted.channel, deleted.changed_by_id) == ('deleted', 'system', None)
        assert (restored.event_type, restored.channel) == ('restored', 'system')
        assert db.session.get(ArchitectureDecision, created['id']).deleted_at is None

    def test_history_route_returns_the_event_fields(self, user_client):
        created = _create(user_client)
        user_client.post(f"/api/decisions/{created['id']}/status", json={'status': 'accepted'})

        history = user_client.get(f"/api/decisions/{created['id']}/history").get_json()
        assert [item['event_type'] for item in history] == ['status_changed', 'created']
        newest = history[0]
        assert (newest['previous_status'], newest['new_status']) == ('proposed', 'accepted')
        assert newest['channel'] == 'web'
        assert newest['derived'] is False

    def test_history_route_derives_old_rows(self, user_client, test_user):
        from models import save_history
        created = _create(user_client)
        decision = db.session.get(ArchitectureDecision, created['id'])
        # A row as written before 2.10.0: no event fields
        save_history(decision, 'Old edit', test_user)
        db.session.flush()
        decision.status = 'archived'
        db.session.commit()

        history = user_client.get(f"/api/decisions/{created['id']}/history").get_json()
        old = next(item for item in history if item['change_reason'] == 'Old edit')
        assert old['derived'] is True
        assert old['event_type'] == 'status_changed'
        assert (old['previous_status'], old['new_status']) == ('proposed', 'archived')
        assert DecisionHistory.query.filter_by(change_reason='Old edit').one().event_type is None
