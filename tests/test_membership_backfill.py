"""
Every admitted account is a member of its own organisation.

Decision emails go to the members of the decision's organisation
(`tenant_memberships`). Some paths admitted a person without a membership row:
an access request approved by an administrator or automatically, the
organisation's own SSO (OIDC) sign-in, email sign-up for an address that
already had an account, and the Teams bot for a person it knew from an older
mapping. They now add an ordinary membership in the same commit
(`governance.ensure_own_organisation_membership`), and migration 2.14.0 adds
one for each existing account that has none.

- The migration: which accounts get a membership, which are skipped
  (anonymised, deleted, waiting for deletion, Teams placeholder, no
  organisation, deleted organisation, already a member), the role (always the
  ordinary one, also for an account with the legacy `users.is_admin` flag,
  which keeps that flag and stays an administrator), joined_at, and that a
  second run adds nothing.
- Each closed path adds exactly one membership, and a repeat adds none.
- A person admitted through an access request receives a decision email.
- The user limit counts the same accounts before and after.

Emails are recorded with tests/email_capture.py; nothing is sent.
"""
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import decision_lifecycle
import notifications
from migrations import MIGRATIONS, migrate_2_14_0
from models import (
    db, User, Tenant, TenantMembership, GlobalRole, MaturityState, AccessRequest,
    EmailConfig, EmailVerification, Space, PLACEHOLDER_EMAIL_SUFFIX,
)
from tests.email_capture import capture_emails
from tests.test_user_limit import (  # noqa: F401  (real_app is a fixture)
    real_app, DOMAIN, NEWCOMER, PASSWORD, make_member, make_tenant_with, admin_client,
    AdminApproval, AutomaticAdmission, TenantSso, VerifiedSignUp, VerifiedSignUpByLink,
)

OTHER = 'globex.test'


# ==================== Migration 2.14.0 ====================

def organisation(domain, deleted=False):
    tenant = Tenant(domain=domain, name=domain, status='active', maturity_state=MaturityState.BOOTSTRAP)
    if deleted:
        tenant.deleted_at = datetime.now(timezone.utc)
    db.session.add(tenant)
    db.session.commit()
    return tenant


def account(email, sso_domain=None, **fields):
    user = User(email=email, sso_domain=sso_domain or email.split('@')[1], auth_type='local', **fields)
    db.session.add(user)
    db.session.commit()
    return user


def memberships_of(user):
    return TenantMembership.query.filter_by(user_id=user.id).all()


