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
import governance
from models import (
    db, User, Tenant, TenantMembership, GlobalRole, MaturityState, AccessRequest,
    EmailConfig, EmailVerification, Space, UserConsent, AIApiKey, PLACEHOLDER_EMAIL_SUFFIX,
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


def switch_ai_off(user):
    db.session.add(UserConsent(user_id=user.id, consent_type=UserConsent.CONSENT_AI_PROCESSING,
                               granted=False, withdrawn_at=datetime.now(timezone.utc)))
    db.session.commit()


def switch_ai_on(user):
    db.session.add(UserConsent(user_id=user.id, consent_type=UserConsent.CONSENT_AI_PROCESSING,
                               granted=True, granted_at=datetime.now(timezone.utc)))
    db.session.commit()


_key_number = [0]


def api_key(user, tenant, **fields):
    _key_number[0] += 1
    key = AIApiKey(user_id=user.id, tenant_id=tenant.id, key_hash=f'{_key_number[0]:064d}',
                   key_prefix='dr_test', name='Key', **fields)
    db.session.add(key)
    db.session.commit()
    return key.id


def revoked(key_id):
    return db.session.get(AIApiKey, key_id).revoked_at is not None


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

    def test_keeps_an_ai_processing_off_choice(self, app):
        """F1: "AI Processing" switched off without a membership is a stored
        withdrawn consent; the new membership carries it."""
        organisation(DOMAIN)
        off, on, never = account(f'off@{DOMAIN}'), account(f'on@{DOMAIN}'), account(f'never@{DOMAIN}')
        switch_ai_off(off)
        switch_ai_on(on)

        assert migrate_2_14_0(db) == 3
        db.session.expire_all()

        assert [row.ai_opt_out for row in memberships_of(off)] == [True]
        assert [row.ai_opt_out for row in memberships_of(on)] == [False]
        assert [row.ai_opt_out for row in memberships_of(never)] == [False]

    def test_revokes_the_keys_that_were_refused(self, app):
        """F2: keys of a backfilled account for that organisation never worked
        and must not come to life; others are untouched."""
        acme = organisation(DOMAIN)
        globex = organisation(OTHER)
        newcomer = account(f'newcomer@{DOMAIN}')
        member = account(f'member@{DOMAIN}')
        db.session.add(TenantMembership(user_id=member.id, tenant_id=acme.id, global_role=GlobalRole.USER))
        db.session.add(TenantMembership(user_id=newcomer.id, tenant_id=globex.id, global_role=GlobalRole.USER))
        db.session.commit()
        past = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)
        earlier = datetime(2025, 1, 1)
        refused = api_key(newcomer, acme)
        refused_with_expiry = api_key(newcomer, acme, expires_at=datetime(2999, 1, 1))
        expired = api_key(newcomer, acme, expires_at=past)
        already_revoked = api_key(newcomer, acme, revoked_at=earlier)
        elsewhere = api_key(newcomer, globex)
        members_key = api_key(member, acme)

        assert migrate_2_14_0(db) == 1
        db.session.expire_all()

        assert revoked(refused) and revoked(refused_with_expiry)
        assert not revoked(expired)
        assert db.session.get(AIApiKey, already_revoked).revoked_at == earlier
        assert not revoked(elsewhere) and not revoked(members_key)

    def test_works_without_the_api_key_table(self, app):
        """A database without ai_api_keys (Community, early schemas): the
        backfill runs and no key statement is sent. The missing table is
        simulated by the existence check (dropping it is refused on
        PostgreSQL, where other tables refer to it); a key left in the real
        table proves that nothing touched it."""
        import migrations
        acme = organisation(DOMAIN)
        one = account(f'one@{DOMAIN}')
        key = api_key(one, acme)
        real_table_exists = migrations.table_exists

        def without_keys(db_, name):
            return name != 'ai_api_keys' and real_table_exists(db_, name)

        with patch('migrations.table_exists', side_effect=without_keys):
            assert migrations.can_revoke_api_keys(db) is False
            assert migrate_2_14_0(db) == 1
        db.session.expire_all()
        assert not revoked(key)
        assert len(memberships_of(one)) == 1

    def test_logs_counts_per_organisation(self, app, caplog):
        """F4: the total and the count per organisation id, nothing else."""
        acme = organisation(DOMAIN)
        globex = organisation(OTHER)
        account(f'a@{DOMAIN}')
        account(f'b@{DOMAIN}')
        account(f'c@{OTHER}')
        key_owner = account(f'd@{OTHER}')
        api_key(key_owner, globex)

        with caplog.at_level('INFO', logger='migrations'):
            assert migrate_2_14_0(db) == 4

        text = caplog.text
        assert f'Added 4 ordinary membership(s) for accounts without one (tenant {acme.id}: 2, tenant {globex.id}: 2)' in text
        assert 'Revoked 1 API key(s)' in text
        assert DOMAIN not in text and OTHER not in text and '@' not in text

    def test_matches_domains_in_any_case_and_with_spaces(self, app):
        """F5: compared trimmed and in lower case on both sides."""
        acme = organisation(' Acme.TEST ')
        mixed = account('mixed@acme.test', sso_domain='ACME.test  ')

        assert migrate_2_14_0(db) == 1

        assert [row.tenant_id for row in memberships_of(mixed)] == [acme.id]

    def test_skips_an_account_whose_domain_matches_two_organisations(self, app, caplog):
        """F5: two organisations differing only by case: no safe choice."""
        organisation('acme.test')
        organisation('ACME.test')
        torn = account('torn@acme.test', sso_domain='Acme.Test')

        with caplog.at_level('INFO', logger='migrations'):
            assert migrate_2_14_0(db) == 0

        assert memberships_of(torn) == []
        assert 'Skipped 1 account(s) whose domain matches more than one organisation' in caplog.text

    def test_a_member_of_one_of_two_matching_organisations_is_left_alone(self, app, caplog):
        first = organisation('acme.test')
        organisation('ACME.test')
        settled = account('settled@acme.test')
        db.session.add(TenantMembership(user_id=settled.id, tenant_id=first.id, global_role=GlobalRole.USER))
        db.session.commit()

        with caplog.at_level('INFO', logger='migrations'):
            assert migrate_2_14_0(db) == 0

        assert len(memberships_of(settled)) == 1
        assert 'Skipped' not in caplog.text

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


