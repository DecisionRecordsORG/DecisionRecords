"""
GET /api/decisions carries each decision's spaces, so the decision list and
the bulk type card can filter by space.

Each decision has `spaces`: a list of {id, name, is_default}, the default
space first and then by name, empty for a decision in no space. The spaces of
the whole list are read in one query, whatever the number of decisions, and
only spaces of the caller's own organisation are ever named.
"""
import os
import sys

import pytest
import sqlalchemy as sa

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import (
    db, ArchitectureDecision, DecisionSpace, MaturityState, Space, Tenant, User, VisibilityPolicy
)
from tests.test_api_integration import api_app, test_tenant, test_user, user_client  # noqa: F401  (fixtures)


def _space(tenant, name, is_default=False):
    space = Space(tenant_id=tenant.id, name=name, is_default=is_default,
                  visibility_policy=VisibilityPolicy.TENANT_VISIBLE)
    db.session.add(space)
    db.session.flush()
    return space


def _decision(tenant, user, title, number, spaces=()):
    decision = ArchitectureDecision(
        title=title, context='Context', decision='Decision', consequences='Consequences',
        status='proposed', domain=tenant.domain, tenant_id=tenant.id,
        created_by_id=user.id, decision_number=number,
    )
    db.session.add(decision)
    db.session.flush()
    for space in spaces:
        db.session.add(DecisionSpace(decision_id=decision.id, space_id=space.id))
    db.session.flush()
    return decision


def _by_title(response):
    assert response.status_code == 200, response.get_data(as_text=True)
    return {item['title']: item for item in response.get_json()}


@pytest.fixture
def session(api_app):
    return db.session


@pytest.fixture
def sample_tenant(test_tenant):
    return test_tenant


@pytest.fixture
def sample_user(test_user):
    return test_user


@pytest.fixture
def authenticated_client(user_client):
    return user_client


@pytest.fixture
def two_spaces(session, sample_tenant, sample_user):
    general = _space(sample_tenant, 'General', is_default=True)
    finance = _space(sample_tenant, 'Finance')
    people = _space(sample_tenant, 'People')
    session.commit()
    return {'general': general, 'finance': finance, 'people': people}


class TestListPayload:

    def test_each_decision_carries_its_spaces_in_the_list_shape(self, session, sample_tenant, sample_user,
                                                                 two_spaces, authenticated_client):
        general, finance, people = two_spaces['general'], two_spaces['finance'], two_spaces['people']
        _decision(sample_tenant, sample_user, 'In general', 1, [general])
        _decision(sample_tenant, sample_user, 'In two', 2, [people, finance, general])
        _decision(sample_tenant, sample_user, 'In none', 3)
        session.commit()

        items = _by_title(authenticated_client.get('/api/decisions'))

        assert items['In general']['spaces'] == [{'id': general.id, 'name': 'General', 'is_default': True}]
        # default first, then by name
        assert items['In two']['spaces'] == [
            {'id': general.id, 'name': 'General', 'is_default': True},
            {'id': finance.id, 'name': 'Finance', 'is_default': False},
            {'id': people.id, 'name': 'People', 'is_default': False},
        ]
        assert items['In none']['spaces'] == []

    def test_a_space_whose_default_flag_is_null_counts_as_not_default(self, session, sample_tenant, sample_user,
                                                                      two_spaces, authenticated_client):
        legacy = _space(sample_tenant, 'archive')
        legacy.is_default = None
        session.flush()
        session.execute(sa.text('UPDATE spaces SET is_default = NULL WHERE id = :id'), {'id': legacy.id})
        _decision(sample_tenant, sample_user, 'Old', 1, [legacy, two_spaces['people'], two_spaces['general']])
        session.commit()

        spaces = _by_title(authenticated_client.get('/api/decisions'))['Old']['spaces']

        # default first; then by name without regard to case ('archive' before 'People')
        assert spaces == [
            {'id': two_spaces['general'].id, 'name': 'General', 'is_default': True},
            {'id': legacy.id, 'name': 'archive', 'is_default': False},
            {'id': two_spaces['people'].id, 'name': 'People', 'is_default': False},
        ]

    def test_the_list_carries_no_other_space_fields(self, session, sample_tenant, sample_user, two_spaces,
                                                    authenticated_client):
        _decision(sample_tenant, sample_user, 'One', 1, [two_spaces['finance']])
        session.commit()

        item = _by_title(authenticated_client.get('/api/decisions'))['One']

        assert set(item['spaces'][0]) == {'id', 'name', 'is_default'}

    def test_an_organisation_without_spaces_gets_empty_lists(self, session, sample_tenant, sample_user,
                                                             authenticated_client):
        _decision(sample_tenant, sample_user, 'Lonely', 1)
        session.commit()

        items = _by_title(authenticated_client.get('/api/decisions'))

        assert items['Lonely']['spaces'] == []

    def test_a_deleted_space_no_longer_appears(self, session, sample_tenant, sample_user, two_spaces,
                                               authenticated_client):
        _decision(sample_tenant, sample_user, 'Moved', 1, [two_spaces['finance'], two_spaces['people']])
        session.commit()
        session.delete(two_spaces['people'])
        session.commit()

        items = _by_title(authenticated_client.get('/api/decisions'))

        assert [space['name'] for space in items['Moved']['spaces']] == ['Finance']

    def test_the_single_decision_endpoint_is_unchanged(self, session, sample_tenant, sample_user, two_spaces,
                                                       authenticated_client):
        decision = _decision(sample_tenant, sample_user, 'Detail', 1, [two_spaces['finance']])
        session.commit()

        response = authenticated_client.get(f'/api/decisions/{decision.id}')

        assert response.status_code == 200
        space = response.get_json()['spaces'][0]
        # the decision page keeps the full space record
        assert space['id'] == two_spaces['finance'].id
        assert 'visibility_policy' in space and 'tenant_id' in space


