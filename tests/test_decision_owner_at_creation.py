"""
Naming the owner when a decision is created.

Under 'owner_and_stewards' the owner may change the decision's status, so a
member who could name themselves (or a colleague) owner at creation could then
accept the decision. Only someone with authority anyway (admin, steward, a
provisional admin of a bootstrap organisation) may name an owner at creation.
For everyone else an owner the person chose is refused (403 `not_permitted`,
`action: "change_owner"`), and an owner the channel filled in on its own (the
Teams bot and tab make the creator the owner) is left out. Under 'members' and
'stewards' nothing changes. The Enterprise channels are in
test_decision_integrity_review_channels.py.
"""
import pytest

import decision_lifecycle as lifecycle
from models import (
    db, ArchitectureDecision, GlobalRole, MaturityState, Tenant, TenantMembership, TenantSettings, User,
)
from tests.test_api_integration import (  # noqa: F401  (fixtures)
    api_app, api_client, master_account, master_client, test_tenant, test_user, admin_user, user_client,
    admin_client, steward_user, steward_client,
)

SETTINGS = ['members', 'owner_and_stewards', 'stewards']
ROLES = ['user', 'admin', 'steward']


def _settings(tenant, **values):
    settings = TenantSettings.query.filter_by(tenant_id=tenant.id).first()
    if settings is None:
        settings = TenantSettings(tenant_id=tenant.id)
        db.session.add(settings)
    for name, value in values.items():
        setattr(settings, name, value)
    db.session.commit()


def _may_set_owner(role, authority):
    return authority != 'owner_and_stewards' or role in ('admin', 'steward')


def _client_for(role, user_client, admin_client, steward_client):
    return {'user': user_client, 'admin': admin_client, 'steward': steward_client}[role]


def _user_for(role, test_user, admin_user, steward_user):
    return {'user': test_user, 'admin': admin_user, 'steward': steward_user}[role]


class TestModule:
    """decision_lifecycle.create_decision enforces it, so no channel can skip it."""

    @pytest.mark.parametrize('authority', SETTINGS)
    @pytest.mark.parametrize('role', ROLES)
    @pytest.mark.parametrize('owner', ['self', 'colleague', 'email'])
    def test_explicit_owner(self, api_app, test_tenant, test_user, admin_user, steward_user,
                            role, authority, owner):
        _settings(test_tenant, status_change_authority=authority)
        actor = _user_for(role, test_user, admin_user, steward_user)
        colleague = test_user if actor is not test_user else admin_user
        kwargs = {'self': {'owner_id': actor.id}, 'colleague': {'owner_id': colleague.id},
                  'email': {'owner_email': 'someone@external.example'}}[owner]
        title = f'{role} {authority} {owner}'
        if _may_set_owner(role, authority):
            created = lifecycle.create_decision(domain=test_tenant.domain, tenant_id=test_tenant.id,
                                                title=title, actor=actor, channel='web', **kwargs).decision
            db.session.commit()
            assert created.owner_id == kwargs.get('owner_id')
            assert created.owner_email == kwargs.get('owner_email')
        else:
            with pytest.raises(lifecycle.LifecycleError) as refused:
                lifecycle.create_decision(domain=test_tenant.domain, tenant_id=test_tenant.id,
                                          title=title, actor=actor, channel='web', **kwargs)
            assert refused.value.code == 'not_permitted'
            assert refused.value.details == {'action': 'change_owner'}
            assert 'an admin or a steward assigns the owner' in refused.value.message
            db.session.rollback()
            assert ArchitectureDecision.query.filter_by(title=title).count() == 0

    @pytest.mark.parametrize('authority', SETTINGS)
    @pytest.mark.parametrize('role', ROLES)
    @pytest.mark.parametrize('channel', ['web', 'slack', 'teams', 'mcp', 'api'])
    def test_owner_filled_in_by_the_channel(self, api_app, test_tenant, test_user, admin_user, steward_user,
                                            role, authority, channel):
        """A default owner is never refused: it is set when the person could set it, else left out."""
        _settings(test_tenant, status_change_authority=authority)
        actor = _user_for(role, test_user, admin_user, steward_user)
        created = lifecycle.create_decision(
            domain=test_tenant.domain, tenant_id=test_tenant.id, title=f'{role} {authority} {channel}',
            actor=actor, channel=channel, note='Created', owner_id=actor.id, owner_is_default=True,
        ).decision
        db.session.commit()
        expected = actor.id if _may_set_owner(role, authority) else None
        assert created.owner_id == expected
        assert created.owner_email is None

    def test_no_owner_is_always_fine(self, api_app, test_tenant, test_user):
        _settings(test_tenant, status_change_authority='owner_and_stewards')
        created = lifecycle.create_decision(domain=test_tenant.domain, tenant_id=test_tenant.id,
                                            title='No owner', actor=test_user, channel='web').decision
        assert created.owner_id is None

    def test_provisional_admin_of_a_bootstrap_organisation_may(self, session):
        tenant = Tenant(domain='boot.example', name='Boot', status='active',
                        maturity_state=MaturityState.BOOTSTRAP)
        db.session.add(tenant)
        db.session.commit()
        user = User(email='first@boot.example', sso_domain=tenant.domain, auth_type='local')
        user.set_name(first_name='First', last_name='Person')
        db.session.add(user)
        db.session.flush()
        db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id,
                                        global_role=GlobalRole.PROVISIONAL_ADMIN))
        db.session.commit()
        _settings(tenant, status_change_authority='owner_and_stewards')
        created = lifecycle.create_decision(domain=tenant.domain, tenant_id=tenant.id, title='Mine',
                                            actor=user, channel='web', owner_id=user.id).decision
        assert created.owner_id == user.id
        assert lifecycle.creation_rules_for(user, tenant_id=tenant.id)['can_set_owner'] is True


