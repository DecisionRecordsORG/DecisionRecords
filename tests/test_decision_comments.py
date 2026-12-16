"""
Comments on a decision through the web routes (both editions).

GET/POST /api/decisions/<id>/comments and DELETE /api/decisions/<id>/comments/<comment_id>
go through decision_comments.py, the module the MCP server uses too: one length limit, one
sanitiser, the channel recorded, the same delete rule. A comment is not a decision history
entry. Another organisation's decision or comment answers 404, like the decision routes.
"""
from datetime import datetime, timezone

import pytest
from sqlalchemy import event

import decision_comments
from models import (
    db, ArchitectureDecision, AuditLog, DecisionComment, DecisionHistory, GlobalRole, MaturityState,
    Tenant, TenantMembership, User,
)
from tests.test_api_integration import (  # noqa: F401  (fixtures)
    TEST_USER_PASSWORD, api_app, api_client, master_account, master_client, test_tenant, test_user,
    admin_user, user_client, admin_client, attach_csrf_header,
)


def _login(app, user):
    client = app.test_client()
    response = client.post('/api/auth/login', json={'email': user.email, 'password': TEST_USER_PASSWORD})
    assert response.status_code == 200, response.data
    attach_csrf_header(client, response)
    return client


def _user(tenant, email, first, last, role=GlobalRole.USER):
    user = User(email=email, sso_domain=tenant.domain, auth_type='local', email_verified=True)
    user.set_name(first_name=first, last_name=last)
    user.set_password(TEST_USER_PASSWORD)
    db.session.add(user)
    db.session.flush()
    db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=role))
    db.session.commit()
    return user


@pytest.fixture
def mature_tenant(test_tenant):
    """A mature organisation: a provisional admin is not a moderator there."""
    test_tenant.maturity_state = MaturityState.MATURE
    db.session.commit()
    return test_tenant


@pytest.fixture
def colleague(api_app, test_tenant):
    return _user(test_tenant, 'colleague@testdomain.com', 'Rosa', 'Lindqvist')


@pytest.fixture
def colleague_client(api_app, colleague):
    return _login(api_app, colleague)


@pytest.fixture
def outsider_client(api_app):
    other = Tenant(domain='elsewhere.example', name='Elsewhere', status='active',
                   maturity_state=MaturityState.MATURE)
    db.session.add(other)
    db.session.commit()
    return _login(api_app, _user(other, 'someone@elsewhere.example', 'Out', 'Sider'))


def _create(client, **body):
    body.setdefault('title', 'Choose a supplier for packaging')
    response = client.post('/api/decisions', json=body)
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def _comment(client, decision_id, body='Looks right to me.'):
    return client.post(f'/api/decisions/{decision_id}/comments', json={'body': body})


