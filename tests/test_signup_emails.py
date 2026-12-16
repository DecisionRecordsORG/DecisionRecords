"""The two emails around sign-up (signup_emails.py).

1. The welcome email: once per person, after their first web sign-in, in one
   of two variants (first member of a new organisation, or someone joining an
   existing one). Claimed with a conditional UPDATE so it goes out once.
2. The operator's notice: one email to the super admin notification address
   for each new account, in every channel that creates one, unless switched
   off.

Sends are recorded by patching notifications.send_email. In a request both
emails go out after the response is closed (response.call_on_close); the
Flask test client does not close responses by itself, so tests that drive
routes close them.
"""
import ast
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import (  # noqa: E402
    db, User, Tenant, TenantMembership, EmailConfig, SystemConfig, GlobalRole, MaturityState,
    AuthConfig, AccessRequest, EmailVerification, SetupToken,
)
from tests.app_test_utils import load_test_app  # noqa: E402

import signup_emails  # noqa: E402
from notifications import build_welcome_email, build_signup_notification_email  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASSWORD = 'Str0ngPassword'
OPERATOR = 'operator@decisions.example'
BASE = 'https://app.example.test'


# ==================== Fixtures and helpers ====================

class Outbox:
    """Stands in for notifications.send_email and records what would have been sent."""

    def __init__(self, result=True, error=None):
        self.sent = []
        self.result = result
        self.error = error

    def __call__(self, email_config, to_email, subject, html_content, text_content=None):
        if self.error:
            raise self.error
        self.sent.append({'to': to_email, 'subject': subject, 'html': html_content, 'text': text_content})
        return self.result

    def to(self, address):
        return [mail for mail in self.sent if mail['to'] == address]

    def welcomes(self):
        return [mail for mail in self.sent if mail['subject'] == 'Welcome to Decision Records']


@pytest.fixture
def outbox(monkeypatch):
    box = Outbox()
    monkeypatch.setattr('notifications.send_email', box)
    return box


@pytest.fixture
def real_app(monkeypatch):
    monkeypatch.setenv('APP_BASE_URL', BASE)
    monkeypatch.delenv('OAUTH_BASE_URL', raising=False)
    app_module, test_app = load_test_app(secret_key='test-secret-key-signup-emails-' + 'x' * 8)
    with test_app.app_context():
        db.create_all()
        app_module.init_database()
        yield app_module, test_app
        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


def configure_email(enabled=True):
    db.session.add(EmailConfig(
        domain='system', smtp_server='smtp.example.test', smtp_port=587,
        smtp_username='mailer', smtp_password='secret', from_email='noreply@example.test',
        enabled=enabled))
    db.session.commit()


def configure_operator(address=OPERATOR):
    SystemConfig.set(SystemConfig.KEY_SUPER_ADMIN_EMAIL, address)


def make_tenant(domain='acme.test', name=None):
    tenant = Tenant.query.filter_by(domain=domain).first()
    if tenant:
        return tenant
    tenant = Tenant(domain=domain, name=name or domain, status='active',
                    maturity_state=MaturityState.BOOTSTRAP)
    db.session.add(tenant)
    db.session.commit()
    return tenant


def make_user(email, *, role=GlobalRole.USER, first_name='Pat', last_name='Example',
              welcomed=False, membership=True, tenant_name=None, email_verified=True, created_at=None):
    domain = email.split('@')[1]
    tenant = make_tenant(domain, tenant_name)
    user = User(email=email, sso_domain=domain, auth_type='local', email_verified=email_verified,
                is_admin=role != GlobalRole.USER)
    if created_at is not None:
        user.created_at = created_at
    user.set_name(first_name=first_name, last_name=last_name)
    user.set_password(PASSWORD)
    if welcomed:
        user.welcome_email_sent_at = datetime.now(timezone.utc)
    db.session.add(user)
    db.session.flush()
    if membership:
        db.session.add(TenantMembership(user_id=user.id, tenant_id=tenant.id, global_role=role))
    db.session.commit()
    return user


def record_welcome_migration(applied_at=None):
    """What startup leaves on the fixture database: migration 2.11.0 recorded."""
    from migrations import ensure_migrations_table
    ensure_migrations_table(db)
    db.session.remove()
    with db.engine.connect() as conn:
        conn.execute(db.text("DELETE FROM schema_migrations WHERE version = '2.11.0'"))
        if applied_at is None:
            conn.execute(db.text("INSERT INTO schema_migrations (version, description) VALUES ('2.11.0', 'test')"))
        else:
            conn.execute(db.text("INSERT INTO schema_migrations (version, description, applied_at) "
                                 "VALUES ('2.11.0', 'test', :at)"), {'at': applied_at})
        conn.commit()


@pytest.fixture
def migrated(app):
    """The conftest app (tables only) with migration 2.11.0 recorded a minute ago."""
    record_welcome_migration(datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1))
    return app


def stamp_of(user_id):
    db.session.expire_all()
    return db.session.get(User, user_id).welcome_email_sent_at


def password_sign_in(test_app, email, password=PASSWORD):
    client = test_app.test_client()
    response = client.post('/api/auth/login', json={'email': email, 'password': password})
    status = response.status_code
    response.close()  # what the WSGI server does once the response is sent
    return client, status


def visible_text(html_part):
    """What a reader sees of an HTML part: no head, style, tags or declarations."""
    import html as html_module
    import re
    body = re.sub(r'(?is)<head>.*?</head>|<!DOCTYPE[^>]*>', '', html_part)
    return html_module.unescape(re.sub(r'<[^>]+>', ' ', body))


def assert_plain(text):
    """Short and plain: no exclamation marks, British spelling."""
    if '<html' in text:
        text = visible_text(text)
    assert '!' not in text
    assert 'organization' not in text.lower()


# ==================== 1. The welcome email: content ====================

