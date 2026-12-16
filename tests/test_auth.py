"""
Tests for authentication endpoints and auth decorators.
"""
import pytest
from datetime import datetime, timedelta
from flask import Flask, g, session as flask_session

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import db, User, MasterAccount, WebAuthnCredential, TenantMembership, Tenant, GlobalRole
from auth import (
    get_current_user, is_master_account, validate_setup_token,
    complete_setup_and_login, authenticate_master, extract_domain_from_email
)


class TestGetCurrentUser:
    """Test get_current_user function."""

    def test_returns_user_when_logged_in(self, app, sample_user):
        """Returns user object when user_id in session."""
        with app.test_request_context():
            flask_session['user_id'] = sample_user.id
            user = get_current_user()
            assert user is not None
            assert user.id == sample_user.id
            assert user.email == sample_user.email

    def test_returns_none_when_not_logged_in(self, app):
        """Returns None when no user_id in session."""
        with app.test_request_context():
            user = get_current_user()
            assert user is None

    def test_returns_master_account_when_is_master(self, app, session):
        """Returns MasterAccount when is_master session flag set."""
        master = MasterAccount(username='testmaster', name='Test Master')
        master.set_password('testpass')
        session.add(master)
        session.commit()

        with app.test_request_context():
            flask_session['is_master'] = True
            flask_session['master_id'] = master.id
            user = get_current_user()
            assert user is not None
            assert isinstance(user, MasterAccount)
            assert user.username == 'testmaster'

    def test_returns_none_for_invalid_user_id(self, app):
        """Returns None when user_id doesn't exist."""
        with app.test_request_context():
            flask_session['user_id'] = 99999
            user = get_current_user()
            assert user is None


class TestIsMasterAccount:
    """Test is_master_account function."""

    def test_returns_true_when_master(self, app):
        """Returns True when is_master flag set."""
        with app.test_request_context():
            flask_session['is_master'] = True
            assert is_master_account() is True

    def test_returns_false_when_not_master(self, app):
        """Returns False when is_master not set."""
        with app.test_request_context():
            assert is_master_account() is False

    def test_returns_false_for_regular_user(self, app, sample_user):
        """Returns False for regular user session."""
        with app.test_request_context():
            flask_session['user_id'] = sample_user.id
            assert is_master_account() is False


class TestAuthenticateMaster:
    """Test master account authentication."""

    def test_authenticates_valid_credentials(self, session):
        """Authenticates master account with correct credentials."""
        master = MasterAccount(username='testmaster', name='Test Master')
        master.set_password('correctpassword')
        session.add(master)
        session.commit()

        result = authenticate_master('testmaster', 'correctpassword')
        assert result is not None
        assert result.username == 'testmaster'
        assert result.last_login is not None

    def test_rejects_invalid_password(self, session):
        """Rejects authentication with wrong password."""
        master = MasterAccount(username='testmaster', name='Test Master')
        master.set_password('correctpassword')
        session.add(master)
        session.commit()

        result = authenticate_master('testmaster', 'wrongpassword')
        assert result is None

    def test_rejects_nonexistent_username(self, session):
        """Rejects authentication for non-existent user."""
        result = authenticate_master('nonexistent', 'password')
        assert result is None

    def test_updates_last_login(self, session):
        """Updates last_login timestamp on successful auth."""
        master = MasterAccount(username='testmaster', name='Test Master')
        master.set_password('password')
        session.add(master)
        session.commit()

        old_login = master.last_login
        result = authenticate_master('testmaster', 'password')

        assert result.last_login is not None
        if old_login:
            assert result.last_login > old_login