# ==================== The shared helper ====================

class TestHelper:

    def test_keeps_an_ai_processing_off_choice(self, app):
        """F1, at run time: the helper's new membership carries the withdrawn consent."""
        organisation(DOMAIN)
        off = account(f'off@{DOMAIN}')
        switch_ai_off(off)
        on = account(f'on@{DOMAIN}')

        assert governance.ensure_own_organisation_membership(off).ai_opt_out is True
        assert governance.ensure_own_organisation_membership(on).ai_opt_out is False

    def test_an_existing_membership_keeps_its_ai_choice(self, app):
        acme = organisation(DOMAIN)
        person = account(f'person@{DOMAIN}')
        db.session.add(TenantMembership(user_id=person.id, tenant_id=acme.id,
                                        global_role=GlobalRole.USER, ai_opt_out=False))
        db.session.commit()
        switch_ai_off(person)

        assert governance.ensure_own_organisation_membership(person).ai_opt_out is False

    def test_revokes_refused_keys_when_it_adds_a_membership(self, app):
        acme = organisation(DOMAIN)
        person = account(f'person@{DOMAIN}')
        key = api_key(person, acme)

        governance.ensure_own_organisation_membership(person)
        db.session.commit()
        assert revoked(key)

        # with the membership in place, a new key is not touched
        fresh = api_key(person, acme)
        governance.ensure_own_organisation_membership(person)
        db.session.commit()
        assert not revoked(fresh)

    @pytest.mark.parametrize('erased', [{'is_anonymized': True}, {'deleted_at': datetime(2026, 1, 1)}],
                             ids=['anonymised', 'deleted'])
    def test_leaves_an_erased_account_alone(self, app, erased):
        """F7a: an erased account never becomes a member."""
        organisation(DOMAIN)
        gone = account(f'gone@{DOMAIN}', **erased)

        assert governance.ensure_own_organisation_membership(gone) is None
        db.session.commit()
        assert memberships_of(gone) == []

    def test_matches_domains_in_any_case_and_with_spaces(self, app):
        acme = organisation('acme.test')
        mixed = account('mixed@acme.test', sso_domain='  ACME.Test')

        assert governance.ensure_own_organisation_membership(mixed).tenant_id == acme.id

    def test_two_matching_organisations_mean_no_membership(self, app):
        organisation('acme.test')
        organisation('ACME.TEST')
        torn = account('torn@acme.test', sso_domain='Acme.test')

        assert governance.ensure_own_organisation_membership(torn) is None

    def test_a_deleted_organisation_does_not_count(self, app):
        organisation('acme.test', deleted=True)
        live = organisation('ACME.test')
        person = account('person@acme.test')

        assert governance.ensure_own_organisation_membership(person).tenant_id == live.id

    def test_microsoft_sign_in_path_keeps_the_ai_choice(self, app):
        """microsoft_identity.ensure_membership goes through the same helper."""
        import microsoft_identity
        acme = organisation(DOMAIN)
        account(f'owner@{DOMAIN}')
        person = account(f'person@{DOMAIN}')
        switch_ai_off(person)

        assert microsoft_identity.ensure_membership(person, acme).ai_opt_out is True