class TestWelcomeEmailContent:

    def welcome(self, **overrides):
        values = dict(
            first_name='Pat', organisation_name='Acme', organisation_url=f'{BASE}/acme.test',
            new_decision_url=f'{BASE}/acme.test/decision/new', login_url=f'{BASE}/acme.test/login',
            settings_url=f'{BASE}/acme.test/admin', is_first_member=True,
            integrations=('Slack', 'Microsoft Teams', 'an AI assistant through MCP'),
            support_email='help@decisions.example',
        )
        values.update(overrides)
        return build_welcome_email(**values)

    def test_administrator_variant_says_what_it_is_and_gives_three_steps(self):
        subject, html, text = self.welcome()

        assert subject == 'Welcome to Decision Records'
        assert 'Acme is set up in Decision Records. From now on, this is where it keeps its decisions' in text
        assert 'Three things to do next:' in text
        assert f'1. Record your first decision: {BASE}/acme.test/decision/new' in text
        assert f'2. Invite colleagues: {BASE}/acme.test/login' in text
        assert ('3. Connect Slack, Microsoft Teams or an AI assistant through MCP: '
                f'{BASE}/acme.test/admin') in text
        assert 'help@decisions.example' in text
        assert f'href="{BASE}/acme.test/decision/new"' in html
        assert html.count('<li') == 3
        assert_plain(text)
        assert_plain(html)

    def test_community_administrator_variant_has_no_integration_step(self):
        _, html, text = self.welcome(integrations=())

        assert 'Two things to do next:' in text
        assert 'Connect' not in text
        assert 'Slack' not in text and 'Teams' not in text and 'MCP' not in text
        assert html.count('<li') == 2

    def test_member_variant_names_the_organisation_and_how_to_record(self):
        subject, html, text = self.welcome(is_first_member=False, integrations=())

        assert subject == 'Welcome to Decision Records'
        assert 'You are now a member of Acme in Decision Records' in text
        assert f"Your organisation's decisions: {BASE}/acme.test" in text
        assert 'To record one, choose New Decision' in text
        assert 'Invite colleagues' not in text and 'things to do next' not in text
        assert 'help@decisions.example' in text
        assert f'href="{BASE}/acme.test"' in html
        assert_plain(text)

    def test_without_a_support_address_there_is_no_help_line(self):
        _, html, text = self.welcome(support_email=None)
        assert 'If you have a question' not in text
        assert 'If you have a question' not in html

    def test_without_a_first_name_the_greeting_is_plain(self):
        _, _, text = self.welcome(first_name=None)
        assert 'Hello,' in text

    def test_text_people_supplied_is_escaped_in_html(self):
        _, html, _ = self.welcome(first_name='<img src=x onerror=alert(1)>Pat',
                                  organisation_name='Acme <script>alert(1)</script> & Co')
        assert '<script>' not in html and '<img' not in html
        assert 'Acme alert(1) &amp; Co' in html


# ==================== 1. The welcome email: once, and only when due ====================