class TestExtractDomainFromEmail:
    """Test email domain extraction."""

    def test_extracts_domain_from_email(self):
        """Extracts domain from valid email."""
        domain = extract_domain_from_email('user@example.com')
        assert domain == 'example.com'

    def test_extracts_domain_case_insensitive(self):
        """Converts domain to lowercase."""
        domain = extract_domain_from_email('user@EXAMPLE.COM')
        assert domain == 'example.com'

    def test_extracts_subdomain(self):
        """Handles subdomains correctly."""
        domain = extract_domain_from_email('user@mail.example.com')
        assert domain == 'mail.example.com'

    def test_returns_none_for_invalid_email(self):
        """Returns None for email without @."""
        domain = extract_domain_from_email('notanemail')
        assert domain is None

    def test_handles_empty_string(self):
        """Handles empty string gracefully."""
        domain = extract_domain_from_email('')
        assert domain is None


class TestPasswordHashCostInTests:
    """tests/conftest.py lowers the scrypt work factor for the test process only."""

    def test_tests_hash_with_scrypt_at_test_cost(self, sample_user):
        from werkzeug.security import check_password_hash
        sample_user.set_password('testpassword')
        assert sample_user.password_hash.startswith('scrypt:1024:8:1$')
        assert check_password_hash(sample_user.password_hash, 'testpassword')

    def test_the_application_hashes_at_production_cost(self, session, monkeypatch):
        """With the test-only default taken away, the app's own call sites hash with scrypt N=2**15.

        models.py imported the name at import time; app.py imports it from
        werkzeug.security where it hashes. Both are put back to the unpatched
        Werkzeug function, so a cheaper method written into the application
        itself would show here.
        """
        import werkzeug.security
        import models as models_module
        from tests import conftest
        from werkzeug.security import check_password_hash
        production = conftest._production_generate_password_hash
        monkeypatch.setattr(werkzeug.security, 'generate_password_hash', production)
        monkeypatch.setattr(models_module, 'generate_password_hash', production)

        user = User(email='cost@example.com', sso_domain='example.com', auth_type='local')
        user.set_password('testpassword')
        master = MasterAccount(username='cost-check')
        master.set_password('testpassword')

        for hashed in (user.password_hash, master.password_hash):
            assert hashed.startswith('scrypt:32768:8:1$')
            assert check_password_hash(hashed, 'testpassword')

    def test_no_application_call_site_chooses_its_own_method_or_cost(self):
        """Every generate_password_hash call in the application's modules takes Werkzeug's default."""
        import ast
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        offenders = []
        for path in sorted(root.glob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, 'id', None)
                if name == 'generate_password_hash' and (len(node.args) > 1 or node.keywords):
                    offenders.append(f'{path.name}:{node.lineno}')
        assert offenders == []