class TestMigration:

    def test_is_registered_after_2_13_0(self):
        versions = [migration['version'] for migration in MIGRATIONS]
        assert versions[-1] == '2.14.0'
        assert versions.index('2.14.0') == versions.index('2.13.0') + 1

    def test_adds_an_ordinary_membership_to_each_admitted_account_without_one(self, app):
        acme = organisation(DOMAIN)
        created = datetime(2025, 3, 4, 5, 6, 7)
        first = account(f'approved@{DOMAIN}', created_at=created)
        second = account(f'sso@{DOMAIN}')

        assert migrate_2_14_0(db) == 2
        db.session.expire_all()

        for user in (first, second):
            rows = memberships_of(user)
            assert [(row.tenant_id, row.global_role) for row in rows] == [(acme.id, GlobalRole.USER)]
        joined = memberships_of(first)[0].joined_at
        assert joined.replace(tzinfo=None) == created
        assert memberships_of(first)[0].deletion_count == 0
        assert memberships_of(first)[0].ai_opt_out is False

    def test_skips_every_excluded_kind_of_account(self, app):
        organisation(DOMAIN)
        organisation(OTHER, deleted=True)
        now = datetime.now(timezone.utc)
        skipped = [
            account(f'anon@{DOMAIN}', is_anonymized=True),
            account(f'gone@{DOMAIN}', deleted_at=now),
            account(f'leaving@{DOMAIN}', deletion_requested_at=now),
            account(f'teams-1{PLACEHOLDER_EMAIL_SUFFIX}', sso_domain=DOMAIN),
            account(f'TEAMS-2{PLACEHOLDER_EMAIL_SUFFIX.upper()}', sso_domain=DOMAIN),
            account('alone@no-organisation.test'),
            account(f'deleted-org@{OTHER}'),
        ]
        kept = account(f'kept@{DOMAIN}')

        assert migrate_2_14_0(db) == 1

        for user in skipped:
            assert memberships_of(user) == [], user.email
        assert len(memberships_of(kept)) == 1

    def test_an_existing_membership_is_left_as_it_is(self, app):
        acme = organisation(DOMAIN)
        steward = account(f'steward@{DOMAIN}')
        joined = datetime(2024, 1, 1, 0, 0, 0)
        db.session.add(TenantMembership(user_id=steward.id, tenant_id=acme.id,
                                        global_role=GlobalRole.STEWARD, joined_at=joined))
        db.session.commit()

        assert migrate_2_14_0(db) == 0

        rows = memberships_of(steward)
        assert [(row.global_role, row.joined_at.replace(tzinfo=None)) for row in rows] == \
            [(GlobalRole.STEWARD, joined)]

    def test_a_member_of_another_organisation_also_joins_their_own(self, app):
        acme = organisation(DOMAIN)
        globex = organisation(OTHER)
        guest = account(f'guest@{DOMAIN}')
        db.session.add(TenantMembership(user_id=guest.id, tenant_id=globex.id, global_role=GlobalRole.USER))
        db.session.commit()

        assert migrate_2_14_0(db) == 1

        assert sorted(row.tenant_id for row in memberships_of(guest)) == sorted([acme.id, globex.id])

    def test_a_legacy_administrator_gets_the_ordinary_role_and_keeps_the_flag(self, app):
        import auth
        organisation(DOMAIN)
        admin = account(f'first@{DOMAIN}', is_admin=True)

        assert migrate_2_14_0(db) == 1
        db.session.expire_all()

        admin = db.session.get(User, admin.id)
        assert [row.global_role for row in memberships_of(admin)] == [GlobalRole.USER]
        assert admin.is_admin is True
        assert auth.is_tenant_admin(admin) is True

    def test_a_second_run_changes_nothing(self, app):
        organisation(DOMAIN)
        account(f'one@{DOMAIN}')
        account(f'two@{DOMAIN}')

        assert migrate_2_14_0(db) == 2
        assert migrate_2_14_0(db) == 0
        assert TenantMembership.query.count() == 2

    def test_logs_counts_and_never_an_address(self, app, caplog):
        organisation(DOMAIN)
        account(f'private.person@{DOMAIN}', is_admin=True)
        account(f'another.person@{DOMAIN}')

        with caplog.at_level('INFO', logger='migrations'):
            migrate_2_14_0(db)

        text = caplog.text
        assert 'Added 2 ordinary membership(s)' in text
        assert '1 of them administrators' in text
        assert 'person' not in text and DOMAIN not in text

    def test_works_on_an_early_schema_without_the_later_columns(self, app):
        """An early database: no tenants.deleted_at, no erasure columns on users,
        no ai_opt_out or deletion_count on tenant_memberships."""
        from migrations import column_exists
        organisation(DOMAIN)
        account(f'early@{DOMAIN}')
        db.session.remove()
        with db.engine.connect() as conn:
            for table, column in (('tenants', 'deleted_at'), ('users', 'is_anonymized'),
                                  ('users', 'deleted_at'), ('users', 'deletion_requested_at'),
                                  ('tenant_memberships', 'ai_opt_out'),
                                  ('tenant_memberships', 'deletion_count')):
                conn.execute(db.text(f'ALTER TABLE {table} DROP COLUMN {column}'))
            conn.commit()
        assert not column_exists(db, 'tenant_memberships', 'ai_opt_out')

        assert migrate_2_14_0(db) == 1
        assert migrate_2_14_0(db) == 0
        with db.engine.connect() as conn:
            assert conn.execute(db.text('SELECT COUNT(*) FROM tenant_memberships')).scalar() == 1

    def test_does_nothing_without_the_tables(self):
        from unittest.mock import MagicMock
        with patch('migrations.table_exists', return_value=False):
            assert migrate_2_14_0(MagicMock()) == 0


