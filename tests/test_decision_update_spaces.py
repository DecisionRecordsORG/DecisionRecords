"""
PUT /api/decisions/<id> with only space_ids changed saves the spaces.

It used to answer 200 with the decision unchanged: the "nothing changed" check compared the
text, the owner and the links but not the spaces, and returned before they were applied. The
decision page's edit form sends the spaces this way.
"""
from models import db, ArchitectureDecision, DecisionHistory, DecisionSpace, Space
from tests.test_api_integration import (  # noqa: F401  (fixtures)
    TEST_USER_PASSWORD, api_app, api_client, master_account, master_client, test_tenant, test_user,
    admin_user, user_client, admin_client, attach_csrf_header,
)


def _space(tenant, name):
    space = Space(tenant_id=tenant.id, name=name)
    db.session.add(space)
    db.session.commit()
    return space


def _create(client, **body):
    body.setdefault('title', 'Choose a supplier for packaging')
    response = client.post('/api/decisions', json=body)
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def _space_ids(decision_id):
    return sorted(link.space_id for link in DecisionSpace.query.filter_by(decision_id=decision_id))


def _history_count(decision_id):
    return DecisionHistory.query.filter_by(decision_id=decision_id).count()


class TestSpacesOnlyUpdate:
    def test_adding_a_space_alone_is_saved(self, test_tenant, user_client):
        packaging = _space(test_tenant, 'Packaging')
        decision = _create(user_client)
        before = _history_count(decision['id'])

        response = user_client.put(f"/api/decisions/{decision['id']}", json={'space_ids': [packaging.id]})

        assert response.status_code == 200, response.get_json()
        assert _space_ids(decision['id']) == [packaging.id]
        assert [s['id'] for s in response.get_json()['spaces']] == [packaging.id]
        # Recorded as an edit that changed the spaces, as an owner-only change is
        assert _history_count(decision['id']) == before + 1

    def test_moving_and_clearing_spaces_alone_are_saved(self, test_tenant, user_client):
        packaging, logistics = _space(test_tenant, 'Packaging'), _space(test_tenant, 'Logistics')
        decision = _create(user_client, space_ids=[packaging.id])
        assert _space_ids(decision['id']) == [packaging.id]

        assert user_client.put(f"/api/decisions/{decision['id']}",
                               json={'space_ids': [logistics.id]}).status_code == 200
        assert _space_ids(decision['id']) == [logistics.id]

        assert user_client.put(f"/api/decisions/{decision['id']}", json={'space_ids': []}).status_code == 200
        assert _space_ids(decision['id']) == []

    def test_the_same_spaces_again_change_nothing(self, test_tenant, user_client):
        packaging = _space(test_tenant, 'Packaging')
        decision = _create(user_client, space_ids=[packaging.id])
        before = _history_count(decision['id'])

        response = user_client.put(f"/api/decisions/{decision['id']}", json={'space_ids': [packaging.id]})

        assert response.status_code == 200
        assert _space_ids(decision['id']) == [packaging.id]
        assert _history_count(decision['id']) == before

    def test_another_organisations_space_is_refused(self, test_tenant, user_client):
        decision = _create(user_client)
        response = user_client.put(f"/api/decisions/{decision['id']}", json={'space_ids': [987654]})

        assert response.status_code == 400
        assert 'Invalid space IDs' in response.get_json()['error']
        assert _space_ids(decision['id']) == []

    def test_ids_that_are_not_ids_are_refused_not_ignored(self, test_tenant, user_client):
        decision = _create(user_client)
        response = user_client.put(f"/api/decisions/{decision['id']}", json={'space_ids': [[1]]})

        assert response.status_code == 400
        assert _space_ids(decision['id']) == []
        assert db.session.get(ArchitectureDecision, decision['id']) is not None