class TestListAndAdd:

    def test_a_new_decision_has_no_comments(self, user_client):
        decision = _create(user_client)
        response = user_client.get(f"/api/decisions/{decision['id']}/comments")
        assert response.status_code == 200
        assert response.get_json() == []
        page = user_client.get(f"/api/decisions/{decision['id']}").get_json()
        assert page['comments'] == [] and page['comment_count'] == 0

    def test_add_a_comment(self, user_client, test_user):
        decision = _create(user_client)
        response = _comment(user_client, decision['id'], 'First line\nSecond line')
        assert response.status_code == 201
        comment = response.get_json()
        assert comment['body'] == 'First line\nSecond line', 'line breaks are kept'
        assert comment['author'] == 'Test User'
        assert comment['user_id'] == test_user.id
        assert comment['channel'] == 'web'
        assert comment['can_delete'] is True
        assert comment['created_at']

        listed = user_client.get(f"/api/decisions/{decision['id']}/comments").get_json()
        assert [c['id'] for c in listed] == [comment['id']]
        page = user_client.get(f"/api/decisions/{decision['id']}").get_json()
        assert page['comment_count'] == 1
        assert [c['id'] for c in page['comments']] == [comment['id']]
        assert page['comments'][0]['can_delete'] is True
        [card] = [d for d in user_client.get('/api/decisions').get_json() if d['id'] == decision['id']]
        assert card['comment_count'] == 1

    def test_comments_are_listed_oldest_first(self, user_client, colleague_client):
        decision = _create(user_client)
        first = _comment(user_client, decision['id'], 'one').get_json()
        second = _comment(colleague_client, decision['id'], 'two').get_json()
        listed = user_client.get(f"/api/decisions/{decision['id']}/comments").get_json()
        assert [c['id'] for c in listed] == [first['id'], second['id']]
        assert [c['author'] for c in listed] == ['Test User', 'Rosa Lindqvist']
        assert [c['can_delete'] for c in listed] == [True, False]

    def test_a_comment_is_not_a_history_entry_and_does_not_touch_the_decision(self, user_client):
        decision = _create(user_client)
        before = db.session.get(ArchitectureDecision, decision['id']).updated_at
        entries = DecisionHistory.query.filter_by(decision_id=decision['id']).count()

        created = _comment(user_client, decision['id']).get_json()
        user_client.delete(f"/api/decisions/{decision['id']}/comments/{created['id']}")

        db.session.expire_all()
        assert DecisionHistory.query.filter_by(decision_id=decision['id']).count() == entries
        assert db.session.get(ArchitectureDecision, decision['id']).updated_at == before

    def test_text_is_stored_escaped_like_decision_text(self, user_client):
        decision = _create(user_client)
        comment = _comment(user_client, decision['id'], 'R&D says 5 < 6 <script>alert(1)</script>').get_json()
        assert '<script>' not in comment['body']
        assert comment['body'].startswith('R&amp;D says 5 &lt; 6')

    @pytest.mark.parametrize('status', ['accepted', 'archived'])
    def test_any_status_takes_comments(self, user_client, status):
        decision = _create(user_client, status='accepted')
        if status == 'archived':
            changed = user_client.post(f"/api/decisions/{decision['id']}/status", json={'status': 'archived'})
            assert changed.status_code == 200, changed.get_json()
        assert _comment(user_client, decision['id']).status_code == 201

    def test_a_superseded_decision_takes_comments(self, user_client):
        older = _create(user_client, title='Older', status='accepted')
        _create(user_client, title='Newer', supersedes_decision_id=older['id'])
        assert db.session.get(ArchitectureDecision, older['id']).status == 'superseded'
        assert _comment(user_client, older['id']).status_code == 201


class TestValidation:

    @pytest.mark.parametrize('payload', [{}, {'body': ''}, {'body': '   \n  '}, {'body': None}])
    def test_empty_text_is_refused(self, user_client, payload):
        decision = _create(user_client)
        response = user_client.post(f"/api/decisions/{decision['id']}/comments", json=payload)
        assert response.status_code == 400
        assert response.get_json()['code'] == 'comment_empty'
        assert DecisionComment.query.count() == 0

    def test_no_json_is_refused(self, user_client):
        decision = _create(user_client)
        response = user_client.post(f"/api/decisions/{decision['id']}/comments", data='x',
                                    content_type='text/plain')
        assert response.status_code == 400

    @pytest.mark.parametrize('body', [42, ['a'], {'text': 'a'}])
    def test_text_that_is_not_a_string_is_refused(self, user_client, body):
        decision = _create(user_client)
        response = user_client.post(f"/api/decisions/{decision['id']}/comments", json={'body': body})
        assert response.status_code == 400
        assert response.get_json()['code'] == 'comment_invalid'

    def test_the_limit_is_on_what_was_written_and_longer_is_refused_not_cut(self, user_client):
        decision = _create(user_client)
        limit = decision_comments.MAX_LENGTH
        ok = _comment(user_client, decision['id'], '<' * limit)
        assert ok.status_code == 201, 'escaping may make the stored text longer than the limit'
        assert ok.get_json()['body'] == '&lt;' * limit

        too_long = _comment(user_client, decision['id'], 'a' * (limit + 1))
        assert too_long.status_code == 400
        assert too_long.get_json()['code'] == 'comment_too_long'
        assert '10,000' in too_long.get_json()['error']
        assert DecisionComment.query.count() == 1


