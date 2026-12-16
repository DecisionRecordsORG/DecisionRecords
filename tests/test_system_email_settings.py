"""
System mail goes out with the system email settings only (notifications.system_email_config).

System mail is every email that is not about a decision: verification, set-up
and recovery links, access-request mail, the welcome and sign-up notices,
contact, feedback and sponsorship messages and the super admin's test email.
An organisation's own email settings belong to that organisation: they never
send another organisation's mail, and with more than one organisation on the
installation they send no system mail at all. On an installation with exactly
one organisation, that organisation's own settings send the system mail when
there are no system settings (a self-hosted single-organisation install).

Each path is driven through the real route or function, with smtplib replaced:
the tests check which server a connection is opened to, and that none is
opened to another organisation's server. Nothing is sent.
"""
import sys
from unittest.mock import MagicMock, patch

import pytest

from models import (
    db, User, Tenant, TenantMembership, GlobalRole, MaturityState, EmailConfig, EmailVerification,
    SystemConfig, DEFAULT_MASTER_PASSWORD, DEFAULT_MASTER_USERNAME,
)
from tests.app_test_utils import load_test_app

import notifications
import signup_emails

PASSWORD = 'a-long-test-password'
ACME = 'acme.test'          # the organisation the email is about
GLOBEX = 'globex.test'      # another organisation, with its own email settings
OPERATOR = 'operator@decisions.example'
BASE = 'https://app.example.test'

SYSTEM_SERVER = 'smtp.system.test'
GLOBEX_SERVER = 'smtp.globex.test'
ACME_SERVER = 'smtp.acme.test'


# ==================== Fixtures and helpers ====================

@pytest.fixture
def real_app():
    app_module, test_app = load_test_app(secret_key='test-secret-key-system-email-12345')
    with test_app.app_context():
        db.create_all()
        app_module.init_database()
        yield app_module, test_app
        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


@pytest.fixture
def test_app(real_app):
    return real_app[1]


@pytest.fixture
def smtp(monkeypatch):
    """smtplib replaced: records every connection and what was sent through it."""
    monkeypatch.setattr('crypto.decrypt_password', lambda value: 'pw')
    connections = []

    def connect(kind):
        def open_connection(host, port, timeout=None):
            server = MagicMock(name=f'{kind}({host})')
            connections.append({'host': host, 'server': server})
            return server
        return open_connection

    monkeypatch.setattr('smtplib.SMTP', connect('SMTP'))
    monkeypatch.setattr('smtplib.SMTP_SSL', connect('SMTP_SSL'))

    class Recorder:
        @property
        def hosts(self):
            return [connection['host'] for connection in connections]

        def recipients(self, host):
            found = []
            for connection in connections:
                if connection['host'] == host:
                    for call in connection['server'].sendmail.call_args_list:
                        found.append(call.args[1])
            return found

    return Recorder()


def make_organisation(domain, *, deleted=False):
    tenant = Tenant(domain=domain, name=domain.split('.')[0].title(), status='active',
                    maturity_state=MaturityState.BOOTSTRAP)
    if deleted:
        from datetime import datetime, timezone
        tenant.deleted_at = datetime.now(timezone.utc)
    db.session.add(tenant)
    db.session.commit()
    return tenant


def make_member(email, role=GlobalRole.USER, *, password=True):
    domain = email.split('@')[1]
    tenant = Tenant.query.filter_by(domain=domain).first()
    user = User(email=email, sso_domain=domain, auth_type='local', email_verified=True)
    user.set_name(first_name='Pat', last_name='Member')
    if password:
        user.set_password(PASSWORD)
    user.is_admin = role != GlobalRole.USER
    db.session.add(user)
    db.session.flush()
    if tenant:
        db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=role))
    db.session.commit()
    return user


def email_settings(domain, server):
    db.session.add(EmailConfig(domain=domain, smtp_server=server, smtp_port=587, smtp_username='mailer',
                               smtp_password='stored-encrypted', from_email=f'noreply@{server}',
                               from_name='Decision Records', use_tls=True, enabled=True))
    db.session.commit()


def csrf(client, response=None):
    token = (response.headers.get('X-CSRF-Token') if response is not None else None) \
        or client.get('/api/auth/csrf-token').get_json()['csrf_token']
    client.environ_base['HTTP_X_CSRF_TOKEN'] = token
    return client


def sign_in(test_app, user):
    client = test_app.test_client()
    response = client.post('/api/auth/login', json={'email': user.email, 'password': PASSWORD})
    assert response.status_code == 200, response.data
    return csrf(client, response)


def master_client(test_app):
    client = test_app.test_client()
    response = client.post('/auth/local', json={
        'username': DEFAULT_MASTER_USERNAME, 'password': DEFAULT_MASTER_PASSWORD})
    assert response.status_code == 200, response.data
    return csrf(client, response)


