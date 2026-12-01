"""
GET /api/decisions/creation-rules: the statuses the signed-in user may create a
decision with, computed by decision_lifecycle with the same checks as
POST /api/decisions.

Under 'members' everyone may create as proposed or accepted. Under
'owner_and_stewards' and 'stewards' creating as accepted is judged without an
owner: only admins and stewards (and a provisional admin of a bootstrap
organisation) may.
"""
import pytest

import decision_lifecycle as lifecycle
from models import db, ArchitectureDecision, GlobalRole, MaturityState, Tenant, TenantMembership, TenantSettings, User
from tests.test_api_integration import (  # noqa: F401  (fixtures)
    api_app, api_client, master_account, master_client, test_tenant, test_user, admin_user, user_client,
    admin_client, steward_user, steward_client,
)

SETTINGS = ['members', 'owner_and_stewards', 'stewards']
ROUTE = '/api/decisions/creation-rules'


def _settings(tenant, **values):
    settings = TenantSettings.query.filter_by(tenant_id=tenant.id).first()
    if settings is None:
        settings = TenantSettings(tenant_id=tenant.id)
        db.session.add(settings)
    for name, value in values.items():
        setattr(settings, name, value)
    db.session.commit()


def _rules(client):
    response = client.get(ROUTE)
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def _expected(role, authority):
    if authority == 'members' or role in ('admin', 'steward'):
        return ['proposed', 'accepted']
    return ['proposed']


def _client_for(role, user_client, admin_client, steward_client):
    return {'user': user_client, 'admin': admin_client, 'steward': steward_client}[role]


class TestCreationRulesRoute:

    @pytest.mark.parametrize('authority', SETTINGS)
    @pytest.mark.parametrize('role', ['user', 'admin', 'steward'])
    def test_each_setting_and_role(self, user_client, admin_client, steward_client, test_tenant,
                                   role, authority):
        _settings(test_tenant, status_change_authority=authority)
        client = _client_for(role, user_client, admin_client, steward_client)
        rules = _rules(client)
        expected = _expected(role, authority)
        assert rules['allowed_statuses'] == expected
        assert rules['default_status'] == 'proposed'
        assert rules['settings']['status_change_authority'] == authority
        if 'accepted' in expected:
            assert rules['cannot_create_reasons'] == {}
        else:
            reason = rules['cannot_create_reasons']['accepted']
            assert 'Create it as proposed and ask an admin or a steward to accept it.' in reason

    @pytest.mark.parametrize('authority', SETTINGS)
    @pytest.mark.parametrize('role', ['user', 'admin', 'steward'])
    def test_agrees_with_the_create_route(self, user_client, admin_client, steward_client, test_tenant,
                                          role, authority):
        """What the route offers is exactly what POST /api/decisions accepts."""
        _settings(test_tenant, status_change_authority=authority)
        client = _client_for(role, user_client, admin_client, steward_client)
        allowed = _rules(client)['allowed_statuses']
        for status in ('proposed', 'accepted'):
            response = client.post('/api/decisions', json={
                'title': f'{role} {authority} {status}', 'status': status, 'allow_duplicate': True})
            assert (response.status_code == 201) == (status in allowed), (status, response.get_json())
            if status not in allowed:
                assert response.status_code == 403
                assert response.get_json()['error'] == _rules(client)['cannot_create_reasons'][status]

    def test_naming_yourself_owner_changes_nothing(self, user_client, test_tenant, test_user):
        """The route takes no owner: creating as accepted is judged without one."""
        _settings(test_tenant, status_change_authority='owner_and_stewards')
        response = user_client.get(f'{ROUTE}?owner_id={test_user.id}')
        assert response.get_json()['allowed_statuses'] == ['proposed']

    def test_defaults_without_a_settings_row(self, user_client, test_tenant):
        assert TenantSettings.query.filter_by(tenant_id=test_tenant.id).first() is None
        rules = _rules(user_client)
        assert rules['allowed_statuses'] == ['proposed', 'accepted']
        assert rules['settings'] == {'status_change_authority': 'members',
                                     'status_change_note_required': False,
                                     'accepted_text_policy': 'editable'}

    def test_writes_nothing(self, user_client, test_tenant):
        _rules(user_client)
        assert ArchitectureDecision.query.filter_by(tenant_id=test_tenant.id).count() == 0

    def test_master_account_is_refused(self, master_client):
        assert master_client.get(ROUTE).status_code == 403

    def test_needs_a_session(self, api_client):
        assert api_client.get(ROUTE).status_code in (302, 401)


class TestOtherOrganisationsNeverCount:

    def _other_tenant(self, authority):
        other = Tenant(domain='other.example', name='Other', status='active',
                       maturity_state=MaturityState.MATURE)
        db.session.add(other)
        db.session.commit()
        _settings(other, status_change_authority=authority)
        return other

    def test_another_organisations_stricter_setting_is_ignored(self, user_client, test_tenant):
        _settings(test_tenant, status_change_authority='members')
        self._other_tenant('stewards')
        assert _rules(user_client)['allowed_statuses'] == ['proposed', 'accepted']

    def test_admin_role_in_another_organisation_gives_nothing(self, user_client, test_tenant, test_user):
        _settings(test_tenant, status_change_authority='stewards')
        other = self._other_tenant('members')
        db.session.add(TenantMembership(user_id=test_user.id, tenant_id=other.id, global_role=GlobalRole.ADMIN))
        db.session.commit()
        rules = _rules(user_client)
        assert rules['allowed_statuses'] == ['proposed']
        assert rules['settings']['status_change_authority'] == 'stewards'


