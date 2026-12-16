"""
Fixes from the final review of decision integrity step 1b (Community Edition).

- An edit takes the decision's row lock when its text changes, and judges the
  lock rule on the status as committed (a concurrent accept under 'locked'
  cannot be followed by a text write that read "proposed"). The web PUT takes
  every lock it needs in ascending id order.
- The queue of status changes waiting for their notification survives a
  savepoint rollback; only a rollback of the whole transaction empties it.
- Undo on a decision that older data left with two live supersedes links
  removes both and restores the status recorded by the oldest link.

Naming the owner at creation is in test_decision_owner_at_creation.py; the
email text in test_notifications.py.
"""
import pytest
import sqlalchemy as sa

import decision_lifecycle as lifecycle
import models
from models import db, ArchitectureDecision, DecisionHistory, DecisionRelationship, TenantSettings
from tests.test_api_integration import (  # noqa: F401  (fixtures)
    api_app, api_client, master_account, master_client, test_tenant, test_user, admin_user, user_client,
    admin_client, steward_user, steward_client,
)


def _settings(tenant, **values):
    settings = TenantSettings.query.filter_by(tenant_id=tenant.id).first()
    if settings is None:
        settings = TenantSettings(tenant_id=tenant.id)
        db.session.add(settings)
    for name, value in values.items():
        setattr(settings, name, value)
    db.session.commit()


def _new(tenant, actor, title, status='proposed'):
    decision = lifecycle.create_decision(domain=tenant.domain, tenant_id=tenant.id, title=title, actor=actor,
                                         channel='web', allow_duplicate=True).decision
    db.session.commit()
    if status != 'proposed':
        lifecycle.change_status(decision, status, actor=actor, channel='web')
        db.session.commit()
    return decision


def _accept_behind_the_sessions_back(decision_id):
    """A concurrent request accepted the decision and committed: the row says accepted,
    the object this request loaded still says proposed."""
    db.session.execute(
        sa.update(ArchitectureDecision).where(ArchitectureDecision.id == decision_id).values(status='accepted'),
        execution_options={'synchronize_session': False},
    )


class TestEditTakesTheLock:

    def test_text_edit_after_a_concurrent_accept_is_refused(self, api_app, test_tenant, admin_user):
        _settings(test_tenant, accepted_text_policy='locked')
        decision = _new(test_tenant, admin_user, 'Race')
        _accept_behind_the_sessions_back(decision.id)
        assert decision.status == 'proposed'  # what this request read

        with pytest.raises(lifecycle.LifecycleError) as refused:
            lifecycle.edit_decision(decision, {'context': 'Rewritten after the accept'},
                                    actor=admin_user, channel='web')
        assert refused.value.code == 'text_locked'
        db.session.rollback()
        stored = db.session.get(ArchitectureDecision, decision.id)
        assert stored.context != 'Rewritten after the accept'

    def test_edit_locks_the_decision_row(self, api_app, test_tenant, admin_user, monkeypatch):
        decision = _new(test_tenant, admin_user, 'Locked row')
        locked = []
        real = models.decision_lock_query
        monkeypatch.setattr(models, 'decision_lock_query', lambda i: locked.append(i) or real(i))
        lifecycle.edit_decision(decision, {'title': 'Locked row, renamed'}, actor=admin_user, channel='web')
        assert locked == [decision.id]

    def test_an_edit_without_text_changes_takes_no_lock(self, api_app, test_tenant, admin_user, monkeypatch):
        decision = _new(test_tenant, admin_user, 'Spaces only')
        locked = []
        real = models.decision_lock_query
        monkeypatch.setattr(models, 'decision_lock_query', lambda i: locked.append(i) or real(i))
        lifecycle.edit_decision(decision, {'title': decision.title}, also_changed=['spaces'],
                                actor=admin_user, channel='web')
        assert locked == []

    def test_web_put_locks_in_ascending_order(self, admin_client, test_tenant, admin_user, monkeypatch):
        """Editing the text of a newer decision and linking it to an older one locks the older
        (lower id) first."""
        older = _new(test_tenant, admin_user, 'Older', status='accepted')
        newer = _new(test_tenant, admin_user, 'Newer')
        first_locks = []
        real = models.decision_lock_query

        def record(decision_id):
            if decision_id not in first_locks:
                first_locks.append(decision_id)
            return real(decision_id)
        monkeypatch.setattr(models, 'decision_lock_query', record)
        response = admin_client.put(f'/api/decisions/{newer.id}', json={
            'context': 'Replaces the older one',
            'relationships': [{'relationship_type': 'supersedes', 'target_decision_id': older.id}],
        })
        assert response.status_code == 200, response.get_json()
        assert first_locks == sorted(first_locks) == [older.id, newer.id]


class TestQueueSurvivesASavepoint:

    def test_savepoint_rollback_keeps_queued_changes(self, api_app, test_tenant, admin_user):
        decision = _new(test_tenant, admin_user, 'Queued')
        lifecycle.change_status(decision, 'accepted', actor=admin_user, channel='web')
        savepoint = db.session.begin_nested()
        savepoint.rollback()
        changes = lifecycle.take_status_changes()
        assert [(c.decision_id, c.previous_status) for c in changes] == [(decision.id, 'proposed')]

    def test_whole_rollback_empties_the_queue(self, api_app, test_tenant, admin_user):
        decision = _new(test_tenant, admin_user, 'Rolled back')
        lifecycle.change_status(decision, 'accepted', actor=admin_user, channel='web')
        db.session.rollback()
        assert lifecycle.take_status_changes() == []