class TestWebCreate:

    @pytest.mark.parametrize('authority', SETTINGS)
    @pytest.mark.parametrize('role', ROLES)
    def test_each_setting_and_role(self, user_client, admin_client, steward_client, test_tenant,
                                   test_user, admin_user, steward_user, role, authority):
        _settings(test_tenant, status_change_authority=authority)
        client = _client_for(role, user_client, admin_client, steward_client)
        me = _user_for(role, test_user, admin_user, steward_user)
        response = client.post('/api/decisions', json={'title': f'{role} {authority}', 'owner_id': me.id})
        if _may_set_owner(role, authority):
            assert response.status_code == 201, response.get_json()
            assert response.get_json()['owner_id'] == me.id
        else:
            assert response.status_code == 403
            body = response.get_json()
            assert body['code'] == 'not_permitted' and body['action'] == 'change_owner'
            assert body['error'] == lifecycle.create_owner_refusal()
            assert ArchitectureDecision.query.filter_by(title=f'{role} {authority}').count() == 0

    def test_external_owner_email_is_refused_too(self, user_client, test_tenant):
        _settings(test_tenant, status_change_authority='owner_and_stewards')
        response = user_client.post('/api/decisions', json={'title': 'External',
                                                            'owner_email': 'boss@external.example'})
        assert response.status_code == 403 and response.get_json()['action'] == 'change_owner'

    def test_without_an_owner_a_member_may_create(self, user_client, test_tenant):
        _settings(test_tenant, status_change_authority='owner_and_stewards')
        response = user_client.post('/api/decisions', json={'title': 'Ownerless', 'owner_id': None,
                                                            'owner_email': ''})
        assert response.status_code == 201, response.get_json()
        assert response.get_json()['owner_id'] is None

    def test_the_reviewers_sequence_is_refused_at_the_first_step(self, user_client, test_tenant, test_user):
        """Create naming yourself owner, then accept: refused when creating, and the accept
        of an ownerless decision is refused too."""
        _settings(test_tenant, status_change_authority='owner_and_stewards')
        response = user_client.post('/api/decisions', json={'title': 'Self owned', 'owner_id': test_user.id})
        assert response.status_code == 403
        assert response.get_json()['action'] == 'change_owner'
        assert ArchitectureDecision.query.filter_by(title='Self owned').count() == 0

        created = user_client.post('/api/decisions', json={'title': 'Self owned'}).get_json()
        assert created['owner_id'] is None
        assert created['status_rules']['can_change_status'] is False
        accepted = user_client.post(f"/api/decisions/{created['id']}/status", json={'status': 'accepted'})
        assert accepted.status_code == 403
        assert accepted.get_json()['code'] == 'not_permitted'
        assert db.session.get(ArchitectureDecision, created['id']).status == 'proposed'
        # Nor can the member make themselves owner afterwards
        owned = user_client.put(f"/api/decisions/{created['id']}", json={'owner_id': test_user.id})
        assert owned.status_code == 403 and owned.get_json()['action'] == 'change_owner'


class TestCreationRules:

    @pytest.mark.parametrize('authority', SETTINGS)
    @pytest.mark.parametrize('role', ROLES)
    def test_can_set_owner_agrees_with_the_create_route(self, user_client, admin_client, steward_client,
                                                        test_tenant, test_user, admin_user, steward_user,
                                                        role, authority):
        _settings(test_tenant, status_change_authority=authority)
        client = _client_for(role, user_client, admin_client, steward_client)
        rules = client.get('/api/decisions/creation-rules').get_json()
        expected = _may_set_owner(role, authority)
        assert rules['can_set_owner'] is expected
        if expected:
            assert rules['cannot_set_owner_reason'] is None
        else:
            assert rules['cannot_set_owner_reason'] == lifecycle.create_owner_refusal()
        me = _user_for(role, test_user, admin_user, steward_user)
        response = client.post('/api/decisions', json={'title': f'rules {role} {authority}', 'owner_id': me.id})
        assert (response.status_code == 201) is expected
        if not expected:
            assert response.get_json()['error'] == rules['cannot_set_owner_reason']