class TestTenantIsolation:

    def test_a_space_of_another_organisation_is_never_named(self, session, sample_tenant, sample_user,
                                                            two_spaces, authenticated_client):
        other = Tenant(domain='other.org', name='Other', status='active', maturity_state=MaturityState.BOOTSTRAP)
        session.add(other)
        session.flush()
        other_user = User(email='someone@other.org', sso_domain='other.org', auth_type='local', email_verified=True)
        session.add(other_user)
        session.flush()
        secret = _space(other, 'Acquisition plans')
        _decision(other, other_user, 'Their decision', 1, [secret])
        # A stray link from our decision to their space (it cannot be made through
        # the API) must still not leak the space's name
        mine = _decision(sample_tenant, sample_user, 'Mine', 1, [two_spaces['finance']])
        session.add(DecisionSpace(decision_id=mine.id, space_id=secret.id))
        session.commit()

        response = authenticated_client.get('/api/decisions')
        items = _by_title(response)

        assert 'Their decision' not in items
        assert [space['name'] for space in items['Mine']['spaces']] == ['Finance']
        assert 'Acquisition plans' not in response.get_data(as_text=True)

    def test_spaces_of_a_deleted_decision_are_not_read(self, session, sample_tenant, sample_user, two_spaces,
                                                       authenticated_client):
        from datetime import datetime, timezone
        gone = _decision(sample_tenant, sample_user, 'Gone', 1, [two_spaces['finance']])
        gone.deleted_at = datetime.now(timezone.utc)
        session.commit()

        assert 'Gone' not in _by_title(authenticated_client.get('/api/decisions'))


class TestQueryCount:

    @staticmethod
    def _space_queries(client):
        statements = []

        def before(conn, cursor, statement, *args):
            statements.append(statement)

        sa.event.listen(db.engine, 'before_cursor_execute', before)
        try:
            response = client.get('/api/decisions')
        finally:
            sa.event.remove(db.engine, 'before_cursor_execute', before)
        assert response.status_code == 200
        return response.get_json(), [s for s in statements if 'decision_spaces' in s or 'FROM spaces' in s]

    def test_spaces_are_read_in_one_query_whatever_the_number_of_decisions(self, session, sample_tenant,
                                                                           sample_user, two_spaces,
                                                                           authenticated_client):
        spaces = list(two_spaces.values())
        for number in range(1, 4):
            _decision(sample_tenant, sample_user, f'Small {number}', number, spaces[:2])
        session.commit()
        payload, small = self._space_queries(authenticated_client)
        assert len(payload) == 3

        for number in range(4, 31):
            _decision(sample_tenant, sample_user, f'Large {number}', number, spaces)
        session.commit()
        session.expire_all()
        payload, large = self._space_queries(authenticated_client)
        assert len(payload) == 30
        assert all(item['spaces'] for item in payload)

        assert len(small) == 1
        assert len(large) == 1