class TestUndoWithTwoLinks:

    def _two_links(self, tenant, actor):
        """Older data: two live supersedes links to one decision. The first recorded
        'accepted'; the second was added while it was already superseded."""
        target = _new(tenant, actor, 'Target', status='accepted')
        first = _new(tenant, actor, 'First replacement')
        second = _new(tenant, actor, 'Second replacement')
        models.sync_decision_relationships(
            first, [{'relationship_type': 'supersedes', 'target_decision_id': target.id}], actor=actor,
            channel='web')
        db.session.commit()
        assert target.status == 'superseded'
        db.session.add(DecisionRelationship(
            tenant_id=tenant.id, source_decision_id=second.id, target_decision_id=target.id,
            relationship_type='supersedes', target_previous_status='superseded'))
        db.session.commit()
        assert len(lifecycle.active_supersedes_links(target)) == 2
        return target, first, second

    def test_undo_removes_both_and_restores_the_oldest_recorded_status(self, admin_client, test_tenant,
                                                                       admin_user):
        target, first, second = self._two_links(test_tenant, admin_user)
        response = admin_client.post(f'/api/decisions/{target.id}/undo-supersede', json={'note': 'Both wrong'})
        assert response.status_code == 200, response.get_json()
        body = response.get_json()
        assert body['restored_status'] == 'accepted'
        assert 'stays superseded' not in body['message']
        assert body['message'] == f'{target.get_display_id()} is no longer superseded; its status is accepted again.'
        assert sorted(link['id'] for link in body['removed_links']) == sorted([first.id, second.id])
        stored = db.session.get(ArchitectureDecision, target.id)
        assert stored.status == 'accepted'
        assert lifecycle.active_supersedes_links(stored) == []
        undone = DecisionHistory.query.filter_by(decision_id=target.id, event_type='supersede_undone').all()
        assert len(undone) == 1
        assert (undone[0].previous_status, undone[0].new_status) == ('superseded', 'accepted')

    def test_a_single_link_still_restores_its_own_status(self, admin_client, test_tenant, admin_user):
        target = _new(test_tenant, admin_user, 'Single', status='archived')
        newer = _new(test_tenant, admin_user, 'Single replacement')
        models.sync_decision_relationships(
            newer, [{'relationship_type': 'supersedes', 'target_decision_id': target.id}], actor=admin_user,
            channel='web')
        db.session.commit()
        response = admin_client.post(f'/api/decisions/{target.id}/undo-supersede', json={})
        assert response.status_code == 200
        assert response.get_json()['restored_status'] == 'archived'


class TestCanSupersede:
    """status_rules.can_supersede says beforehand whether recording a decision that
    supersedes this one would be allowed (the web app shows Supersede only then)."""

    @pytest.mark.parametrize('authority,owner_is_user,expected', [
        ('members', False, True),
        ('owner_and_stewards', False, False),
        ('owner_and_stewards', True, True),
        ('stewards', False, False),
        ('stewards', True, False),
    ])
    def test_agrees_with_creating_a_superseding_decision(self, admin_client, user_client, test_tenant,
                                                         test_user, admin_user, authority, owner_is_user,
                                                         expected):
        created = admin_client.post('/api/decisions', json={
            'title': 'Older', 'owner_id': test_user.id if owner_is_user else admin_user.id}).get_json()
        admin_client.post(f"/api/decisions/{created['id']}/status", json={'status': 'accepted'})
        _settings(test_tenant, status_change_authority=authority)
        rules = user_client.get(f"/api/decisions/{created['id']}/status-rules").get_json()
        assert rules['can_supersede'] is expected
        response = user_client.post('/api/decisions', json={
            'title': 'Newer', 'relationships': [{'relationship_type': 'supersedes',
                                                 'target_decision_id': created['id']}]})
        assert (response.status_code == 201) is expected, response.get_json()
        if not expected:
            assert response.status_code == 403

    def test_a_decision_already_replaced_cannot_be_replaced_again(self, admin_client):
        """The rules refuse what creating a second superseding decision is refused for."""
        older = admin_client.post('/api/decisions', json={'title': 'Older', 'status': 'accepted'}).get_json()
        newer = admin_client.post('/api/decisions', json={
            'title': 'Newer', 'relationships': [{'relationship_type': 'supersedes',
                                                 'target_decision_id': older['id']}]}).get_json()
        rules = admin_client.get(f"/api/decisions/{older['id']}/status-rules").get_json()
        assert rules['status'] == 'superseded'
        assert rules['can_supersede'] is False
        assert rules['cannot_supersede_reason'] == (
            f"{older['display_id']} is already replaced by {newer['display_id']}. "
            "Undo that replacement before another decision can replace it.")
        response = admin_client.post('/api/decisions', json={
            'title': 'Third', 'relationships': [{'relationship_type': 'supersedes',
                                                 'target_decision_id': older['id']}]})
        assert response.status_code == 400, response.get_json()

        # Once the replacement is undone, another decision may replace it
        admin_client.post(f"/api/decisions/{older['id']}/undo-supersede", json={})
        rules = admin_client.get(f"/api/decisions/{older['id']}/status-rules").get_json()
        assert rules['can_supersede'] is True
        assert rules['cannot_supersede_reason'] is None

    def test_refusal_for_authority_gives_the_reason(self, admin_client, user_client, test_tenant, admin_user):
        created = admin_client.post('/api/decisions', json={'title': 'Older', 'owner_id': admin_user.id}).get_json()
        _settings(test_tenant, status_change_authority='stewards')
        rules = user_client.get(f"/api/decisions/{created['id']}/status-rules").get_json()
        assert rules['can_supersede'] is False
        assert 'only admins and stewards may' in rules['cannot_supersede_reason']

    def test_admin_may(self, admin_client, test_tenant):
        _settings(test_tenant, status_change_authority='stewards')
        created = admin_client.post('/api/decisions', json={'title': 'Admin older'}).get_json()
        assert created['status_rules']['can_supersede'] is True