# ==================== The settings scenarios ====================

def two_organisations():
    """acme.test (the organisation concerned) and globex.test, each with an administrator."""
    make_organisation(ACME)
    make_organisation(GLOBEX)
    make_member(f'owner@{ACME}', GlobalRole.ADMIN)
    make_member(f'owner@{GLOBEX}', GlobalRole.ADMIN)


def only_another_organisation_s_settings():
    two_organisations()
    email_settings(GLOBEX, GLOBEX_SERVER)


def own_settings_with_two_organisations():
    two_organisations()
    email_settings(ACME, ACME_SERVER)
    email_settings(GLOBEX, GLOBEX_SERVER)


def system_settings():
    two_organisations()
    email_settings(GLOBEX, GLOBEX_SERVER)
    email_settings(ACME, ACME_SERVER)
    email_settings('system', SYSTEM_SERVER)


# ==================== The paths ====================
#
# Each path takes the app, acts, and returns (response or result, recipient).

def verification(test_app):
    client = test_app.test_client()
    response = client.post('/api/auth/send-verification', json={
        'email': f'newcomer@{ACME}', 'first_name': 'New', 'last_name': 'Comer'})
    return response, f'newcomer@{ACME}'


def resend_verification(test_app):
    from datetime import datetime, timedelta, timezone
    db.session.add(EmailVerification(
        email=f'newcomer@{ACME}', name='New Comer', token='old-token', purpose='access_request', domain=ACME,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        created_at=datetime.now(timezone.utc) - timedelta(minutes=10)))
    db.session.commit()
    response = test_app.test_client().post('/api/auth/resend-verification', json={'email': f'newcomer@{ACME}'})
    return response, f'newcomer@{ACME}'


def requested_setup_link(test_app):
    make_member(f'waiting@{ACME}', password=False)
    response = test_app.test_client().post('/api/auth/request-setup-link', json={'email': f'waiting@{ACME}'})
    return response, f'waiting@{ACME}'


def recovery(test_app):
    make_member(f'locked-out@{ACME}')
    response = test_app.test_client().post('/api/auth/request-recovery', json={'email': f'locked-out@{ACME}'})
    return response, f'locked-out@{ACME}'


def setup_link_sent_by_an_administrator(test_app):
    waiting = make_member(f'waiting@{ACME}', password=False)
    admin = User.query.filter_by(email=f'owner@{ACME}').one()
    response = sign_in(test_app, admin).post(f'/api/admin/users/{waiting.id}/send-setup-email')
    return response, f'waiting@{ACME}'


def contact(test_app):
    SystemConfig.set(SystemConfig.KEY_SUPPORT_EMAIL, 'support@decisions.example')
    response = test_app.test_client().post('/api/contact', json={
        'name': 'Ada Lovelace', 'email': 'ada@example.org', 'message': 'Hello, I would like to know more.'})
    return response, 'support@decisions.example'


def feedback(test_app):
    SystemConfig.set(SystemConfig.KEY_SUPPORT_EMAIL, 'support@decisions.example')
    response = test_app.test_client().post('/api/feedback', json={
        'name': 'Ada Lovelace', 'email': 'ada@example.org', 'feedback': 'The decision list is easy to read.'})
    return response, 'support@decisions.example'


def sponsorship(test_app):
    SystemConfig.set(SystemConfig.KEY_SUPPORT_EMAIL, 'support@decisions.example')
    response = test_app.test_client().post('/api/sponsorship', json={
        'organisation_name': 'Analytical Engines Ltd', 'contact_email': 'ada@example.org'})
    return response, 'support@decisions.example'


def welcome(test_app):
    user = make_member(f'new-member@{ACME}')
    with patch.object(signup_emails, 'welcome_window_open', return_value=True):
        return signup_emails.send_welcome_if_due(user.id, BASE), f'new-member@{ACME}'


def signup_notice(test_app):
    SystemConfig.set(SystemConfig.KEY_SUPER_ADMIN_EMAIL, OPERATOR)
    user = make_member(f'new-member@{ACME}')
    return signup_emails.send_signup_notification(user.id, 'web', BASE), OPERATOR


def super_admin_test_email(test_app):
    SystemConfig.set(SystemConfig.KEY_SUPER_ADMIN_EMAIL, OPERATOR)
    return master_client(test_app).post('/api/admin/email/system/test'), OPERATOR


PATHS = [verification, resend_verification, requested_setup_link, recovery,
         setup_link_sent_by_an_administrator, contact, feedback, sponsorship,
         welcome, signup_notice, super_admin_test_email]
PATH_IDS = [path.__name__ for path in PATHS]


def outcome_status(result):
    return result.status_code if hasattr(result, 'status_code') else result