# ==================== Password and passkey sign-in repair a missing membership ====================

def password_sign_in(test_app, email):
    response = test_app.test_client().post('/api/auth/login', json={'email': email, 'password': PASSWORD})
    assert response.status_code == 200, response.get_json()
    return response


def test_password_sign_in_adds_a_missing_membership_once(real_app):
    _, test_app = real_app
    make_tenant_with(1)
    make_member(NEWCOMER, membership=False)

    password_sign_in(test_app, NEWCOMER)
    password_sign_in(test_app, NEWCOMER)

    assert [row.global_role for row in own_memberships(NEWCOMER)] == [GlobalRole.USER]


def test_password_sign_in_keeps_an_ai_processing_off_choice(real_app):
    _, test_app = real_app
    make_tenant_with(1)
    person = make_member(NEWCOMER, membership=False)
    switch_ai_off(person)

    password_sign_in(test_app, NEWCOMER)

    assert [row.ai_opt_out for row in own_memberships(NEWCOMER)] == [True]


def test_a_failing_repair_never_fails_the_sign_in(real_app, caplog):
    _, test_app = real_app
    make_tenant_with(1)
    make_member(NEWCOMER, membership=False)

    with patch('governance.ensure_own_organisation_membership', side_effect=RuntimeError('boom')):
        response = password_sign_in(test_app, NEWCOMER)

    assert response.get_json()['message'] == 'Login successful'
    assert own_memberships(NEWCOMER) == []
    assert User.query.filter_by(email=NEWCOMER).one().last_login is not None
    assert 'Membership repair at sign-in failed: RuntimeError' in caplog.text
    assert NEWCOMER not in caplog.text.split('Membership repair')[1]


def test_passkey_sign_in_adds_a_missing_membership(real_app):
    app_module, test_app = real_app
    make_tenant_with(1)
    person = make_member(NEWCOMER, membership=False)

    with patch.object(app_module, 'verify_authentication', return_value=(person, None)):
        response = test_app.test_client().post('/api/webauthn/authenticate/verify',
                                               json={'credential': {'id': 'x'}})

    assert response.status_code == 200, response.get_json()
    assert [row.global_role for row in own_memberships(NEWCOMER)] == [GlobalRole.USER]


def test_passkey_sign_in_survives_a_failing_repair(real_app):
    app_module, test_app = real_app
    make_tenant_with(1)
    person = make_member(NEWCOMER, membership=False)

    with patch.object(app_module, 'verify_authentication', return_value=(person, None)), \
            patch('governance.ensure_own_organisation_membership', side_effect=RuntimeError('boom')):
        response = test_app.test_client().post('/api/webauthn/authenticate/verify',
                                               json={'credential': {'id': 'x'}})

    assert response.status_code == 200, response.get_json()
    assert own_memberships(NEWCOMER) == []


# ==================== Organisation export (F7b) ====================

def test_the_export_lists_a_legacy_administrator_as_admin(real_app):
    """A legacy administrator with an ordinary membership (after 2.14.0) is
    exported with the role they effectively have."""
    import organisation_export
    make_tenant_with(1)
    legacy = make_member(f'legacy@{DOMAIN}')
    legacy.is_admin = True
    plain = make_member(f'plain@{DOMAIN}')
    db.session.commit()
    tenant = Tenant.query.filter_by(domain=DOMAIN).one()

    roles = {member['email']: member['role'] for member in organisation_export._members(tenant)}

    assert roles[legacy.email] == 'admin'
    assert roles[plain.email] == 'user'