class TestWelcomeIsSentOnce:

    def test_first_member_gets_the_administrator_variant_once(self, migrated, outbox):
        configure_email()
        user = make_user('founder@acme.test', role=GlobalRole.PROVISIONAL_ADMIN, tenant_name='Acme Ltd')

        assert signup_emails.send_welcome_if_due(user.id, BASE) is True
        assert signup_emails.send_welcome_if_due(user.id, BASE) is False

        assert len(outbox.sent) == 1
        mail = outbox.sent[0]
        assert mail['to'] == 'founder@acme.test'
        assert 'Hello Pat,' in mail['text']
        assert 'Acme Ltd is set up in Decision Records.' in mail['text']
        assert f'{BASE}/acme.test/decision/new' in mail['text']
        assert stamp_of(user.id) is not None

    def test_a_later_member_gets_the_member_variant(self, migrated, outbox):
        configure_email()
        make_user('founder@acme.test', role=GlobalRole.ADMIN, welcomed=True, tenant_name='Acme Ltd')
        newcomer = make_user('newcomer@acme.test', first_name='Sam')

        assert signup_emails.send_welcome_if_due(newcomer.id, BASE) is True

        text = outbox.sent[0]['text']
        assert 'Hello Sam,' in text
        assert 'You are now a member of Acme Ltd in Decision Records' in text
        assert f"Your organisation's decisions: {BASE}/acme.test" in text

    def test_first_account_without_a_membership_yet_counts_as_the_first_member(self, migrated, outbox):
        configure_email()
        user = make_user('solo@direct.test', membership=False)
        Tenant.query.filter_by(domain='direct.test').delete()
        db.session.commit()

        assert signup_emails.send_welcome_if_due(user.id, BASE) is True
        assert 'things to do next' in outbox.sent[0]['text']

    def test_the_claim_is_a_conditional_update_only_one_caller_wins(self, migrated):
        user = make_user('pat@acme.test')

        assert signup_emails.claim_welcome(user.id) is True
        assert signup_emails.claim_welcome(user.id) is False
        assert stamp_of(user.id) is not None

    def test_a_worker_that_loses_the_race_sends_nothing(self, migrated, outbox, monkeypatch):
        """Another worker stamps the row between our due-check and our claim."""
        configure_email()
        user = make_user('pat@acme.test')
        real_config = signup_emails._system_email_config

        def config_then_other_worker_claims():
            config = real_config()
            with db.engine.connect() as conn:
                conn.execute(db.text("UPDATE users SET welcome_email_sent_at = :now WHERE id = :id"),
                             {'now': datetime.now(timezone.utc).replace(tzinfo=None), 'id': user.id})
                conn.commit()
            return config

        monkeypatch.setattr(signup_emails, '_system_email_config', config_then_other_worker_claims)

        assert signup_emails.send_welcome_if_due(user.id, BASE) is False
        assert outbox.sent == []

    def test_already_welcomed_account_is_not_mailed(self, migrated, outbox):
        configure_email()
        user = make_user('pat@acme.test', welcomed=True)
        assert signup_emails.send_welcome_if_due(user.id, BASE) is False
        assert outbox.sent == []

    @pytest.mark.parametrize('configured', ['none', 'disabled'])
    def test_without_system_email_nothing_is_sent_and_nothing_is_stamped(self, migrated, outbox, configured):
        if configured == 'disabled':
            configure_email(enabled=False)
        user = make_user('pat@acme.test')

        assert signup_emails.send_welcome_if_due(user.id, BASE) is False
        assert outbox.sent == []
        assert stamp_of(user.id) is None  # so it can go out once email is configured

    def test_placeholder_address_from_teams_is_not_mailed_or_stamped(self, migrated, outbox):
        configure_email()
        user = make_user('teams_abcd1234@placeholder.local')
        assert signup_emails.send_welcome_if_due(user.id, BASE) is False
        assert outbox.sent == []
        assert stamp_of(user.id) is None

    @pytest.mark.parametrize('failure', ['returns_false', 'raises'])
    def test_failed_send_releases_the_claim_for_the_next_sign_in(self, migrated, monkeypatch, failure):
        configure_email()
        user = make_user('pat@acme.test')
        box = Outbox(result=False) if failure == 'returns_false' else Outbox(error=OSError('SMTP down'))
        monkeypatch.setattr('notifications.send_email', box)

        assert signup_emails.send_welcome_if_due(user.id, BASE) is False
        assert stamp_of(user.id) is None

    def test_enterprise_names_the_integrations_the_installation_offers(self, migrated, outbox, monkeypatch):
        import feature_flags
        configure_email()
        user = make_user('founder@acme.test', role=GlobalRole.PROVISIONAL_ADMIN)
        monkeypatch.setitem(feature_flags.FEATURES, 'slack_integration', True)
        monkeypatch.setitem(feature_flags.FEATURES, 'teams_integration', True)
        monkeypatch.setitem(feature_flags.FEATURES, 'ai_features', True)

        # The MCP server is off for the installation: not offered
        signup_emails.send_welcome_if_due(user.id, BASE)
        text = outbox.sent[0]['text']
        assert '3. Connect Slack or Microsoft Teams' in text
        assert 'MCP' not in text

        SystemConfig.set(SystemConfig.KEY_AI_FEATURES_ENABLED, 'true')
        SystemConfig.set(SystemConfig.KEY_AI_MCP_SERVER_ENABLED, 'true')
        signup_emails.release_welcome(user.id)
        signup_emails.send_welcome_if_due(user.id, BASE)
        assert '3. Connect Slack, Microsoft Teams or an AI assistant through MCP' in outbox.sent[1]['text']

    def test_community_edition_offers_no_integration(self, migrated, outbox, monkeypatch):
        import feature_flags
        configure_email()
        user = make_user('founder@acme.test', role=GlobalRole.PROVISIONAL_ADMIN)
        for flag in ('slack_integration', 'teams_integration', 'ai_features'):
            monkeypatch.setitem(feature_flags.FEATURES, flag, False)

        signup_emails.send_welcome_if_due(user.id, BASE)
        text = outbox.sent[0]['text']
        assert 'Two things to do next' in text
        assert 'Connect' not in text

    def test_support_address_is_the_configured_one(self, migrated, outbox):
        configure_email()
        SystemConfig.set(SystemConfig.KEY_SUPPORT_EMAIL, 'support@acme-host.example')
        user = make_user('pat@acme.test')
        signup_emails.send_welcome_if_due(user.id, BASE)
        assert 'If you have a question, write to support@acme-host.example.' in outbox.sent[0]['text']

    def test_switching_email_notifications_off_does_not_stop_the_welcome(self, migrated, outbox):
        from models import UserConsent
        configure_email()
        user = make_user('pat@acme.test')
        db.session.add(UserConsent(user_id=user.id, consent_type=UserConsent.CONSENT_EMAIL_NOTIFICATIONS,
                                   granted=False))
        db.session.commit()
        assert signup_emails.send_welcome_if_due(user.id, BASE) is True


# ==================== 1. The welcome email: through the sign-in routes ====================

class TestWelcomeThroughSignIn:

    def test_first_password_sign_in_sends_it_after_the_response_and_only_once(self, real_app, outbox):
        _, test_app = real_app
        configure_email()
        user = make_user('pat@acme.test')

        client = test_app.test_client()
        response = client.post('/api/auth/login', json={'email': 'pat@acme.test', 'password': PASSWORD})
        assert response.status_code == 200
        assert outbox.welcomes() == []  # nothing is sent before the response has gone
        response.close()
        assert len(outbox.welcomes()) == 1

        password_sign_in(test_app, 'pat@acme.test')
        password_sign_in(test_app, 'pat@acme.test')
        assert len(outbox.welcomes()) == 1
        assert stamp_of(user.id) is not None

    def test_failed_sign_in_sends_nothing(self, real_app, outbox):
        _, test_app = real_app
        configure_email()
        user = make_user('pat@acme.test')

        _, status = password_sign_in(test_app, 'pat@acme.test', password='wrong-password-1')

        assert status == 401
        assert outbox.welcomes() == []
        assert stamp_of(user.id) is None

    @pytest.mark.parametrize('failure', [OSError('SMTP connection refused'), RuntimeError('boom')])
    def test_a_failing_send_does_not_break_sign_in(self, real_app, monkeypatch, failure):
        _, test_app = real_app
        configure_email()
        user = make_user('pat@acme.test')
        monkeypatch.setattr('notifications.send_email', Outbox(error=failure))

        client, status = password_sign_in(test_app, 'pat@acme.test')

        assert status == 200
        assert client.get('/api/user/me').status_code == 200
        assert stamp_of(user.id) is None  # tried again at the next sign-in

    def test_a_failure_while_scheduling_does_not_break_sign_in(self, real_app, monkeypatch):
        _, test_app = real_app
        make_user('pat@acme.test')

        def broken(*args, **kwargs):
            raise RuntimeError('scheduling broke')

        monkeypatch.setattr(signup_emails, '_after_response', broken)
        client, status = password_sign_in(test_app, 'pat@acme.test')
        assert status == 200
        assert client.get('/api/user/me').status_code == 200

    def test_set_up_link_sign_in_sends_it(self, real_app, outbox):
        """An account approved by an administrator: the set-up mail first, the welcome after sign-in."""
        _, test_app = real_app
        configure_email()
        user = make_user('newhire@acme.test', email_verified=False)  # as an approved access request leaves it
        token = SetupToken.create_for_user(user)._token_string

        response = test_app.test_client().post('/api/auth/setup-password',
                                               json={'token': token, 'password': PASSWORD})
        assert response.status_code == 200, response.get_json()
        response.close()

        assert [mail['to'] for mail in outbox.welcomes()] == ['newhire@acme.test']
        db.session.expire_all()
        assert db.session.get(User, user.id).email_verified is True

    def test_bot_created_account_is_welcomed_at_its_first_web_sign_in_not_before(self, real_app, outbox):
        _, test_app = real_app
        configure_email()
        user = make_user('alex@acme.test')  # as the Teams or Slack bot leaves it: never signed in
        assert outbox.welcomes() == []

        password_sign_in(test_app, 'alex@acme.test')
        assert [mail['to'] for mail in outbox.welcomes()] == ['alex@acme.test']
        assert stamp_of(user.id) is not None