class TestEverySystemEmailUsesTheSystemSettings:

    @pytest.mark.parametrize('path', PATHS, ids=PATH_IDS)
    def test_sent_through_the_system_settings(self, test_app, smtp, path):
        system_settings()

        result, recipient = path(test_app)

        assert outcome_status(result) in (200, True), getattr(result, 'data', result)
        assert smtp.hosts == [SYSTEM_SERVER]
        assert smtp.recipients(SYSTEM_SERVER) == [recipient]

    @pytest.mark.parametrize('path', PATHS, ids=PATH_IDS)
    def test_never_through_another_organisation_s_server(self, test_app, smtp, path):
        only_another_organisation_s_settings()

        path(test_app)

        assert smtp.hosts == []

    @pytest.mark.parametrize('path', PATHS, ids=PATH_IDS)
    def test_not_through_the_organisation_s_own_server_when_there_are_two(self, test_app, smtp, path):
        own_settings_with_two_organisations()

        path(test_app)

        assert smtp.hosts == []


class TestWithoutSystemSettings:
    """No email goes out; the request does not fail; the answer is true and,
    where it has to be, the same whether or not the address is registered."""

    @pytest.fixture(autouse=True)
    def no_system_settings(self, test_app, smtp):
        only_another_organisation_s_settings()
        self.smtp = smtp

    def test_verification_says_the_email_could_not_be_sent(self, test_app):
        response, _ = verification(test_app)
        body = response.get_json()
        assert response.status_code == 200
        assert body['message'] == ('Verification created but email could not be sent. '
                                   'Please contact an administrator.')
        assert EmailVerification.query.filter_by(email=f'newcomer@{ACME}').count() == 1

    def test_resend_verification_gives_the_usual_answer(self, test_app):
        response, _ = resend_verification(test_app)
        assert response.status_code == 200
        assert response.get_json()['message'] == (
            'If a pending verification exists for this email, a new link has been sent.')

    def test_requested_setup_link_gives_the_same_answer_as_for_an_unknown_address(self, test_app):
        response, _ = requested_setup_link(test_app)
        unknown = test_app.test_client().post('/api/auth/request-setup-link', json={'email': f'nobody@{ACME}'})
        assert response.status_code == unknown.status_code == 200
        assert response.get_json() == unknown.get_json()

    def test_recovery_gives_the_same_answer_as_for_an_unknown_address(self, test_app):
        response, _ = recovery(test_app)
        unknown = test_app.test_client().post('/api/auth/request-recovery', json={'email': f'nobody@{ACME}'})
        assert response.status_code == unknown.status_code == 200
        assert response.get_json() == unknown.get_json()

    def test_administrator_is_told_to_pass_the_link_on(self, test_app):
        response, _ = setup_link_sent_by_an_administrator(test_app)
        body = response.get_json()
        assert response.status_code == 400
        assert body['code'] == 'system_email_not_configured'
        assert body['error'] == ('Email is not set up for sign-in links on this installation, so no email '
                                 'was sent. Copy the set-up link and give it to the person yourself.')

    @pytest.mark.parametrize('path', [contact, feedback, sponsorship], ids=['contact', 'feedback', 'sponsorship'])
    def test_form_messages_are_stored_and_marked_not_emailed(self, test_app, path):
        from models import Inquiry
        response, _ = path(test_app)
        assert response.status_code == 200
        (inquiry,) = Inquiry.query.all()
        assert inquiry.email_sent is False

    def test_welcome_stays_due(self, test_app):
        sent, recipient = welcome(test_app)
        assert sent is False
        assert User.query.filter_by(email=recipient).one().welcome_email_sent_at is None

    def test_signup_notice_is_not_sent(self, test_app):
        sent, _ = signup_notice(test_app)
        assert sent is False

    def test_super_admin_test_email_says_there_are_no_system_settings(self, test_app):
        response, _ = super_admin_test_email(test_app)
        assert response.status_code == 404
        assert response.get_json()['error'] == 'System email configuration not found'

    def test_the_log_names_the_email_but_no_address(self, test_app, caplog):
        with caplog.at_level('WARNING', logger='notifications'):
            requested_setup_link(test_app)
            recovery(test_app)
        lines = [record.getMessage() for record in caplog.records if record.name == 'notifications']
        assert 'System email is not set up: the set-up link email was not sent' in lines
        assert 'System email is not set up: the account recovery email was not sent' in lines
        assert not any('@' in line for line in lines)