class TestAccess:

    def test_another_organisations_decision_is_not_found(self, user_client, outsider_client):
        decision = _create(user_client)
        comment = _comment(user_client, decision['id']).get_json()
        assert outsider_client.get(f"/api/decisions/{decision['id']}/comments").status_code == 404
        assert _comment(outsider_client, decision['id']).status_code == 404
        assert outsider_client.delete(
            f"/api/decisions/{decision['id']}/comments/{comment['id']}").status_code == 404
        assert DecisionComment.query.count() == 1
        assert db.session.get(DecisionComment, comment['id']).deleted_at is None

    def test_a_comment_of_another_decision_is_not_found(self, user_client):
        first = _create(user_client, title='First')
        second = _create(user_client, title='Second')
        comment = _comment(user_client, first['id']).get_json()
        response = user_client.delete(f"/api/decisions/{second['id']}/comments/{comment['id']}")
        assert response.status_code == 404
        assert db.session.get(DecisionComment, comment['id']).deleted_at is None

    def test_an_unknown_comment_is_not_found(self, user_client):
        decision = _create(user_client)
        assert user_client.delete(f"/api/decisions/{decision['id']}/comments/999999").status_code == 404

    def test_a_deleted_decision_is_not_found(self, admin_client, user_client):
        decision = _create(user_client)
        comment = _comment(user_client, decision['id']).get_json()
        assert admin_client.delete(f"/api/decisions/{decision['id']}").status_code == 200
        assert user_client.get(f"/api/decisions/{decision['id']}/comments").status_code == 404
        assert _comment(user_client, decision['id']).status_code == 404
        assert user_client.delete(
            f"/api/decisions/{decision['id']}/comments/{comment['id']}").status_code == 404

    def test_super_admin_is_refused(self, user_client, master_client):
        decision = _create(user_client)
        comment = _comment(user_client, decision['id']).get_json()
        assert master_client.get(f"/api/decisions/{decision['id']}/comments").status_code == 403
        assert _comment(master_client, decision['id']).status_code == 403
        assert master_client.delete(
            f"/api/decisions/{decision['id']}/comments/{comment['id']}").status_code == 403

    def test_signed_out_is_refused(self, user_client, api_app):
        decision = _create(user_client)
        anonymous = api_app.test_client()
        assert anonymous.get(f"/api/decisions/{decision['id']}/comments").status_code == 401
        assert anonymous.post(f"/api/decisions/{decision['id']}/comments",
                              json={'body': 'x'}).status_code in (401, 403)