# ==================== 1. Every web sign-in passes the hook ====================

def _production_python_files():
    skip_dirs = {'.git', '.venv', 'venv', 'node_modules', 'tests', 'marketing', 'dist', '__pycache__',
                 'scripts', 'e2e', 'frontend'}
    for root, dirs, files in os.walk(REPO_ROOT):
        dirs[:] = [d for d in dirs if d not in skip_dirs and not d.startswith('.')]
        for name in files:
            if name.endswith('.py'):
                yield os.path.join(root, name)


def _functions(path):
    with open(path, encoding='utf-8') as handle:
        tree = ast.parse(handle.read())
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


class TestEveryPathIsCovered:

    def test_every_web_session_starts_in_start_user_session(self):
        """Wider than test_auth_session_oauth: every production module, Enterprise ones included."""
        offenders = []
        for path in _production_python_files():
            for func in _functions(path):
                for node in ast.walk(func):
                    if not isinstance(node, ast.Assign):
                        continue
                    for target in node.targets:
                        if (isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name)
                                and target.value.id == 'session' and isinstance(target.slice, ast.Constant)
                                and target.slice.value == 'user_id'):
                            rel = os.path.relpath(path, REPO_ROOT)
                            if (rel, func.name) != ('auth.py', 'start_user_session'):
                                offenders.append(f'{rel}:{node.lineno} in {func.name}()')
        assert offenders == [], offenders

    def test_start_user_session_schedules_the_welcome(self):
        import inspect
        import auth
        assert 'welcome_on_sign_in(user)' in inspect.getsource(auth.start_user_session)

    # Functions that create an account and how the operator hears of it
    CREATION_EXEMPT = {
        # Sets user.created_by_sign_in; each caller notifies once the organisation is settled
        ('auth.py', 'get_or_create_user'),
        # Called by get_or_provision_user, which notifies after its commit
        ('ee/backend/teams/teams_service.py', '_auto_provision_user'),
        # Test-data endpoints, refused unless FLASK_ENV=testing
        ('app.py', 'create_test_user'),
        ('app.py', 'create_test_retention_backlog'),
        ('app.py', 'create_incomplete_test_user'),
    }

    def test_every_function_that_creates_an_account_notifies_the_operator(self):
        missing = []
        for path in _production_python_files():
            rel = os.path.relpath(path, REPO_ROOT)
            for func in _functions(path):
                source_calls = {
                    (node.func.id if isinstance(node.func, ast.Name) else
                     node.func.attr if isinstance(node.func, ast.Attribute) else None)
                    for node in ast.walk(func) if isinstance(node, ast.Call)
                }
                creates = 'User' in source_calls or 'get_or_create_user' in source_calls \
                    or '_auto_provision_user' in source_calls
                if not creates or (rel, func.name) in self.CREATION_EXEMPT:
                    continue
                if 'account_created' not in source_calls:
                    missing.append(f'{rel}: {func.name}()')
        assert missing == [], f'Account created without notifying the operator: {missing}'


# ==================== 2. The operator's notice: content and conditions ====================

class TestOperatorNoticeContent:

    def notice(self, **overrides):
        values = dict(
            name='Pat Example', email='pat@acme.test', organisation_name='Acme Ltd',
            organisation_domain='acme.test', channel_label='Google sign-in', is_new_organisation=True,
            member_count=1, created_at_utc=datetime(2026, 12, 15, 9, 30, tzinfo=timezone.utc),
            tenants_url=f'{BASE}/superadmin/tenants',
        )
        values.update(overrides)
        return build_signup_notification_email(**values)

    def test_new_organisation(self):
        subject, html, text = self.notice()
        assert subject == 'New organisation: acme.test (first user Pat Example)'
        for line in ('Name: Pat Example', 'Email address: pat@acme.test', 'Organisation: Acme Ltd (acme.test)',
                     'New organisation: Yes', 'How they arrived: Google sign-in', 'Members now: 1',
                     'Time: 2026-12-15 09:30 UTC', f'Organisations: {BASE}/superadmin/tenants'):
            assert line in text
        assert f'href="{BASE}/superadmin/tenants"' in html

    def test_new_member_of_an_existing_organisation(self):
        subject, _, text = self.notice(is_new_organisation=False, member_count=7,
                                       organisation_name='acme.test')
        assert subject == 'New member of acme.test: Pat Example'
        assert 'New organisation: No' in text
        assert 'Members now: 7' in text
        assert 'Organisation: acme.test\n' in text

    def test_without_a_name_the_address_stands_in(self):
        subject, _, text = self.notice(name='')
        assert subject == 'New organisation: acme.test (first user pat@acme.test)'
        assert 'Name: Not given' in text

    def test_what_people_supplied_is_escaped_and_the_subject_stays_on_one_line(self):
        subject, html, _ = self.notice(name='Eve\r\nBcc: victim@example.com <script>x</script>',
                                       organisation_name='<b>Evil</b> & Co')
        assert '\n' not in subject and '\r' not in subject
        assert '<script>' not in html and '<b>Evil' not in html
        assert 'Evil &amp; Co' in html