class TestUserModel:
    """Test User model methods."""

    def test_set_password_hashes_password(self, sample_user):
        """set_password creates password hash."""
        sample_user.set_password('testpassword')
        assert sample_user.password_hash is not None
        assert sample_user.password_hash != 'testpassword'

    def test_check_password_validates_correct_password(self, sample_user):
        """check_password returns True for correct password."""
        sample_user.set_password('testpassword')
        assert sample_user.check_password('testpassword') is True

    def test_check_password_rejects_wrong_password(self, sample_user):
        """check_password returns False for wrong password."""
        sample_user.set_password('testpassword')
        assert sample_user.check_password('wrongpassword') is False

    def test_has_password_returns_true_when_set(self, sample_user):
        """has_password returns True when password is set."""
        sample_user.set_password('password')
        assert sample_user.has_password() is True

    def test_has_password_returns_false_when_not_set(self, sample_user):
        """has_password returns False when password not set."""
        assert sample_user.has_password() is False

    def test_set_name_with_first_and_last_name(self, sample_user):
        """set_name correctly sets first_name, last_name, and name."""
        sample_user.set_name(first_name='John', last_name='Doe')
        assert sample_user.first_name == 'John'
        assert sample_user.last_name == 'Doe'
        assert sample_user.name == 'John Doe'

    def test_set_name_with_first_name_only(self, sample_user):
        """set_name handles first_name only."""
        sample_user.set_name(first_name='Jane', last_name=None)
        assert sample_user.first_name == 'Jane'
        assert sample_user.last_name is None
        assert sample_user.name == 'Jane'

    def test_set_name_with_full_name_parses_correctly(self, sample_user):
        """set_name with full_name parses into first and last name."""
        sample_user.set_name(full_name='Alice Smith')
        assert sample_user.first_name == 'Alice'
        assert sample_user.last_name == 'Smith'
        assert sample_user.name == 'Alice Smith'

    def test_set_name_with_full_name_single_word(self, sample_user):
        """set_name with single word full_name uses it as first_name."""
        sample_user.set_name(full_name='Madonna')
        assert sample_user.first_name == 'Madonna'
        assert sample_user.last_name == ''
        assert sample_user.name == 'Madonna'

    def test_set_name_with_full_name_multiple_parts(self, sample_user):
        """set_name with multi-part name puts all after first space in last_name."""
        sample_user.set_name(full_name='Mary Jane Watson')
        assert sample_user.first_name == 'Mary'
        assert sample_user.last_name == 'Jane Watson'
        assert sample_user.name == 'Mary Jane Watson'

    def test_get_full_name_with_first_and_last(self, sample_user):
        """get_full_name returns combined first and last name."""
        sample_user.first_name = 'John'
        sample_user.last_name = 'Doe'
        assert sample_user.get_full_name() == 'John Doe'

    def test_get_full_name_with_first_only(self, sample_user):
        """get_full_name returns first_name when last_name is empty."""
        sample_user.first_name = 'Jane'
        sample_user.last_name = None
        sample_user.name = None
        assert sample_user.get_full_name() == 'Jane'

    def test_get_full_name_falls_back_to_legacy_name(self, sample_user):
        """get_full_name returns legacy name when first/last not set."""
        sample_user.first_name = None
        sample_user.last_name = None
        sample_user.name = 'Legacy Name'
        assert sample_user.get_full_name() == 'Legacy Name'

    def test_get_membership_returns_correct_membership(self, session, sample_user, sample_tenant, sample_membership):
        """get_membership returns user's membership for tenant."""
        membership = sample_user.get_membership(sample_tenant.id)
        assert membership is not None
        assert membership.user_id == sample_user.id
        assert membership.tenant_id == sample_tenant.id

    def test_get_membership_by_domain(self, session, sample_user, sample_tenant, sample_membership):
        """get_membership can find membership by user's domain."""
        membership = sample_user.get_membership()
        assert membership is not None
        assert membership.tenant_id == sample_tenant.id

    def test_get_membership_returns_none_for_nonexistent(self, sample_user):
        """get_membership returns None if no membership exists."""
        membership = sample_user.get_membership(99999)
        assert membership is None

    def test_is_admin_of_returns_true_for_admin(self, session, sample_tenant, admin_user):
        """is_admin_of returns True for admin users."""
        assert admin_user.is_admin_of(sample_tenant.id) is True

    def test_is_admin_of_returns_false_for_regular_user(self, session, sample_user, sample_tenant, sample_membership):
        """is_admin_of returns False for regular users."""
        assert sample_user.is_admin_of(sample_tenant.id) is False

    def test_is_full_admin_of_returns_true_for_admin(self, session, sample_tenant, admin_user):
        """is_full_admin_of returns True for full admin."""
        assert admin_user.is_full_admin_of(sample_tenant.id) is True

    def test_is_full_admin_of_returns_false_for_steward(self, session, sample_tenant, steward_user):
        """is_full_admin_of returns False for steward."""
        assert steward_user.is_full_admin_of(sample_tenant.id) is False

    def test_to_dict_includes_key_fields(self, sample_user):
        """to_dict includes essential user fields."""
        data = sample_user.to_dict()
        assert 'id' in data
        assert 'email' in data
        assert 'name' in data
        assert 'first_name' in data
        assert 'last_name' in data
        assert 'sso_domain' in data
        assert 'auth_type' in data
        assert 'has_passkey' in data
        assert 'has_password' in data

    def test_to_dict_includes_correct_name_values(self, sample_user):
        """to_dict returns correct name values when first_name/last_name are set."""
        sample_user.set_name(first_name='Test', last_name='User')
        data = sample_user.to_dict()
        assert data['first_name'] == 'Test'
        assert data['last_name'] == 'User'
        assert data['name'] == 'Test User'

    def test_to_dict_excludes_sensitive_data(self, sample_user):
        """to_dict does not include password hash."""
        sample_user.set_password('testpass')
        data = sample_user.to_dict()
        assert 'password_hash' not in data
        assert data['has_password'] is True