class TestDelete:

    def test_the_author_deletes_their_own_comment(self, user_client, test_user):
        decision = _create(user_client)
        comment = _comment(user_client, decision['id']).get_json()
        response = user_client.delete(f"/api/decisions/{decision['id']}/comments/{comment['id']}")
        assert response.status_code == 200
        assert response.get_json() == {'message': 'Comment deleted'}

        stored = db.session.get(DecisionComment, comment['id'])
        assert stored.deleted_at is not None and stored.deleted_by_id == test_user.id
        assert user_client.get(f"/api/decisions/{decision['id']}/comments").get_json() == []
        assert user_client.get(f"/api/decisions/{decision['id']}").get_json()['comment_count'] == 0
        assert AuditLog.query.filter_by(target_entity='decision_comment').count() == 0, \
            'deleting your own comment is not an admin action'

    def test_deleting_twice_is_not_found(self, user_client):
        decision = _create(user_client)
        comment = _comment(user_client, decision['id']).get_json()
        user_client.delete(f"/api/decisions/{decision['id']}/comments/{comment['id']}")
        assert user_client.delete(
            f"/api/decisions/{decision['id']}/comments/{comment['id']}").status_code == 404

    def test_a_member_cannot_delete_someone_elses_comment(self, mature_tenant, user_client, colleague_client):
        decision = _create(user_client)
        comment = _comment(user_client, decision['id']).get_json()
        response = colleague_client.delete(f"/api/decisions/{decision['id']}/comments/{comment['id']}")
        assert response.status_code == 403
        assert response.get_json()['code'] == 'not_permitted'
        assert db.session.get(DecisionComment, comment['id']).deleted_at is None
        listed = colleague_client.get(f"/api/decisions/{decision['id']}/comments").get_json()
        assert listed[0]['can_delete'] is False

    def test_an_admin_deletes_anyones_comment_and_it_is_audited(self, mature_tenant, user_client, admin_client,
                                                                 admin_user, test_user):
        decision = _create(user_client)
        comment = _comment(user_client, decision['id'], 'Private remark').get_json()
        listed = admin_client.get(f"/api/decisions/{decision['id']}/comments").get_json()
        assert listed[0]['can_delete'] is True

        response = admin_client.delete(f"/api/decisions/{decision['id']}/comments/{comment['id']}")
        assert response.status_code == 200
        stored = db.session.get(DecisionComment, comment['id'])
        assert stored.deleted_by_id == admin_user.id

        [entry] = AuditLog.query.filter_by(target_entity='decision_comment').all()
        assert entry.action_type == AuditLog.ACTION_DELETE
        assert entry.actor_user_id == admin_user.id
        assert entry.target_id == comment['id']
        assert entry.details == {'decision_id': decision['id'], 'author_user_id': test_user.id}
        assert 'Private remark' not in str(entry.details)

    def test_a_steward_deletes_anyones_comment(self, mature_tenant, api_app, user_client):
        steward = _user(mature_tenant, 'steward2@testdomain.com', 'Sam', 'Steward', GlobalRole.STEWARD)
        decision = _create(user_client)
        comment = _comment(user_client, decision['id']).get_json()
        response = _login(api_app, steward).delete(f"/api/decisions/{decision['id']}/comments/{comment['id']}")
        assert response.status_code == 200

    def test_a_provisional_admin_moderates_only_while_the_organisation_is_new(self, api_app, test_tenant,
                                                                               user_client):
        provisional = _user(test_tenant, 'first@testdomain.com', 'Pia', 'First', GlobalRole.PROVISIONAL_ADMIN)
        client = _login(api_app, provisional)
        decision = _create(user_client)
        first = _comment(user_client, decision['id']).get_json()
        second = _comment(user_client, decision['id']).get_json()
        assert client.delete(f"/api/decisions/{decision['id']}/comments/{first['id']}").status_code == 200

        test_tenant.maturity_state = MaturityState.MATURE
        db.session.commit()
        assert client.delete(f"/api/decisions/{decision['id']}/comments/{second['id']}").status_code == 403


class TestOlderDecisionsWithoutTenantId:
    """Decisions from before tenant_id was filled in are tied to their organisation by domain."""

    def _orphan(self, client):
        decision = _create(client)
        db.session.get(ArchitectureDecision, decision['id']).tenant_id = None
        db.session.commit()
        return decision

    def test_an_admin_still_deletes_anyones_comment(self, mature_tenant, user_client, admin_client, admin_user):
        decision = self._orphan(user_client)
        comment = _comment(user_client, decision['id']).get_json()
        listed = admin_client.get(f"/api/decisions/{decision['id']}/comments").get_json()
        assert listed[0]['can_delete'] is True
        response = admin_client.delete(f"/api/decisions/{decision['id']}/comments/{comment['id']}")
        assert response.status_code == 200
        assert db.session.get(DecisionComment, comment['id']).deleted_by_id == admin_user.id
        stored = db.session.get(DecisionComment, comment['id'])
        assert stored.tenant_id == mature_tenant.id

    def test_a_member_still_cannot(self, mature_tenant, user_client, colleague_client):
        decision = self._orphan(user_client)
        comment = _comment(user_client, decision['id']).get_json()
        assert colleague_client.delete(
            f"/api/decisions/{decision['id']}/comments/{comment['id']}").status_code == 403


