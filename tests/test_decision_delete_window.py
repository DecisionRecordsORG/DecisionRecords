"""
The deletion rate limit through the real route (Community Edition).

The window start is stored in a naive DateTime column, so it comes back naive;
the route compares it with "now" and must not mix naive and aware values.
Rule (unchanged): more than 3 deletions in 5 minutes suspends deletion for an hour.
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from models import db, TenantMembership
from tests.test_api_integration import (  # noqa: F401  (fixtures)
    api_app, api_client, master_account, master_client, test_tenant, test_user, admin_user, user_client,
    admin_client,
)


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _create(client, title):
    response = client.post('/api/decisions', json={'title': title})
    assert response.status_code == 201, response.get_json()
    return response.get_json()['id']


def _membership(admin_user):
    return TenantMembership.query.filter_by(user_id=admin_user.id).first()


def _delete(client, decision_id):
    return client.delete(f'/api/decisions/{decision_id}')


class TestDeletionWindow:

    def test_two_deletions_in_a_row_succeed(self, admin_client, admin_user):
        first, second = _create(admin_client, 'One'), _create(admin_client, 'Two')

        assert _delete(admin_client, first).status_code == 200
        response = _delete(admin_client, second)

        assert response.status_code == 200, response.get_json()
        assert _membership(admin_user).deletion_count == 2

    def test_fourth_deletion_in_the_window_is_rate_limited(self, admin_client, admin_user):
        ids = [_create(admin_client, f'D{i}') for i in range(4)]

        for decision_id in ids[:3]:
            assert _delete(admin_client, decision_id).status_code == 200
        response = _delete(admin_client, ids[3])

        assert response.status_code == 429
        assert _membership(admin_user).deletion_rate_limited_at is not None

    def test_expired_window_starts_a_new_count(self, admin_client, admin_user):
        ids = [_create(admin_client, f'D{i}') for i in range(2)]
        membership = _membership(admin_user)
        membership.deletion_count = 3
        membership.deletion_count_window_start = _utcnow() - timedelta(minutes=6)
        db.session.commit()

        assert _delete(admin_client, ids[0]).status_code == 200

        membership = _membership(admin_user)
        assert membership.deletion_count == 1
        assert _utcnow() - membership.deletion_count_window_start < timedelta(minutes=1)
        assert _delete(admin_client, ids[1]).status_code == 200

    def test_window_still_open_keeps_counting(self, admin_client, admin_user):
        decision_id = _create(admin_client, 'D')
        membership = _membership(admin_user)
        membership.deletion_count = 2
        started = _utcnow() - timedelta(minutes=4)
        membership.deletion_count_window_start = started
        db.session.commit()

        assert _delete(admin_client, decision_id).status_code == 200

        membership = _membership(admin_user)
        assert membership.deletion_count == 3
        assert membership.deletion_count_window_start == started

    def test_suspension_lasts_an_hour(self, admin_client, admin_user):
        first, second = _create(admin_client, 'One'), _create(admin_client, 'Two')
        membership = _membership(admin_user)
        membership.deletion_rate_limited_at = _utcnow() - timedelta(minutes=30)
        db.session.commit()
        assert _delete(admin_client, first).status_code == 429

        membership.deletion_rate_limited_at = _utcnow() - timedelta(minutes=61)
        db.session.commit()
        assert _delete(admin_client, second).status_code == 200


class TestResendVerificationWindow:
    """The 2-minute resend limit compares a stored (naive) created_at with now."""

    def _pending(self, minutes_ago):
        from models import EmailVerification
        created = _utcnow() - timedelta(minutes=minutes_ago)
        row = EmailVerification(
            email='someone@example.com', token=f'tok-{minutes_ago}', purpose='signup',
            domain='example.com', expires_at=_utcnow() + timedelta(hours=2), created_at=created,
        )
        db.session.add(row)
        db.session.commit()
        return row.token

    def test_resend_inside_two_minutes_is_quietly_refused(self, api_client):
        from models import EmailVerification
        token = self._pending(minutes_ago=1)

        response = api_client.post('/api/auth/resend-verification', json={'email': 'someone@example.com'})

        assert response.status_code == 200, response.get_json()
        assert [v.token for v in EmailVerification.query.all()] == [token]

    def test_resend_after_two_minutes_issues_a_new_token(self, api_client):
        from models import EmailVerification
        old = self._pending(minutes_ago=3)

        with patch('app.send_verification_email', return_value=True) as sent:
            response = api_client.post('/api/auth/resend-verification', json={'email': 'someone@example.com'})

        assert response.status_code == 200, response.get_json()
        assert sent.called
        tokens = [v.token for v in EmailVerification.query.all()]
        assert len(tokens) == 1 and tokens[0] != old