# ==================== Each admitting path adds one membership ====================

def own_memberships(email):
    user = User.query.filter_by(email=email).one()
    tenant = Tenant.query.filter_by(domain=user.sso_domain).one()
    return TenantMembership.query.filter_by(user_id=user.id, tenant_id=tenant.id).all()


NEW_ACCOUNT_PATHS = [TenantSso(), AutomaticAdmission(), AdminApproval(), VerifiedSignUp(), VerifiedSignUpByLink()]


@pytest.mark.parametrize('path', NEW_ACCOUNT_PATHS, ids=lambda path: path.name)
def test_a_new_account_is_an_ordinary_member(real_app, monkeypatch, path):
    make_tenant_with(1)
    path.prepare(real_app, monkeypatch, DOMAIN)

    path.admitted(path.attempt(real_app, NEWCOMER))

    rows = own_memberships(NEWCOMER)
    assert [row.global_role for row in rows] == [GlobalRole.USER]
    assert User.query.filter_by(email=NEWCOMER).one().is_admin is False


def test_automatic_admission_withdrawn_when_the_email_fails_leaves_no_membership(real_app, monkeypatch):
    make_tenant_with(1)
    path = AutomaticAdmission()
    path.prepare(real_app, monkeypatch, DOMAIN)
    _, test_app = real_app

    with patch('notifications.send_account_setup_email', return_value=False):
        response = test_app.test_client().post('/api/auth/access-request', json={
            'email': NEWCOMER, 'first_name': 'New', 'last_name': 'Comer',
            'domain': DOMAIN, 'reason': 'I work here'})

    assert response.status_code == 200, response.get_json()
    assert User.query.filter_by(email=NEWCOMER).first() is None
    assert TenantMembership.query.count() == 1  # the owner's


def test_a_second_sso_sign_in_adds_no_second_membership(real_app, monkeypatch):
    make_tenant_with(1)
    path = TenantSso()
    path.prepare(real_app, monkeypatch, DOMAIN)
    path.admitted(path.attempt(real_app, NEWCOMER))
    path.admitted(path.attempt(real_app, NEWCOMER))

    assert len(own_memberships(NEWCOMER)) == 1


def test_sso_sign_in_adds_the_membership_an_older_account_lacks(real_app, monkeypatch):
    make_tenant_with(1)
    make_member(NEWCOMER, membership=False)
    path = TenantSso()
    path.prepare(real_app, monkeypatch, DOMAIN)

    path.admitted(path.attempt(real_app, NEWCOMER))
    path.admitted(path.attempt(real_app, NEWCOMER))

    assert [row.global_role for row in own_memberships(NEWCOMER)] == [GlobalRole.USER]


def test_first_sso_account_of_a_domain_is_an_administrator_by_the_flag(real_app, monkeypatch):
    """get_or_create_user makes the first account of a domain an administrator by
    the legacy flag. Its membership is ordinary, and it is still shown and
    treated as an administrator, as before."""
    _, test_app = real_app
    db.session.add(Tenant(domain=DOMAIN, name=DOMAIN, status='active', maturity_state=MaturityState.BOOTSTRAP))
    db.session.commit()
    path = TenantSso()
    path.prepare(real_app, monkeypatch, DOMAIN)

    client = test_app.test_client()
    path.oidc_client.get.return_value.json.return_value = {
        'email': NEWCOMER, 'name': 'New Comer', 'sub': 'idp-subject-1'}
    with client.session_transaction() as sess:
        sess['sso_config_id'] = path.config_id
        sess['oauth_state'] = 'state'
    path.admitted(client.get('/auth/callback?code=abc&state=state'))

    assert [row.global_role for row in own_memberships(NEWCOMER)] == [GlobalRole.USER]
    me = client.get('/api/user/me').get_json()
    assert me['is_admin'] is True
    assert me['global_role'] == 'user'