class TestQueries:

    def _count_queries(self, client, url):
        statements = []

        def record(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(db.engine, 'before_cursor_execute', record)
        try:
            response = client.get(url)
        finally:
            event.remove(db.engine, 'before_cursor_execute', record)
        assert response.status_code == 200
        return len(statements)

    def test_listing_comments_does_not_query_per_comment(self, api_app, user_client, test_tenant):
        decision = _create(user_client)
        _comment(user_client, decision['id'])
        url = f"/api/decisions/{decision['id']}/comments"
        db.session.expire_all()
        with_one = self._count_queries(user_client, url)

        for index in range(9):
            author = _user(test_tenant, f'person{index}@testdomain.com', f'Person{index}', 'Example')
            decision_comments.add_comment(
                db.session.get(ArchitectureDecision, decision['id']), author=author,
                body=f'Comment {index}', channel='web')
        db.session.commit()
        db.session.expire_all()

        with_ten = self._count_queries(user_client, url)
        assert len(user_client.get(url).get_json()) == 10
        assert with_ten == with_one

    def test_the_decision_page_does_not_query_per_comment(self, api_app, user_client, test_tenant):
        decision = _create(user_client)
        _comment(user_client, decision['id'])
        url = f"/api/decisions/{decision['id']}"
        db.session.expire_all()
        with_one = self._count_queries(user_client, url)
        for index in range(5):
            author = _user(test_tenant, f'reader{index}@testdomain.com', f'Reader{index}', 'Example')
            decision_comments.add_comment(
                db.session.get(ArchitectureDecision, decision['id']), author=author,
                body=f'Comment {index}', channel='web')
        db.session.commit()
        db.session.expire_all()
        assert self._count_queries(user_client, url) == with_one


class TestModule:

    def test_an_unknown_channel_is_a_programming_error(self, user_client):
        decision = db.session.get(ArchitectureDecision, _create(user_client)['id'])
        with pytest.raises(ValueError):
            decision_comments.add_comment(decision, author=None, body='x', channel='carrier pigeon')

    def test_a_comment_without_an_account_shows_the_stored_name(self, user_client):
        decision = db.session.get(ArchitectureDecision, _create(user_client)['id'])
        comment = decision_comments.add_comment(decision, author=None, body='x', channel='slack')
        comment.author_display = 'jo.bloggs@example.org'
        assert decision_comments.author_name(comment) == 'jo.bloggs', 'never a full email address'
        comment.author_display = 'Former Member'
        assert decision_comments.author_name(comment) == 'Former Member'
        comment.author_display = None
        assert decision_comments.author_name(comment) == 'Unknown'

    def test_older_comments_have_no_channel(self, user_client, test_user):
        decision = db.session.get(ArchitectureDecision, _create(user_client)['id'])
        comment = decision_comments.add_comment(decision, author=test_user, body='x', channel='web')
        comment.channel = None
        db.session.commit()
        [listed] = user_client.get(f'/api/decisions/{decision.id}/comments').get_json()
        assert listed['channel'] is None


class TestTestRoute:

    def test_the_test_route_adds_a_comment_through_another_channel(self, api_client, user_client, test_user):
        decision = _create(user_client)
        response = api_client.post('/api/test/add-comment', json={
            'decision_id': decision['id'], 'email': test_user.email, 'body': 'From an assistant', 'channel': 'mcp'})
        assert response.status_code == 201, response.get_json()
        [listed] = user_client.get(f"/api/decisions/{decision['id']}/comments").get_json()
        assert listed['channel'] == 'mcp' and listed['author'] == 'Test User'

    def test_the_test_route_refuses_an_unknown_channel_or_an_outsider(self, api_client, user_client):
        decision = _create(user_client)
        assert api_client.post('/api/test/add-comment', json={
            'decision_id': decision['id'], 'email': 'user@testdomain.com', 'body': 'x',
            'channel': 'fax'}).status_code == 400
        assert api_client.post('/api/test/add-comment', json={
            'decision_id': decision['id'], 'email': 'nobody@elsewhere.example', 'body': 'x'}).status_code == 400