class TestMasterAccountModel:
    """Test MasterAccount model methods."""

    def test_set_password_hashes_password(self, session):
        """set_password creates password hash."""
        master = MasterAccount(username='test', name='Test')
        master.set_password('password')
        assert master.password_hash is not None
        assert master.password_hash != 'password'

    def test_check_password_validates_correct(self, session):
        """check_password returns True for correct password."""
        master = MasterAccount(username='test', name='Test')
        master.set_password('password')
        assert master.check_password('password') is True

    def test_check_password_rejects_wrong(self, session):
        """check_password returns False for wrong password."""
        master = MasterAccount(username='test', name='Test')
        master.set_password('password')
        assert master.check_password('wrongpass') is False

    def test_to_dict_includes_is_master_flag(self, session):
        """to_dict includes is_master=True flag."""
        master = MasterAccount(username='test', name='Test')
        master.set_password('pass')
        session.add(master)
        session.commit()

        data = master.to_dict()
        assert data['is_master'] is True
        assert data['is_admin'] is True
        assert data['username'] == 'test'

    def test_create_default_master_creates_account(self, session):
        """create_default_master creates default account if not exists."""
        # Note: DEFAULT_MASTER_USERNAME/PASSWORD are read at import time
        # and default to 'admin'/'changeme'
        master = MasterAccount.create_default_master(session)
        assert master is not None
        assert master.username == 'admin'
        assert master.check_password('changeme') is True

    def test_create_default_master_returns_existing(self, session):
        """create_default_master returns existing account if already created."""
        # Create the default 'admin' master account first
        master1 = MasterAccount(username='admin', name='Admin')
        master1.set_password('pass')
        session.add(master1)
        session.commit()

        # Calling create_default_master should return the existing account
        master2 = MasterAccount.create_default_master(session)
        assert master2.id == master1.id

    def test_create_default_master_skips_insecure_bootstrap_in_production(self, session, monkeypatch):
        """Production bootstrap requires an explicit non-default master password."""
        monkeypatch.delenv('TESTING', raising=False)
        monkeypatch.setenv('FLASK_ENV', 'production')
        monkeypatch.delenv('MASTER_PASSWORD', raising=False)

        master = MasterAccount.create_default_master(session)
        assert master is None
        assert MasterAccount.query.count() == 0