def test_approval_for_an_existing_account_adds_its_membership_once(real_app):
    _, test_app = real_app
    make_tenant_with(1)
    make_member(NEWCOMER, membership=False)
    client = admin_client(test_app)

    for _ in range(2):
        access_request = AccessRequest(email=NEWCOMER, name='New Comer', domain=DOMAIN, reason='x')
        db.session.add(access_request)
        db.session.commit()
        response = client.post(f'/api/admin/access-requests/{access_request.id}/approve')
        assert response.status_code == 200, response.get_json()
        assert response.get_json()['message'] == 'User already exists, request marked as approved'

    assert [row.global_role for row in own_memberships(NEWCOMER)] == [GlobalRole.USER]


def test_approval_again_for_an_admitted_account_adds_no_second_membership(real_app):
    _, test_app = real_app
    make_tenant_with(1)
    client = admin_client(test_app)
    for _ in range(2):
        access_request = AccessRequest(email=NEWCOMER, name='New Comer', domain=DOMAIN, reason='x')
        db.session.add(access_request)
        db.session.commit()
        assert client.post(f'/api/admin/access-requests/{access_request.id}/approve').status_code == 200

    assert len(own_memberships(NEWCOMER)) == 1


def test_approval_does_not_add_an_account_of_another_domain_to_any_organisation(real_app):
    _, test_app = real_app
    make_tenant_with(1)
    make_tenant_with(1, domain=OTHER)
    outsider = make_member(f'pat@{OTHER}', membership=False)
    access_request = AccessRequest(email=outsider.email, name='Pat', domain=DOMAIN, reason='x')
    db.session.add(access_request)
    db.session.commit()

    response = admin_client(test_app).post(f'/api/admin/access-requests/{access_request.id}/approve')

    assert response.status_code == 200
    assert TenantMembership.query.filter_by(user_id=outsider.id).count() == 0


@pytest.mark.parametrize('method', ['post', 'get'])
def test_email_sign_up_for_an_existing_account_adds_its_membership_once(real_app, method):
    _, test_app = real_app
    make_tenant_with(1)
    make_member(NEWCOMER, membership=False)

    for attempt in range(2):
        token = f'token-{method}-{attempt}'
        db.session.add(EmailVerification(
            email=NEWCOMER, name='New Comer', token=token, purpose='signup', domain=DOMAIN,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=2)))
        db.session.commit()
        response = getattr(test_app.test_client(), method)(f'/api/auth/verify-email/{token}')
        assert response.status_code in (200, 302), response.get_data(as_text=True)

    assert [row.global_role for row in own_memberships(NEWCOMER)] == [GlobalRole.USER]


def test_a_legacy_administrator_sees_the_admin_pages_after_the_migration(real_app):
    """/api/user/me and the onboarding dialog honour the legacy flag when the
    membership is ordinary, as admin_required (auth.is_tenant_admin) does."""
    _, test_app = real_app
    make_tenant_with(1)
    legacy = make_member(f'legacy@{DOMAIN}', membership=False)
    legacy.is_admin = True
    db.session.commit()
    migrate_2_14_0(db)

    client = test_app.test_client()
    response = client.post('/api/auth/login', json={'email': legacy.email, 'password': PASSWORD})
    assert response.status_code == 200, response.get_json()
    client.environ_base['HTTP_X_CSRF_TOKEN'] = response.headers['X-CSRF-Token']

    me = client.get('/api/user/me').get_json()
    assert (me['is_admin'], me['global_role']) == (True, 'user')
    assert client.post('/api/user/dismiss-admin-onboarding').status_code == 200
    # An ordinary member without the flag is not shown as an administrator
    plain = make_member(f'plain@{DOMAIN}')
    other = test_app.test_client()
    response = other.post('/api/auth/login', json={'email': plain.email, 'password': PASSWORD})
    assert other.get('/api/user/me').get_json()['is_admin'] is False


# ==================== Decision emails reach an admitted person ====================