# ==================== Second review: keys, exclusions, normalisation ====================

class TestHelperSecondReview:

    def test_gaining_a_membership_in_b_keeps_the_keys_for_a(self, app):
        """L1: only the keys for the organisation joined are revoked."""
        acme = organisation(DOMAIN)
        globex = organisation(OTHER)
        person = account(f'person@{OTHER}')
        db.session.add(TenantMembership(user_id=person.id, tenant_id=acme.id, global_role=GlobalRole.USER))
        db.session.commit()
        key_in_a = api_key(person, acme)
        key_in_b = api_key(person, globex)

        membership = governance.ensure_own_organisation_membership(person)
        db.session.commit()

        assert membership.tenant_id == globex.id
        assert revoked(key_in_b)
        assert not revoked(key_in_a)

    @pytest.mark.parametrize('kind', ['deletion_requested', 'placeholder'])
    def test_leaves_out_the_accounts_the_migration_leaves_out(self, app, kind):
        """L3: the helper and the migration exclude the same accounts."""
        organisation(DOMAIN)
        if kind == 'deletion_requested':
            person = account(f'leaving@{DOMAIN}', deletion_requested_at=datetime.now(timezone.utc))
        else:
            person = account(f'teams-7{PLACEHOLDER_EMAIL_SUFFIX.upper()}', sso_domain=DOMAIN)

        assert governance.ensure_own_organisation_membership(person) is None
        assert migrate_2_14_0(db) == 0
        assert memberships_of(person) == []

    def test_an_exact_domain_wins_over_a_case_variant(self, app):
        exact = organisation('Acme.test')
        organisation('acme.test')
        person = account('person@acme.test', sso_domain='Acme.test')

        assert governance.own_organisation(person).id == exact.id
        assert migrate_2_14_0(db) == 1
        assert [row.tenant_id for row in memberships_of(person)] == [exact.id]

    @pytest.mark.parametrize('stored', [' acme.test', 'acme.test  ', ' ACME.Test ', '\tacme.test', 'acme.test\n'])
    def test_python_and_sql_normalise_alike(self, app, stored):
        """L3: normalised_domain and the SQL key agree, also on tabs and
        newlines (which neither trims)."""
        organisation(DOMAIN)
        in_sql = db.session.query(governance.domain_match_key(sa_literal(stored))).scalar()
        assert in_sql == governance.normalised_domain(stored)

    def test_the_profile_switch_reaches_a_membership_found_without_case(self, real_app):
        """L2: an account whose domain matches its organisation only without
        case sees and sets the AI Processing switch of that membership."""
        _, test_app = real_app
        db.session.add(Tenant(domain=DOMAIN, name=DOMAIN, status='active', maturity_state=MaturityState.BOOTSTRAP))
        db.session.commit()
        person = User(email=f'person@{DOMAIN}', sso_domain=DOMAIN.upper(), auth_type='local', email_verified=True)
        person.set_password(PASSWORD)
        db.session.add(person)
        db.session.commit()
        client = test_app.test_client()
        response = client.post('/api/auth/login', json={'email': person.email, 'password': PASSWORD})
        assert response.status_code == 200, response.get_json()
        client.environ_base['HTTP_X_CSRF_TOKEN'] = response.headers['X-CSRF-Token']
        assert len(memberships_of(person)) == 1  # repaired at sign-in

        assert client.post('/api/user/consents', json={
            'consent_type': UserConsent.CONSENT_AI_PROCESSING, 'granted': False}).status_code == 200
        db.session.expire_all()
        assert [row.ai_opt_out for row in memberships_of(person)] == [True]
        consents = client.get('/api/user/consents').get_json()
        assert consents[UserConsent.CONSENT_AI_PROCESSING]['granted'] is False

    def test_the_migration_counts_accounts_matched_only_without_case(self, app, caplog):
        organisation(DOMAIN)
        account(f'upper@{DOMAIN}', sso_domain=DOMAIN.upper())
        account(f'exact@{DOMAIN}')

        with caplog.at_level('INFO', logger='migrations'):
            assert migrate_2_14_0(db) == 2

        assert '1 of them match their organisation only when the domain is compared without case' in caplog.text