class TestOperatorNoticeConditions:

    def test_sent_to_the_operator(self, app, outbox):
        configure_email()
        configure_operator()
        user = make_user('pat@acme.test', role=GlobalRole.PROVISIONAL_ADMIN)

        assert signup_emails.send_signup_notification(user.id, 'google', BASE) is True

        assert [mail['to'] for mail in outbox.sent] == [OPERATOR]
        assert outbox.sent[0]['subject'] == 'New organisation: acme.test (first user Pat Example)'
        assert 'How they arrived: Google sign-in' in outbox.sent[0]['text']

    def test_a_second_member_is_reported_as_joining(self, app, outbox):
        configure_email()
        configure_operator()
        make_user('founder@acme.test', role=GlobalRole.ADMIN)
        user = make_user('sam@acme.test', first_name='Sam', last_name='Jones')

        signup_emails.send_signup_notification(user.id, 'access_request', BASE)

        assert outbox.sent[0]['subject'] == 'New member of acme.test: Sam Jones'
        assert 'Members now: 2' in outbox.sent[0]['text']

    def test_no_operator_address_sends_nothing(self, app, outbox):
        configure_email()
        user = make_user('pat@acme.test')
        assert signup_emails.send_signup_notification(user.id, 'google', BASE) is False
        assert outbox.sent == []

    def test_no_system_email_sends_nothing(self, app, outbox):
        configure_operator()
        user = make_user('pat@acme.test')
        assert signup_emails.send_signup_notification(user.id, 'google', BASE) is False
        assert outbox.sent == []

    def test_switched_off_sends_nothing(self, app, outbox):
        configure_email()
        configure_operator()
        SystemConfig.set(SystemConfig.KEY_SIGNUP_NOTIFICATIONS_ENABLED, 'false')
        user = make_user('pat@acme.test')
        assert signup_emails.send_signup_notification(user.id, 'google', BASE) is False
        assert outbox.sent == []

    def test_on_by_default(self, app):
        assert signup_emails.signup_notifications_enabled() is True

    def test_a_failing_send_never_reaches_the_caller(self, app, monkeypatch):
        configure_email()
        configure_operator()
        user = make_user('pat@acme.test')
        monkeypatch.setattr('notifications.send_email', Outbox(error=OSError('SMTP down')))

        signup_emails.account_created(user, 'google')  # does not raise

    def test_none_and_unsaved_users_are_ignored(self, app, outbox):
        configure_email()
        configure_operator()
        signup_emails.account_created(None, 'google')
        signup_emails.account_created(User(email='x@acme.test', sso_domain='acme.test'), 'google')
        assert outbox.sent == []


# ==================== 2. The setting ====================

def super_admin(test_app):
    from models import DEFAULT_MASTER_USERNAME, DEFAULT_MASTER_PASSWORD
    client = test_app.test_client()
    response = client.post('/auth/local', json={
        'username': DEFAULT_MASTER_USERNAME, 'password': DEFAULT_MASTER_PASSWORD})
    assert response.status_code == 200, response.get_json()
    client.environ_base['HTTP_X_CSRF_TOKEN'] = response.headers.get('X-CSRF-Token', '')
    return client


class TestSignupNotificationSetting:

    def test_read_and_switch(self, real_app):
        _, test_app = real_app
        client = super_admin(test_app)

        assert client.get('/api/system/signup-notifications').get_json() == {'enabled': True}

        response = client.put('/api/system/signup-notifications', json={'enabled': False})
        assert response.status_code == 200, response.get_json()
        assert response.get_json()['enabled'] is False
        assert client.get('/api/system/signup-notifications').get_json() == {'enabled': False}
        assert signup_emails.signup_notifications_enabled() is False

        assert client.put('/api/system/signup-notifications', json={'enabled': True}).status_code == 200
        assert signup_emails.signup_notifications_enabled() is True

    @pytest.mark.parametrize('body', [{}, {'enabled': 'yes'}, {'enabled': None}, {'enabled': 1}])
    def test_anything_but_a_boolean_is_refused(self, real_app, body):
        _, test_app = real_app
        client = super_admin(test_app)
        response = client.put('/api/system/signup-notifications', json=body)
        assert response.status_code == 400
        assert 'error' in response.get_json()
        assert signup_emails.signup_notifications_enabled() is True

    def test_only_the_super_admin_may_read_or_change_it(self, real_app):
        _, test_app = real_app
        make_user('owner@acme.test', role=GlobalRole.ADMIN, welcomed=True)
        anonymous = test_app.test_client()
        assert anonymous.get('/api/system/signup-notifications').status_code in (401, 403)

        client = test_app.test_client()
        login = client.post('/api/auth/login', json={'email': 'owner@acme.test', 'password': PASSWORD})
        client.environ_base['HTTP_X_CSRF_TOKEN'] = login.headers['X-CSRF-Token']
        assert client.get('/api/system/signup-notifications').status_code in (401, 403)
        assert client.put('/api/system/signup-notifications', json={'enabled': False}).status_code in (401, 403)
        assert signup_emails.signup_notifications_enabled() is True


# ==================== 2. Each channel that creates an account notifies once ====================

def operator_mails(outbox):
    return outbox.to(OPERATOR)


@pytest.fixture
def notifying(real_app, outbox):
    configure_email()
    configure_operator()
    return real_app[1]


