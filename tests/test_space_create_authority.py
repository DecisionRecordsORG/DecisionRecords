"""
Who may create a space: admins and stewards (and a provisional admin), never
an ordinary member. POST /api/spaces is `steward_or_admin_required`, which
goes by the membership role.

The web app now shows "New space…" in the decision list's Space menu and in
the Spaces field of the decision form, greyed for members; it decides that
from the same membership role (`AuthService.canCreateSpaces`). These tests
hold the server to the rule the screens describe.
"""
import pytest

from models import db, GlobalRole, Space, TenantMembership, User
from tests.test_api_integration import (  # noqa: F401  (fixtures)
    TEST_USER_PASSWORD, admin_client, admin_user, api_app, attach_csrf_header, steward_user, test_tenant,
    test_user, user_client,
)


def _client_for(api_app, user):
    client = api_app.test_client()
    response = client.post('/api/auth/login', json={'email': user.email, 'password': TEST_USER_PASSWORD})
    assert response.status_code == 200, response.data
    attach_csrf_header(client, response)
    return client


def _space_names(tenant):
    return sorted(space.name for space in Space.query.filter_by(tenant_id=tenant.id).all())


class TestCreateSpaceAuthority:

    def test_an_ordinary_member_is_refused(self, user_client, test_tenant):
        response = user_client.post('/api/spaces', json={'name': 'Suppliers'})

        assert response.status_code == 403
        assert response.get_json()['error'] == 'Steward or admin access required'
        assert 'Suppliers' not in _space_names(test_tenant)

    def test_the_legacy_admin_flag_alone_does_not_let_a_member_create(self, api_app, test_tenant, test_user):
        """The screens go by the membership role, as this check does, not by users.is_admin."""
        test_user.is_admin = True
        db.session.commit()
        client = _client_for(api_app, test_user)

        response = client.post('/api/spaces', json={'name': 'Suppliers'})

        assert response.status_code == 403
        assert 'Suppliers' not in _space_names(test_tenant)

    def test_an_admin_creates_a_space(self, admin_client, test_tenant):
        response = admin_client.post('/api/spaces', json={
            'name': 'Suppliers', 'description': 'Contracts and reviews of the companies we buy from.',
        })

        assert response.status_code == 201
        body = response.get_json()
        assert body['name'] == 'Suppliers'
        assert body['description'] == 'Contracts and reviews of the companies we buy from.'
        assert body['is_default'] is False
        assert 'Suppliers' in _space_names(test_tenant)

    def test_a_steward_creates_a_space(self, api_app, steward_user, test_tenant):
        client = _client_for(api_app, steward_user)

        response = client.post('/api/spaces', json={'name': 'Trustees'})

        assert response.status_code == 201
        assert 'Trustees' in _space_names(test_tenant)

    def test_a_provisional_admin_creates_a_space(self, api_app, test_tenant, test_user):
        membership = TenantMembership.query.filter_by(user_id=test_user.id, tenant_id=test_tenant.id).one()
        membership.global_role = GlobalRole.PROVISIONAL_ADMIN
        db.session.commit()
        client = _client_for(api_app, test_user)

        response = client.post('/api/spaces', json={'name': 'Volunteers'})

        assert response.status_code == 201

    def test_a_taken_name_is_refused_with_a_reason_the_dialog_shows(self, admin_client, test_tenant):
        assert admin_client.post('/api/spaces', json={'name': 'Suppliers'}).status_code == 201

        response = admin_client.post('/api/spaces', json={'name': 'Suppliers'})

        assert response.status_code == 400
        assert response.get_json()['error'] == 'A space with this name already exists'

    def test_a_blank_name_is_refused(self, admin_client):
        response = admin_client.post('/api/spaces', json={'name': '   '})

        assert response.status_code == 400
        assert response.get_json()['error'] == 'Space name is required'