class TestStartUserSession:
    """auth.start_user_session is the single way to sign a user in."""

    @staticmethod
    def _expiry():
        return datetime.fromisoformat(flask_session['_expires_at'])

    def test_sets_user_id_and_expiry(self, app, sample_user):
        """A started session carries the user and a future, timezone-aware expiry."""
        from datetime import timezone
        from auth import start_user_session

        with app.test_request_context():
            start_user_session(sample_user)

            assert flask_session['user_id'] == sample_user.id
            assert flask_session.permanent is True
            expiry = self._expiry()
            assert expiry.tzinfo is not None
            remaining = expiry - datetime.now(timezone.utc)
            assert timedelta(hours=7, minutes=59) < remaining <= timedelta(hours=8)

    def test_admin_session_uses_admin_timeout(self, app, sample_user):
        """is_admin=True applies the (shorter) admin timeout."""
        from datetime import timezone
        from auth import start_user_session

        with app.test_request_context():
            start_user_session(sample_user, is_admin=True)

            remaining = self._expiry() - datetime.now(timezone.utc)
            assert timedelta(minutes=59) < remaining <= timedelta(hours=1)

    def test_honours_configured_user_timeout(self, app, session, sample_user):
        """The super-admin session timeout setting is respected."""
        from datetime import timezone
        from models import SystemConfig
        from auth import start_user_session

        SystemConfig.set(SystemConfig.KEY_USER_SESSION_TIMEOUT_HOURS, '2')
        session.commit()

        with app.test_request_context():
            start_user_session(sample_user)

            remaining = self._expiry() - datetime.now(timezone.utc)
            assert timedelta(hours=1, minutes=59) < remaining <= timedelta(hours=2)

    def test_none_is_admin_is_treated_as_regular_user(self, app, sample_user):
        """User.is_admin can be NULL on legacy rows; that must not raise."""
        from datetime import timezone
        from auth import start_user_session

        with app.test_request_context():
            start_user_session(sample_user, is_admin=None)

            remaining = self._expiry() - datetime.now(timezone.utc)
            assert remaining > timedelta(hours=7)

    def test_rejects_missing_user(self, app):
        """Starting a session for nobody is a programming error, not a login."""
        from auth import start_user_session

        with app.test_request_context():
            with pytest.raises(ValueError):
                start_user_session(None)
            assert 'user_id' not in flask_session
            assert '_expires_at' not in flask_session

    def test_complete_setup_and_login_sets_expiry(self, app, sample_user):
        """First-credential setup must leave a session that survives the next request."""
        with app.test_request_context():
            flask_session['setup_token'] = 'token'
            flask_session['setup_user_id'] = sample_user.id
            flask_session['setup_expires'] = 'whenever'

            complete_setup_and_login(sample_user)

            assert flask_session['user_id'] == sample_user.id
            assert '_expires_at' in flask_session
            assert 'setup_token' not in flask_session


class TestMarkSocialSignIn:
    """auth.mark_social_sign_in only relabels accounts with no local credential."""

    @staticmethod
    def _user(session, auth_type='local', password=None, passkey=False):
        user = User(email='social@example.com', sso_domain='example.com', auth_type=auth_type)
        if password:
            user.set_password(password)
        session.add(user)
        session.flush()
        if passkey:
            session.add(WebAuthnCredential(
                user_id=user.id, credential_id=b'cred-1', public_key=b'key', sign_count=0))
        session.commit()
        return user

    def test_marks_credential_less_local_user_as_sso(self, app, session):
        from auth import mark_social_sign_in
        user = self._user(session)

        assert mark_social_sign_in(user) is True
        assert user.auth_type == 'sso'

    def test_marks_user_with_empty_auth_type_as_sso(self, app, session):
        from auth import mark_social_sign_in
        user = self._user(session)

        # The column is NOT NULL today; older rows and in-flight objects can still be empty.
        with session.no_autoflush:
            user.auth_type = None
            assert mark_social_sign_in(user) is True
        assert user.auth_type == 'sso'

    def test_keeps_local_user_with_password(self, app, session):
        from auth import mark_social_sign_in
        user = self._user(session, password='Str0ngPassword')

        assert mark_social_sign_in(user) is False
        assert user.auth_type == 'local'

    def test_keeps_local_user_with_passkey(self, app, session):
        from auth import mark_social_sign_in
        user = self._user(session, passkey=True)

        assert mark_social_sign_in(user) is False
        assert user.auth_type == 'local'

    @pytest.mark.parametrize('auth_type', ['webauthn', 'sso', 'teams'])
    def test_never_changes_other_auth_types(self, app, session, auth_type):
        from auth import mark_social_sign_in
        user = self._user(session, auth_type=auth_type)

        assert mark_social_sign_in(user) is False
        assert user.auth_type == auth_type