class TestEachCreationChannelNotifiesOnce:

    def test_direct_sign_up(self, notifying, outbox):
        SystemConfig.set(SystemConfig.KEY_EMAIL_VERIFICATION_REQUIRED, 'false')
        response = notifying.test_client().post('/api/auth/direct-signup', json={
            'email': 'founder@newco.test', 'first_name': 'Fran', 'last_name': 'Founder',
            'password': PASSWORD, 'auth_preference': 'password'})
        assert response.status_code == 200, response.get_json()
        response.close()

        mails = operator_mails(outbox)
        assert len(mails) == 1
        assert mails[0]['subject'] == 'New organisation: newco.test (first user Fran Founder)'
        assert 'Direct sign-up' in mails[0]['text']
        # Nobody proved the typed address: no welcome, and never one later
        assert outbox.welcomes() == []
        assert User.query.filter_by(email='founder@newco.test').one().welcome_email_sent_at is not None

    def test_sign_up_with_email_verification(self, notifying, outbox):
        from datetime import timedelta
        verification = EmailVerification(email='first@verified.test', name='Vera First',
                                         domain='verified.test', purpose='signup', token='verify-token-1',
                                         expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
        db.session.add(verification)
        db.session.commit()

        response = notifying.test_client().post(f'/api/auth/verify-email/{verification.token}')
        assert response.status_code == 200, response.get_json()
        response.close()
        again = notifying.test_client().post(f'/api/auth/verify-email/{verification.token}')
        again.close()

        mails = operator_mails(outbox)
        assert len(mails) == 1
        assert mails[0]['subject'].startswith('New organisation: verified.test')
        assert 'Sign-up with a verified email address' in mails[0]['text']
        assert outbox.welcomes() == []  # not before the person has signed in

    def test_access_request_approved_by_an_administrator(self, notifying, outbox):
        make_user('owner@acme.test', role=GlobalRole.ADMIN, welcomed=True)
        db.session.add(AuthConfig(domain='acme.test', require_approval=True))
        db.session.add(AccessRequest(email='newcomer@acme.test', name='New Comer', domain='acme.test',
                                     reason='I work here'))
        db.session.commit()
        request_id = AccessRequest.query.one().id

        client = notifying.test_client()
        login = client.post('/api/auth/login', json={'email': 'owner@acme.test', 'password': PASSWORD})
        login.close()
        client.environ_base['HTTP_X_CSRF_TOKEN'] = login.headers['X-CSRF-Token']
        response = client.post(f'/api/admin/access-requests/{request_id}/approve', json={})
        assert response.status_code == 200, response.get_json()
        response.close()

        mails = operator_mails(outbox)
        assert len(mails) == 1
        assert mails[0]['subject'] == 'New member of acme.test: New Comer'
        assert 'Access request approved by an administrator' in mails[0]['text']
        assert 'Members now' in mails[0]['text']
        assert 'newcomer@acme.test' not in [mail['to'] for mail in outbox.welcomes()]

    def test_access_request_approved_automatically(self, notifying, outbox):
        make_user('owner@acme.test', role=GlobalRole.PROVISIONAL_ADMIN, welcomed=True)
        with patch('notifications.send_account_setup_email', return_value=True):
            response = notifying.test_client().post('/api/auth/access-request', json={
                'email': 'newcomer@acme.test', 'first_name': 'New', 'last_name': 'Comer',
                'domain': 'acme.test', 'reason': 'I work here'})
        assert response.status_code == 200, response.get_json()
        assert response.get_json()['auto_approved'] is True
        response.close()

        mails = operator_mails(outbox)
        assert len(mails) == 1
        assert 'Access request approved automatically' in mails[0]['text']

    def test_automatic_approval_whose_set_up_mail_failed_is_not_reported(self, notifying, outbox):
        make_user('owner@acme.test', role=GlobalRole.PROVISIONAL_ADMIN, welcomed=True)
        with patch('notifications.send_account_setup_email', return_value=False):
            response = notifying.test_client().post('/api/auth/access-request', json={
                'email': 'newcomer@acme.test', 'first_name': 'New', 'last_name': 'Comer',
                'domain': 'acme.test', 'reason': 'I work here'})
        assert response.get_json()['auto_approved'] is False  # the account was withdrawn
        response.close()
        assert operator_mails(outbox) == []

    def test_microsoft_identity_sign_in_reports_new_accounts_only(self, notifying, outbox):
        """Microsoft sign-in, the Teams OIDC sign-in and the Teams tab share microsoft_identity.sign_in."""
        import uuid
        import microsoft_identity

        def identity(email):
            domain = email.split('@')[1]
            return {
                'email': email, 'name': 'Morgan Ms', 'domain': domain,
                'object_id': str(uuid.uuid5(uuid.NAMESPACE_DNS, email)),
                'ms_tenant_id': str(uuid.uuid5(uuid.NAMESPACE_DNS, domain)),
            }

        # Outside a request the notice is sent at once
        microsoft_identity.sign_in(identity('morgan@ms.test'), user_limit_refusal=lambda *a: None,
                                   new_account_auth_type=None, channel='microsoft')
        microsoft_identity.sign_in(identity('morgan@ms.test'), user_limit_refusal=lambda *a: None,
                                   new_account_auth_type=None, channel='microsoft')
        microsoft_identity.sign_in(identity('casey@ms.test'), user_limit_refusal=lambda *a: None)

        mails = operator_mails(outbox)
        assert [mail['subject'] for mail in mails] == [
            'New organisation: ms.test (first user Morgan Ms)',
            'New member of ms.test: Morgan Ms',
        ]
        assert 'How they arrived: Microsoft sign-in' in mails[0]['text']
        assert 'How they arrived: Microsoft Teams sign-in' in mails[1]['text']
        assert 'casey@ms.test' in mails[1]['text']

    def test_get_or_create_user_marks_only_the_account_it_created(self, app):
        from auth import get_or_create_user
        created = get_or_create_user('new@acme.test', 'New Person', 'sub-1', 'acme.test')
        assert created.created_by_sign_in is True
        db.session.expire_all()
        again = get_or_create_user('new@acme.test', 'New Person', 'sub-1', 'acme.test')
        assert getattr(again, 'created_by_sign_in', False) is False

    def test_passkey_registration_of_a_new_account(self, notifying, monkeypatch):
        import webauthn_auth
        from types import SimpleNamespace
        calls = []
        monkeypatch.setattr(signup_emails, 'account_created', lambda user, channel: calls.append((user.email, channel)))
        monkeypatch.setattr(webauthn_auth, 'new_account_registration_refusal', lambda email, domain: None)
        monkeypatch.setattr(webauthn_auth, 'verify_registration_response', lambda **kwargs: SimpleNamespace(
            credential_id=b'cred-1', credential_public_key=b'key', sign_count=0))

        with notifying.test_request_context('/api/webauthn/register/verify'):
            from flask import session
            session['webauthn_register_challenge'] = 'Y2hhbGxlbmdl'
            session['webauthn_register_email'] = 'key@passkey.test'
            session['webauthn_register_name'] = 'Kim Key'
            session['webauthn_register_domain'] = 'passkey.test'
            session['webauthn_register_user_id'] = None
            user, error = webauthn_auth.verify_registration({'id': 'x'}, 'Laptop')
            assert error is None, error

        assert calls == [('key@passkey.test', 'passkey')]
        # A typed address nobody proved: never welcomed
        assert stamp_of(user.id) is not None

    @pytest.mark.parametrize('provider_name,channel,label', [
        ('google', 'google', 'Google sign-in'),
        ('slack', 'slack', 'Slack sign-in'),
        ('microsoft', 'microsoft', 'Microsoft sign-in'),
        ('teams', 'teams', 'Microsoft Teams sign-in'),
    ])
    def test_social_sign_in_creating_an_account(self, notifying, outbox, monkeypatch,
                                                provider_name, channel, label):
        from tests.test_auth_session_oauth import PROVIDER_FACTORIES, sign_in
        provider = PROVIDER_FACTORIES[provider_name]().install(monkeypatch)

        client = notifying.test_client()
        first = sign_in(client, provider, 'new@social.test')
        assert first.status_code == 302, first.get_data(as_text=True)
        first.close()
        again = sign_in(notifying.test_client(), provider, 'new@social.test')
        again.close()

        mails = operator_mails(outbox)
        assert len(mails) == 1
        assert mails[0]['subject'] == 'New organisation: social.test (first user Pat Example)'
        assert f'How they arrived: {label}' in mails[0]['text']
        assert [mail['to'] for mail in outbox.welcomes()] == ['new@social.test']

    def test_returning_sign_in_reports_nothing(self, notifying, outbox):
        make_user('pat@acme.test', welcomed=True)
        password_sign_in(notifying, 'pat@acme.test')
        assert operator_mails(outbox) == []


try:
    from ee.backend.teams.teams_service import TeamsService
    from models import TeamsWorkspace
    EE_TEAMS = os.environ.get('DECISION_RECORDS_EDITION', 'community') == 'enterprise'
except ImportError:
    EE_TEAMS = False


@pytest.mark.skipif(not EE_TEAMS, reason='Enterprise Edition Teams modules not available')
class TestTeamsBotProvisioningNotifies:

    def test_bot_reports_a_new_account_once_and_sends_no_welcome(self, notifying, outbox):
        tenant = make_tenant('bot.test')
        workspace = TeamsWorkspace(ms_tenant_id='11111111-1111-1111-1111-111111111111', is_active=True,
                                   tenant_id=tenant.id)
        db.session.add(workspace)
        db.session.commit()
        service = TeamsService(workspace)

        _, user, _ = service.get_or_provision_user('aaaaaaaa-0000-0000-0000-000000000001',
                                                   'robin@bot.test', 'Robin Bot')
        assert user is not None
        service.get_or_provision_user('aaaaaaaa-0000-0000-0000-000000000001', 'robin@bot.test', 'Robin Bot')

        mails = operator_mails(outbox)
        assert len(mails) == 1
        assert 'Added by the Microsoft Teams bot' in mails[0]['text']
        assert outbox.welcomes() == []
        assert stamp_of(user.id) is None  # welcomed at the first web sign-in


# ==================== Review fixes ====================

class TestWelcomeOnlyForNewAccountsWithAProvenAddress:

    def test_account_created_before_the_migration_is_stamped_not_mailed(self, app, outbox):
        record_welcome_migration(datetime(2026, 6, 1, 9, 0, 0))
        configure_email()
        user = make_user('old@acme.test', created_at=datetime(2026, 1, 1, 9, 0, 0))

        assert signup_emails.send_welcome_if_due(user.id, BASE) is False
        assert outbox.sent == []
        assert stamp_of(user.id) is not None  # never considered again

    def test_account_thirty_days_old_is_stamped_not_mailed(self, migrated, outbox):
        configure_email()
        record_welcome_migration(datetime(2026, 1, 1, 9, 0, 0))
        user = make_user('late@acme.test', created_at=datetime.now(timezone.utc) - timedelta(days=30, minutes=1))

        assert signup_emails.send_welcome_if_due(user.id, BASE) is False
        assert outbox.sent == []
        assert stamp_of(user.id) is not None

    def test_account_twenty_nine_days_old_is_still_mailed(self, migrated, outbox):
        configure_email()
        record_welcome_migration(datetime(2026, 1, 1, 9, 0, 0))
        user = make_user('slow@acme.test', created_at=datetime.now(timezone.utc) - timedelta(days=29))
        assert signup_emails.send_welcome_if_due(user.id, BASE) is True

    def test_without_a_recorded_migration_nothing_is_sent(self, app, outbox):
        """If when 2.11.0 was applied cannot be read, nobody is welcomed."""
        configure_email()
        from migrations import ensure_migrations_table
        ensure_migrations_table(db)
        with db.engine.connect() as conn:
            conn.execute(db.text("DELETE FROM schema_migrations WHERE version = '2.11.0'"))
            conn.commit()
        user = make_user('pat@acme.test')

        assert signup_emails.send_welcome_if_due(user.id, BASE) is False
        assert outbox.sent == []
        assert stamp_of(user.id) is not None

    def test_without_system_email_an_account_stays_due_only_until_thirty_days(self, migrated, outbox):
        record_welcome_migration(datetime(2026, 1, 1, 9, 0, 0))
        young = make_user('young@acme.test', created_at=datetime.now(timezone.utc) - timedelta(days=2))
        old = make_user('old@acme.test', created_at=datetime.now(timezone.utc) - timedelta(days=31))

        assert signup_emails.send_welcome_if_due(young.id, BASE) is False
        assert signup_emails.send_welcome_if_due(old.id, BASE) is False
        assert stamp_of(young.id) is None
        assert stamp_of(old.id) is not None

    def test_unproven_address_is_stamped_not_mailed(self, migrated, outbox):
        configure_email()
        user = make_user('typed@acme.test', email_verified=False)

        assert signup_emails.send_welcome_if_due(user.id, BASE) is False
        assert outbox.sent == []
        assert stamp_of(user.id) is not None

    @pytest.mark.parametrize('field,value', [
        ('sso_subject', 'google-sub-1'), ('aad_object_id', 'oid-1'), ('auth_type', 'sso'), ('auth_type', 'teams'),
    ])
    def test_an_identity_provider_proves_the_address(self, migrated, outbox, field, value):
        configure_email()
        user = make_user('idp@acme.test', email_verified=False)
        setattr(user, field, value)
        db.session.commit()

        assert signup_emails.send_welcome_if_due(user.id, BASE) is True

    def test_direct_sign_up_with_verification_off_never_gets_a_welcome(self, real_app, outbox):
        _, test_app = real_app
        configure_email()
        SystemConfig.set(SystemConfig.KEY_EMAIL_VERIFICATION_REQUIRED, 'false')
        response = test_app.test_client().post('/api/auth/direct-signup', json={
            'email': 'someone@victim.test', 'first_name': '<b>Visit</b> evil.example', 'last_name': 'X',
            'password': PASSWORD, 'auth_preference': 'password'})
        assert response.status_code == 200, response.get_json()
        response.close()
        password_sign_in(test_app, 'someone@victim.test')

        assert outbox.welcomes() == []


class TestSmtpConnection:

    def config(self, use_tls):
        return EmailConfig(domain='system', smtp_server='smtp.example.test', smtp_port=587,
                           smtp_username='mailer', smtp_password='encrypted', from_email='noreply@example.test',
                           from_name='Decision Records', use_tls=use_tls, enabled=True)

    @pytest.mark.parametrize('use_tls,constructor', [(True, 'SMTP'), (False, 'SMTP_SSL')])
    def test_every_connection_has_a_timeout(self, use_tls, constructor):
        from notifications import send_email, SMTP_TIMEOUT_SECONDS
        assert SMTP_TIMEOUT_SECONDS == 15
        with patch('crypto.decrypt_password', return_value='pw'), \
                patch(f'smtplib.{constructor}') as smtp:
            assert send_email(self.config(use_tls), 'to@example.test', 'Subject', '<p>x</p>', 'x') is True
        assert smtp.call_args.kwargs.get('timeout') == 15

    def test_a_failure_closing_the_connection_after_sending_counts_as_sent(self):
        from notifications import send_email
        with patch('crypto.decrypt_password', return_value='pw'), patch('smtplib.SMTP') as smtp:
            smtp.return_value.quit.side_effect = OSError('connection reset')
            assert send_email(self.config(True), 'to@example.test', 'Subject', '<p>x</p>', 'x') is True
        smtp.return_value.sendmail.assert_called_once()

    def test_a_failure_while_sending_is_still_a_failure(self):
        from notifications import send_email
        with patch('crypto.decrypt_password', return_value='pw'), patch('smtplib.SMTP') as smtp:
            smtp.return_value.sendmail.side_effect = OSError('refused')
            assert send_email(self.config(True), 'to@example.test', 'Subject', '<p>x</p>', 'x') is False

    def test_quit_failure_does_not_release_the_welcome_claim(self, migrated):
        configure_email()
        user = make_user('pat@acme.test')
        with patch('crypto.decrypt_password', return_value='pw'), patch('smtplib.SMTP') as smtp:
            smtp.return_value.quit.side_effect = OSError('connection reset')
            assert signup_emails.send_welcome_if_due(user.id, BASE) is True
        assert stamp_of(user.id) is not None  # no second welcome at the next sign-in


class TestOperatorNoticeFlood:

    def make_recent(self, count):
        tenant = make_tenant('flood.test')
        for index in range(count):
            db.session.add(User(email=f'p{index}@flood.test', sso_domain=tenant.domain, auth_type='local'))
        db.session.commit()
        return User.query.filter_by(email=f'p{count - 1}@flood.test').one()

    def test_thirty_accounts_in_an_hour_are_all_reported(self, app, outbox):
        configure_email()
        configure_operator()
        last = self.make_recent(30)
        assert signup_emails.send_signup_notification(last.id, 'direct_signup', BASE) is True

    def test_above_thirty_in_an_hour_no_further_notice_is_sent(self, app, outbox, caplog):
        configure_email()
        configure_operator()
        last = self.make_recent(31)

        with caplog.at_level('WARNING', logger='signup_emails'):
            assert signup_emails.send_signup_notification(last.id, 'direct_signup', BASE) is False
        assert outbox.sent == []
        warnings = [r for r in caplog.records if 'not sent' in r.getMessage()]
        assert len(warnings) == 1

    def test_older_accounts_do_not_count(self, app, outbox):
        configure_email()
        configure_operator()
        self.make_recent(40)
        User.query.update({User.created_at: datetime.now(timezone.utc) - timedelta(hours=2)})
        db.session.commit()
        fresh = make_user('fresh@acme.test')
        assert signup_emails.send_signup_notification(fresh.id, 'google', BASE) is True


class TestSignInSurvivesABrokenHook:

    def test_import_failure_of_the_welcome_module_does_not_break_sign_in(self, real_app, monkeypatch):
        _, test_app = real_app
        make_user('pat@acme.test')
        monkeypatch.setitem(sys.modules, 'signup_emails', None)  # import raises ImportError

        client, status = password_sign_in(test_app, 'pat@acme.test')
        assert status == 200
        assert client.get('/api/user/me').status_code == 200