def test_a_person_admitted_through_an_access_request_receives_decision_emails(real_app):
    _, test_app = real_app
    make_tenant_with(1)
    tenant = Tenant.query.filter_by(domain=DOMAIN).one()
    db.session.add(Space(tenant_id=tenant.id, name='General', is_default=True))
    db.session.add(EmailConfig(domain='system', smtp_server='smtp.example.test', smtp_port=587,
                               smtp_username='mailer', smtp_password='secret',
                               from_email='noreply@example.test', enabled=True))
    db.session.commit()
    access_request = AccessRequest(email=NEWCOMER, name='New Comer', domain=DOMAIN, reason='x')
    db.session.add(access_request)
    db.session.commit()
    with patch('notifications.send_account_setup_email', return_value=True):
        response = admin_client(test_app).post(f'/api/admin/access-requests/{access_request.id}/approve')
    assert response.status_code == 200

    owner = User.query.filter_by(email=f'owner@{DOMAIN}').one()
    decision = decision_lifecycle.create_decision(
        domain=DOMAIN, tenant_id=tenant.id, title='Move invoices to the new ledger', context='c',
        decision='d', consequences='x', actor=owner, channel='web').decision
    db.session.commit()

    calls = []
    with capture_emails(lambda config, to, subject, html, text=None: calls.append(to) or True):
        notifications.notify_subscribers_new_decision(
            db, decision, EmailConfig.query.filter_by(domain='system').one())

    assert NEWCOMER in calls


# ==================== The user limit is unchanged ====================

def test_the_user_limit_counts_the_same_accounts_before_and_after(real_app):
    app_module, _ = real_app
    make_tenant_with(2)
    make_member(f'approved1@{DOMAIN}', membership=False)
    make_member(f'approved2@{DOMAIN}', membership=False)
    before = app_module.get_tenant_user_count(DOMAIN)

    assert migrate_2_14_0(db) == 2

    assert app_module.get_tenant_user_count(DOMAIN) == before == 4


# ==================== The Teams bot (Enterprise Edition) ====================

try:
    from ee.backend.teams.teams_service import TeamsService
    TEAMS_AVAILABLE = os.environ.get('DECISION_RECORDS_EDITION', 'community') == 'enterprise'
except ImportError:
    TeamsService = None
    TEAMS_AVAILABLE = False


@pytest.mark.skipif(not TEAMS_AVAILABLE, reason='Enterprise Edition modules not available')
class TestTeamsBotKnownPerson:

    def _known(self, membership):
        from models import TeamsWorkspace, TeamsUserMapping
        make_tenant_with(1)
        tenant = Tenant.query.filter_by(domain=DOMAIN).one()
        user = make_member(f'known@{DOMAIN}', membership=membership)
        workspace = TeamsWorkspace(ms_tenant_id='11111111-1111-1111-1111-111111111111',
                                   is_active=True, tenant_id=tenant.id)
        db.session.add(workspace)
        db.session.flush()
        db.session.add(TeamsUserMapping(teams_workspace_id=workspace.id,
                                        aad_object_id='aaaaaaaa-0000-0000-0000-000000000001',
                                        user_id=user.id))
        db.session.commit()
        return TeamsService(workspace), user

    def test_an_older_mapping_gets_the_membership_once(self, real_app):
        service, user = self._known(membership=False)

        for _ in range(2):
            _, found, needs_linking = service.get_or_provision_user(
                'aaaaaaaa-0000-0000-0000-000000000001', user.email, 'Known Person')
            assert found is not None and found.id == user.id and needs_linking is False

        assert [row.global_role for row in own_memberships(user.email)] == [GlobalRole.USER]
        assert db.session.get(User, user.id).is_admin is False

    def test_a_mapped_member_keeps_their_role(self, real_app):
        service, user = self._known(membership=True)
        membership = own_memberships(user.email)[0]
        membership.global_role = GlobalRole.STEWARD
        db.session.commit()

        service.get_or_provision_user('aaaaaaaa-0000-0000-0000-000000000001', user.email, 'Known Person')

        assert [row.global_role for row in own_memberships(user.email)] == [GlobalRole.STEWARD]