class TestCreationRulesInTheModule:

    def _first_person(self, maturity, role):
        tenant = Tenant(domain=f'{maturity.value}.example', name='Org', status='active', maturity_state=maturity)
        db.session.add(tenant)
        db.session.commit()
        user = User(email=f'first@{tenant.domain}', sso_domain=tenant.domain, auth_type='local')
        user.set_name(first_name='First', last_name='Person')
        db.session.add(user)
        db.session.flush()
        db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=role))
        db.session.commit()
        return tenant, user

    @pytest.mark.parametrize('authority', ['owner_and_stewards', 'stewards'])
    def test_provisional_admin_of_a_bootstrap_organisation_may(self, session, authority):
        tenant, user = self._first_person(MaturityState.BOOTSTRAP, GlobalRole.PROVISIONAL_ADMIN)
        _settings(tenant, status_change_authority=authority)
        rules = lifecycle.creation_rules_for(user, tenant_id=tenant.id)
        assert rules['allowed_statuses'] == ['proposed', 'accepted']

    @pytest.mark.parametrize('authority', ['owner_and_stewards', 'stewards'])
    def test_provisional_admin_of_a_mature_organisation_may_not(self, session, authority):
        tenant, user = self._first_person(MaturityState.MATURE, GlobalRole.PROVISIONAL_ADMIN)
        _settings(tenant, status_change_authority=authority)
        rules = lifecycle.creation_rules_for(user, tenant_id=tenant.id)
        assert rules['allowed_statuses'] == ['proposed']
        with pytest.raises(lifecycle.LifecycleError) as refused:
            lifecycle.create_decision(domain=tenant.domain, tenant_id=tenant.id, title='T',
                                      status='accepted', actor=user, channel='web')
        assert refused.value.code == 'not_permitted'
        assert refused.value.message == rules['cannot_create_reasons']['accepted']

    def test_no_actor_may_only_propose_under_a_strict_setting(self, session):
        tenant, _ = self._first_person(MaturityState.MATURE, GlobalRole.USER)
        _settings(tenant, status_change_authority='stewards')
        assert lifecycle.creation_rules_for(None, tenant_id=tenant.id)['allowed_statuses'] == ['proposed']


class TestCanChangeOwner:
    """status_rules.can_change_owner says beforehand what PUT /api/decisions/<id> decides
    about an owner change (the web form disables the owner fields when it is false)."""

    @pytest.mark.parametrize('authority,owner_is_user,expected', [
        ('members', False, True),
        ('owner_and_stewards', False, False),
        ('owner_and_stewards', True, True),
        ('stewards', False, False),
        ('stewards', True, False),
    ])
    def test_member(self, admin_client, user_client, test_tenant, test_user, admin_user,
                    authority, owner_is_user, expected):
        created = admin_client.post('/api/decisions', json={
            'title': 'Owned', 'owner_id': test_user.id if owner_is_user else admin_user.id}).get_json()
        _settings(test_tenant, status_change_authority=authority)
        rules = user_client.get(f"/api/decisions/{created['id']}/status-rules").get_json()
        assert rules['can_change_owner'] is expected
        if expected:
            assert rules['cannot_change_owner_reason'] is None
        else:
            assert rules['cannot_change_owner_reason'].startswith(
                f"You cannot change the owner of {created['display_id']}")
        new_owner = admin_user.id if owner_is_user else test_user.id
        response = user_client.put(f"/api/decisions/{created['id']}", json={'owner_id': new_owner})
        assert (response.status_code == 200) is expected
        if not expected:
            assert response.get_json()['error'] == rules['cannot_change_owner_reason']

    @pytest.mark.parametrize('authority', ['owner_and_stewards', 'stewards'])
    def test_steward_and_admin(self, user_client, steward_client, admin_client, test_tenant, authority):
        created = user_client.post('/api/decisions', json={'title': 'Owned'}).get_json()
        _settings(test_tenant, status_change_authority=authority)
        for client in (steward_client, admin_client):
            assert client.get(f"/api/decisions/{created['id']}/status-rules").get_json()['can_change_owner'] is True

    def test_superseded_decision_keeps_owner_authority(self, admin_client, test_tenant):
        """A superseded decision cannot change status, but an admin may still change its owner."""
        older = admin_client.post('/api/decisions', json={'title': 'Older'}).get_json()
        newer = admin_client.post('/api/decisions', json={'title': 'Newer'}).get_json()
        _settings(test_tenant, status_change_authority='stewards')
        admin_client.put(f"/api/decisions/{newer['id']}", json={
            'relationships': [{'relationship_type': 'supersedes', 'target_decision_id': older['id']}]})
        rules = admin_client.get(f"/api/decisions/{older['id']}/status-rules").get_json()
        assert rules['status'] == 'superseded' and rules['can_change_status'] is False
        assert rules['can_change_owner'] is True