def sa_literal(value):
    import sqlalchemy as sa
    return sa.literal(value)


# ==================== The membership is committed (a fresh session reads it) ====================
#
# real_app keeps one app context and session across requests, so a row left
# uncommitted at the end of a request is still visible to it. These tests use
# a SQLite file, make every request outside any app context (as in
# production, where the session is removed after each request), and read the
# result in a new app context.

@pytest.fixture
def file_app(tmp_path, monkeypatch):
    monkeypatch.setenv('APP_BASE_URL', 'https://app.example.test')
    monkeypatch.delenv('OAUTH_BASE_URL', raising=False)
    import tests.test_user_limit as user_limit
    app_module, test_app = load_test_app(secret_key='test-secret-key-file-memberships',
                                         database_url=f"sqlite:///{tmp_path / 'memberships.db'}")
    with test_app.app_context():
        db.create_all()
        app_module.init_database()
        make_tenant_with(1)
        make_member(NEWCOMER, membership=False)
        db.session.remove()
    yield app_module, test_app
    with test_app.app_context():
        db.session.remove()
        db.drop_all()
    app_module._db_initialized = False


def committed_memberships(test_app, email=NEWCOMER):
    with test_app.app_context():
        db.session.remove()
        user = User.query.filter_by(email=email).one()
        count = TenantMembership.query.filter_by(user_id=user.id).count()
        db.session.remove()
        return count


def load_test_app(**kwargs):
    from tests.app_test_utils import load_test_app as load
    return load(**kwargs)