class TestSingleOrganisationInstallation:
    """A self-hosted installation with one organisation and only that
    organisation's settings still sends its system mail through them."""

    @pytest.mark.parametrize('path', [verification, requested_setup_link, recovery,
                                      setup_link_sent_by_an_administrator, contact, signup_notice],
                             ids=['verification', 'requested_setup_link', 'recovery',
                                  'setup_link_sent_by_an_administrator', 'contact', 'signup_notice'])
    def test_the_only_organisation_s_settings_send_system_mail(self, test_app, smtp, path):
        make_organisation(ACME)
        make_member(f'owner@{ACME}', GlobalRole.ADMIN)
        email_settings(ACME, ACME_SERVER)

        result, recipient = path(test_app)

        assert outcome_status(result) in (200, True), getattr(result, 'data', result)
        assert smtp.recipients(ACME_SERVER) == [recipient]

    def test_a_deleted_organisation_does_not_count(self, test_app):
        make_organisation(ACME)
        make_organisation(GLOBEX, deleted=True)
        email_settings(ACME, ACME_SERVER)
        assert notifications.system_email_config().domain == ACME

    def test_system_settings_win_over_the_organisation_s_own(self, test_app):
        make_organisation(ACME)
        email_settings(ACME, ACME_SERVER)
        email_settings('system', SYSTEM_SERVER)
        assert notifications.system_email_config().domain == 'system'

    def test_disabled_settings_are_not_used(self, test_app):
        make_organisation(ACME)
        email_settings(ACME, ACME_SERVER)
        EmailConfig.query.filter_by(domain=ACME).one().enabled = False
        db.session.commit()
        assert notifications.system_email_config() is None

    def test_without_organisations_there_is_nothing_to_fall_back_to(self, test_app):
        email_settings('stale.test', 'smtp.stale.test')
        assert notifications.system_email_config() is None

    def test_a_second_organisation_ends_the_fallback(self, test_app):
        make_organisation(ACME)
        email_settings(ACME, ACME_SERVER)
        assert notifications.system_email_config().domain == ACME
        make_organisation(GLOBEX)
        assert notifications.system_email_config() is None


class TestSystemLoginWithoutTheSecretStore:
    """The Community Edition has no secret store: the system settings' login comes
    from SMTP_USERNAME and SMTP_PASSWORD, as the System Email page checks."""

    def test_login_is_read_from_the_environment(self, test_app, smtp, monkeypatch):
        monkeypatch.setitem(sys.modules, 'ee.backend.azure.keyvault_client', None)  # import fails
        monkeypatch.setenv('SMTP_USERNAME', 'env-user')
        monkeypatch.setenv('SMTP_PASSWORD', 'env-password')
        config = EmailConfig(domain='system', smtp_server=SYSTEM_SERVER, smtp_port=587,
                             smtp_username='from-keyvault', smtp_password='from-keyvault',
                             from_email='noreply@system.test', from_name='Decision Records', use_tls=True,
                             enabled=True)

        assert notifications.send_email(config, 'to@example.test', 'Subject', '<p>x</p>', 'x') is True

        [host] = smtp.hosts
        assert host == SYSTEM_SERVER

    def test_without_a_login_nothing_is_sent(self, test_app, smtp, monkeypatch):
        monkeypatch.setitem(sys.modules, 'ee.backend.azure.keyvault_client', None)
        monkeypatch.delenv('SMTP_USERNAME', raising=False)
        monkeypatch.delenv('SMTP_PASSWORD', raising=False)
        config = EmailConfig(domain='system', smtp_server=SYSTEM_SERVER, smtp_port=587,
                             smtp_username='from-keyvault', smtp_password='from-keyvault',
                             from_email='noreply@system.test', use_tls=True, enabled=True)

        assert notifications.send_email(config, 'to@example.test', 'Subject', '<p>x</p>', 'x') is False
        assert smtp.hosts == []


class TestSuperAdminStatus:
    """GET /api/admin/email/system/status: what the super admin's email page shows."""

    def status(self, test_app):
        response = master_client(test_app).get('/api/admin/email/system/status')
        assert response.status_code == 200, response.data
        return response.get_json()

    def test_two_organisations_without_system_settings(self, test_app):
        only_another_organisation_s_settings()
        assert self.status(test_app) == {'system_mail_sent': False, 'source': None, 'organisation_count': 2}

    def test_with_system_settings(self, test_app):
        system_settings()
        assert self.status(test_app) == {'system_mail_sent': True, 'source': 'system', 'organisation_count': 2}

    def test_single_organisation_with_its_own_settings(self, test_app):
        make_organisation(ACME)
        email_settings(ACME, ACME_SERVER)
        assert self.status(test_app) == {
            'system_mail_sent': True, 'source': 'organisation', 'organisation_count': 1}

    def test_only_the_super_admin_may_read_it(self, test_app):
        two_organisations()
        admin = User.query.filter_by(email=f'owner@{ACME}').one()
        assert sign_in(test_app, admin).get('/api/admin/email/system/status').status_code == 403
        assert test_app.test_client().get('/api/admin/email/system/status').status_code in (401, 403)