class TestCommitted:

    def test_password_sign_in(self, file_app):
        _, test_app = file_app
        response = test_app.test_client().post('/api/auth/login', json={'email': NEWCOMER, 'password': PASSWORD})
        assert response.status_code == 200, response.get_json()
        assert committed_memberships(test_app) == 1

    def test_passkey_sign_in(self, file_app):
        app_module, test_app = file_app

        def verified(credential):
            return User.query.filter_by(email=NEWCOMER).one(), None

        with patch.object(app_module, 'verify_authentication', side_effect=verified):
            response = test_app.test_client().post('/api/webauthn/authenticate/verify',
                                                   json={'credential': {'id': 'x'}})
        assert response.status_code == 200, response.get_json()
        assert committed_memberships(test_app) == 1

    def test_passkey_registration(self, file_app):
        app_module, test_app = file_app

        def registered(credential, device_name, proven_user_ids=None):
            return User.query.filter_by(email=NEWCOMER).one(), None

        with patch.object(app_module, 'verify_registration', side_effect=registered):
            response = test_app.test_client().post('/api/webauthn/register/verify',
                                                   json={'credential': {'id': 'x'}})
        assert response.status_code == 200, response.get_json()
        assert committed_memberships(test_app) == 1

    def test_setup_password(self, file_app):
        from models import SetupToken
        _, test_app = file_app
        with test_app.app_context():
            token = SetupToken.create_for_user(User.query.filter_by(email=NEWCOMER).one())._token_string
            db.session.commit()
            db.session.remove()

        response = test_app.test_client().post('/api/auth/setup-password',
                                               json={'token': token, 'password': 'An0ther-Password'})
        assert response.status_code == 200, response.get_json()
        assert committed_memberships(test_app) == 1

    def test_access_request_approval_of_an_existing_account(self, file_app):
        _, test_app = file_app
        with test_app.app_context():
            access_request = AccessRequest(email=NEWCOMER, name='New Comer', domain=DOMAIN, reason='x')
            db.session.add(access_request)
            db.session.commit()
            request_id = access_request.id
            db.session.remove()

        response = admin_client(test_app).post(f'/api/admin/access-requests/{request_id}/approve')
        assert response.status_code == 200, response.get_json()
        assert committed_memberships(test_app) == 1

    def test_access_request_approval_of_a_new_account(self, file_app):
        _, test_app = file_app
        email = f'brand.new@{DOMAIN}'
        with test_app.app_context():
            access_request = AccessRequest(email=email, name='Brand New', domain=DOMAIN, reason='x')
            db.session.add(access_request)
            db.session.commit()
            request_id = access_request.id
            db.session.remove()

        with patch('notifications.send_account_setup_email', return_value=True):
            response = admin_client(test_app).post(f'/api/admin/access-requests/{request_id}/approve')
        assert response.status_code == 200, response.get_json()
        assert committed_memberships(test_app, email) == 1

    def test_automatic_admission(self, file_app, monkeypatch):
        _, test_app = file_app
        email = f'auto@{DOMAIN}'
        with test_app.app_context():
            AutomaticAdmission().prepare(file_app, monkeypatch, DOMAIN)
            db.session.remove()
        with patch('notifications.send_account_setup_email', return_value=True):
            response = test_app.test_client().post('/api/auth/access-request', json={
                'email': email, 'first_name': 'Auto', 'last_name': 'Matic',
                'domain': DOMAIN, 'reason': 'I work here'})
        assert response.status_code == 200, response.get_json()
        assert response.get_json()['auto_approved'] is True
        assert committed_memberships(test_app, email) == 1

    def test_tenant_sso_sign_in(self, file_app, monkeypatch):
        _, test_app = file_app
        path = TenantSso()
        with test_app.app_context():
            path.prepare(file_app, monkeypatch, DOMAIN)
            db.session.remove()
        path.admitted(path.attempt(file_app, NEWCOMER))
        assert committed_memberships(test_app) == 1

    def test_email_sign_up_for_an_existing_account(self, file_app):
        _, test_app = file_app
        with test_app.app_context():
            db.session.add(EmailVerification(
                email=NEWCOMER, name='New Comer', token='committed-token', purpose='signup', domain=DOMAIN,
                expires_at=datetime.now(timezone.utc) + timedelta(hours=2)))
            db.session.commit()
            db.session.remove()
        response = test_app.test_client().post('/api/auth/verify-email/committed-token')
        assert response.status_code == 200, response.get_json()
        assert committed_memberships(test_app) == 1

    @pytest.mark.skipif(not TEAMS_AVAILABLE, reason='Enterprise Edition modules not available')
    def test_teams_bot_known_person(self, file_app):
        from models import TeamsWorkspace, TeamsUserMapping
        _, test_app = file_app
        with test_app.app_context():
            tenant = Tenant.query.filter_by(domain=DOMAIN).one()
            user = User.query.filter_by(email=NEWCOMER).one()
            workspace = TeamsWorkspace(ms_tenant_id='11111111-1111-1111-1111-111111111111',
                                       is_active=True, tenant_id=tenant.id)
            db.session.add(workspace)
            db.session.flush()
            db.session.add(TeamsUserMapping(teams_workspace_id=workspace.id,
                                            aad_object_id='aaaaaaaa-0000-0000-0000-000000000009',
                                            user_id=user.id))
            db.session.commit()
            TeamsService(workspace).get_or_provision_user(
                'aaaaaaaa-0000-0000-0000-000000000009', NEWCOMER, 'New Comer')
            db.session.remove()
        assert committed_memberships(test_app) == 1


@pytest.mark.skipif(not TEAMS_AVAILABLE, reason='Enterprise Edition modules not available')
def test_teams_bot_does_not_join_a_deleted_organisation(real_app):
    """L3: the known-person path never adds a membership to a deleted organisation."""
    from models import TeamsWorkspace, TeamsUserMapping
    make_tenant_with(1)
    tenant = Tenant.query.filter_by(domain=DOMAIN).one()
    user = make_member(f'known@{DOMAIN}', membership=False)
    workspace = TeamsWorkspace(ms_tenant_id='11111111-1111-1111-1111-111111111111',
                               is_active=True, tenant_id=tenant.id)
    db.session.add(workspace)
    db.session.flush()
    db.session.add(TeamsUserMapping(teams_workspace_id=workspace.id,
                                    aad_object_id='aaaaaaaa-0000-0000-0000-000000000003', user_id=user.id))
    tenant.deleted_at = datetime.now(timezone.utc)
    db.session.commit()

    TeamsService(workspace).get_or_provision_user('aaaaaaaa-0000-0000-0000-000000000003', user.email, 'Known')

    assert TenantMembership.query.filter_by(user_id=user.id).count() == 0
