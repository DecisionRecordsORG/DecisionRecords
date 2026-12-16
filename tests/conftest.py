"""
Pytest fixtures for Architecture Decisions tests.
"""
import os
import sys
import pytest

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import db, User, Tenant, TenantMembership, TenantSettings, Space, DecisionSpace, \
    AuditLog, ArchitectureDecision, MaturityState, GlobalRole, VisibilityPolicy, \
    LoginHistory, log_login_attempt, EmailVerification, MasterAccount
from flask import Flask
from sqlalchemy.engine import make_url
import werkzeug.security
import models as _models_module


# Password hashing at test cost. Werkzeug's default (scrypt, N=2**15) takes
# about 75 ms a password on purpose; the master account the real app creates
# on start-up and the accounts the fixtures create made it some 40% of the
# suite's time. Tests hash with the same algorithm at a cost of N=2**10. The
# method is written into every hash ("scrypt:1024:8:1$..."), so
# check_password_hash verifies these hashes exactly as it verifies production
# ones; only the work factor differs. Production code is not touched: this
# replaces the default in the test process only, and a caller that names a
# method still gets that method.
TEST_PASSWORD_HASH_METHOD = 'scrypt:1024:8:1'
_production_generate_password_hash = werkzeug.security.generate_password_hash


def _test_cost_generate_password_hash(password, method=TEST_PASSWORD_HASH_METHOD, salt_length=16):
    return _production_generate_password_hash(password, method=method, salt_length=salt_length)


werkzeug.security.generate_password_hash = _test_cost_generate_password_hash
# models.py imported the name before this ran; app.py imports it when it hashes.
_models_module.generate_password_hash = _test_cost_generate_password_hash


def _worker_sqlite_file_url(url, worker):
    """``sqlite:///test.db`` -> ``sqlite:///test-gw0.db``; any other URL unchanged."""
    prefix = 'sqlite:///'
    if not worker or not url.startswith(prefix) or url == 'sqlite:///:memory:':
        return url
    stem, extension = os.path.splitext(url[len(prefix):])
    return f'{prefix}{stem}-{worker}{extension or ".db"}'


# CI sets DATABASE_URL to a SQLite file. A test that imports the real app
# without load_test_app() opens that file; run in parallel, every worker would
# open the same one. Each worker gets a file of its own instead.
if os.environ.get('PYTEST_XDIST_WORKER') and os.environ.get('DATABASE_URL'):
    os.environ['DATABASE_URL'] = _worker_sqlite_file_url(
        os.environ['DATABASE_URL'], os.environ['PYTEST_XDIST_WORKER'])


def fixture_database_url():
    """Database the ``app`` fixture creates and drops its schema in.

    In-memory SQLite by default. CI also runs the suite with TEST_DATABASE_URL
    pointing at a PostgreSQL service, because SQLite does not load the
    PostgreSQL driver, enforce foreign keys or check column types.

    Every test drops all tables afterwards, so a database whose name does not
    contain "test" is refused rather than emptied.

    Run in parallel (pytest-xdist), each worker process gets a database of its
    own, named after the requested one plus the worker id
    (``decisions_test_gw0``, ``decisions_test_gw1``...), so no two workers ever
    create or drop tables in the same database. A SQLite file gets a file per
    worker (``oauth_test-gw0.db``). In-memory SQLite is already private to each
    process.
    """
    url = os.environ.get('TEST_DATABASE_URL', '').strip()
    if not url:
        return 'sqlite:///:memory:'
    database_name = make_url(url).database or ''
    if 'test' not in database_name.lower():
        raise RuntimeError(
            'TEST_DATABASE_URL must name a database containing "test" '
            f'(got {database_name!r}): the test fixtures drop every table.'
        )
    worker = xdist_worker_id()
    if worker and url.startswith('sqlite'):
        # A SQLite file (tests/test_oauth_concurrency.py suggests one) gets a
        # file per worker; in-memory SQLite is left as it is.
        return _worker_sqlite_file_url(url, worker)
    if worker:
        return make_url(url).set(database=f'{database_name}_{worker}').render_as_string(hide_password=False)
    return url


def xdist_worker_id():
    """The pytest-xdist worker this process is ("gw0", "gw1"...), or None when not run in parallel."""
    worker = os.environ.get('PYTEST_XDIST_WORKER', '').strip()
    return worker or None


def _create_worker_database():
    """Create this worker's own PostgreSQL database if it does not exist yet.

    Connects to the requested database (which CI's service creates) only to
    issue CREATE DATABASE; no table is ever made or dropped in it while
    running in parallel.
    """
    requested = os.environ.get('TEST_DATABASE_URL', '').strip()
    target = fixture_database_url()
    if not requested or target == requested or requested.startswith('sqlite'):
        return
    from sqlalchemy import create_engine, text
    name = make_url(target).database
    engine = create_engine(requested, isolation_level='AUTOCOMMIT')
    try:
        with engine.connect() as connection:
            exists = connection.execute(
                text('SELECT 1 FROM pg_database WHERE datname = :name'), {'name': name}
            ).scalar()
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        engine.dispose()


def pytest_configure(config):
    config.addinivalue_line(
        'markers',
        'serial: measures wall-clock time, so CI runs it on its own after the parallel run '
        '(python -m pytest tests/ -m serial), not beside other tests competing for the CPU.',
    )
    config.addinivalue_line(
        'markers',
        'real_smtp: lets the test reach smtplib.SMTP/SMTP_SSL for real (see no_real_smtp in conftest.py).',
    )


@pytest.fixture(scope='session', autouse=True)
def worker_database():
    """Give each parallel worker its own PostgreSQL test database (see fixture_database_url)."""
    _create_worker_database()
    yield


@pytest.fixture
def app():
    """Create application for testing."""
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.config['SQLALCHEMY_DATABASE_URI'] = fixture_database_url()
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['SECRET_KEY'] = 'test-secret-key'

    db.init_app(app)

    with app.app_context():
        db.create_all()
        yield app
        drop_schema()


def drop_schema():
    """Drop every table of the current app's database, holding nothing while doing it.

    The session's connection is released first: on PostgreSQL an open
    transaction holds locks that make DROP TABLE wait forever. The engine's
    pool is emptied before and after, so no connection this test opened (in
    any thread) is left on the server. This protects the fixture from its own
    connections only. It does not make a second writer safe, and it does not
    retry: nothing else may be using the test database (see
    `no_retention_thread_outlives_a_test` below).
    """
    db.session.remove()
    db.engine.dispose()
    db.drop_all()
    db.session.remove()
    db.engine.dispose()


@pytest.fixture(autouse=True)
def no_retention_thread_outlives_a_test():
    """Fail the test that leaves a retention thread running.

    The thread checks the database a minute after it starts and then again
    and again. Left running, it queries the shared PostgreSQL test database
    while later tests create and drop their tables, and CI fails far from the
    test that caused it with a deadlock in some other test's teardown.
    """
    import retention
    yield
    alive = retention.scheduler_threads()
    if alive:
        retention.stop_scheduler()
        for thread in alive:
            thread.join(5)
        pytest.fail(f'{len(alive)} retention scheduler thread(s) were left running by this test')


class SmtpGuard:
    """What `no_real_smtp` saw: the smtplib constructors a test's code reached."""

    def __init__(self):
        self.attempts = []


@pytest.fixture(autouse=True)
def no_real_smtp(request, monkeypatch):
    """Fail the test whose code path opens a real SMTP connection.

    smtplib.SMTP and smtplib.SMTP_SSL are replaced for every test by a stand-in
    that refuses the connection (ConnectionRefusedError, so the code under test
    takes its usual failure path) and records the attempt; the test then fails
    at teardown, even if that code swallowed the error. A test that means to
    talk to "a mail server" replaces smtplib itself (a fake class, or
    unittest.mock.patch), which takes the place of this stand-in. The marker
    `real_smtp` turns the guard off for a test; no test uses it today.
    """
    import smtplib
    guard = SmtpGuard()
    if request.node.get_closest_marker('real_smtp'):
        yield guard
        return

    def refuse(name):
        def connect(*args, **kwargs):
            guard.attempts.append(name)
            raise ConnectionRefusedError(f'smtplib.{name} was called in a test: replace smtplib or '
                                         f'use the capture_emails helper (tests/email_capture.py)')
        return connect

    monkeypatch.setattr(smtplib, 'SMTP', refuse('SMTP'))
    monkeypatch.setattr(smtplib, 'SMTP_SSL', refuse('SMTP_SSL'))
    yield guard
    if guard.attempts:
        pytest.fail(f'this test opened {len(guard.attempts)} real SMTP connection(s) '
                    f'({", ".join(guard.attempts)}); no test may reach a mail server')


@pytest.fixture(autouse=True)
def decision_mailer(monkeypatch):
    """Replace the process-wide decision mailer with one that sends nothing.

    notifications.DECISION_MAILER sends on a thread that outlives the request
    (and the test). Every test gets its own DecisionMailer whose sender only
    records the batches (`decision_mailer.batches`, a list of (settings,
    messages)); it is stopped afterwards, so no idle thread is left. Tests of
    the real sending build their own DecisionMailer (tests/test_decision_email_batch.py).
    """
    import threading
    import notifications
    batches = []
    mailer = notifications.DecisionMailer(sender=lambda settings, messages: batches.append((settings, messages)))
    mailer.batches = batches
    before = {thread for thread in threading.enumerate() if thread.name == 'decision-email-sender'}
    monkeypatch.setattr(notifications, 'DECISION_MAILER', mailer)
    yield mailer
    assert mailer.stop(5), 'the test decision mailer did not stop'
    left = [thread for thread in threading.enumerate()
            if thread.name == 'decision-email-sender' and thread not in before and thread.is_alive()]
    if left:
        pytest.fail(f'{len(left)} decision email thread(s) were left running by this test: '
                    f'call stop() on every DecisionMailer a test creates')


def _real_app_database_uri():
    module = sys.modules.get('app')
    application = getattr(module, 'app', None)
    if application is None or not hasattr(application, 'config'):
        return None
    return str(application.config.get('SQLALCHEMY_DATABASE_URI') or '')


@pytest.fixture(autouse=True)
def real_app_is_left_on_an_in_memory_database():
    """Put the real app back on an in-memory database after a test that moved it to a file.

    Migration tests load app.py on a SQLite file holding an old schema (and set
    DATABASE_URL to it). Many tests later do `import app` and use that module
    as it is: left on the file, they ran against the old schema and failed with
    an OperationalError, depending on which tests ran before them.

    Only a test that CHANGED the app's database is undone. Where the app is on
    a file from the start (the PostgreSQL CI job sets DATABASE_URL to one),
    nothing is reloaded: reloading the app after every test made that job take
    more than twice as long.
    """
    before = _real_app_database_uri()
    yield
    after = _real_app_database_uri()
    if after is None or after == before:
        return
    if after.startswith('sqlite:///') and after != 'sqlite:///:memory:':
        from tests.app_test_utils import load_test_app
        load_test_app(secret_key='restored-after-a-file-database-' + 'x' * 16)


@pytest.fixture
def session(app):
    """Create database session for testing."""
    with app.app_context():
        yield db.session


@pytest.fixture
def sample_user(session):
    """Create a sample user."""
    user = User(
        email='test@example.com',
        sso_domain='example.com',
        auth_type='local',
        email_verified=True
    )
    user.set_name(first_name='Test', last_name='User')
    session.add(user)
    session.commit()
    return user


@pytest.fixture
def sample_tenant(session):
    """Create a sample tenant."""
    tenant = Tenant(
        domain='example.com',
        name='Example Corp',
        status='active',
        maturity_state=MaturityState.BOOTSTRAP
    )
    session.add(tenant)
    session.commit()
    return tenant


@pytest.fixture
def sample_tenant_with_settings(session, sample_tenant):
    """Create a tenant with settings."""
    settings = TenantSettings(
        tenant_id=sample_tenant.id,
        auth_method='local',
        allow_password=True,
        allow_passkey=True,
        allow_registration=True,
        require_approval=False,
        tenant_prefix='EXM'
    )
    session.add(settings)
    session.commit()
    return sample_tenant


@pytest.fixture
def sample_membership(session, sample_user, sample_tenant):
    """Create a sample membership."""
    membership = TenantMembership(
        user_id=sample_user.id,
        tenant_id=sample_tenant.id,
        global_role=GlobalRole.USER
    )
    session.add(membership)
    session.commit()
    return membership


@pytest.fixture
def admin_user(session, sample_tenant):
    """Create an admin user with membership."""
    user = User(
        email='admin@example.com',
        sso_domain='example.com',
        auth_type='local',
        email_verified=True
    )
    user.set_name(first_name='Admin', last_name='User')
    session.add(user)
    session.flush()

    membership = TenantMembership(
        user_id=user.id,
        tenant_id=sample_tenant.id,
        global_role=GlobalRole.ADMIN
    )
    session.add(membership)
    session.commit()
    return user


@pytest.fixture
def steward_user(session, sample_tenant):
    """Create a steward user with membership."""
    user = User(
        email='steward@example.com',
        sso_domain='example.com',
        auth_type='local',
        email_verified=True
    )
    user.set_name(first_name='Steward', last_name='User')
    session.add(user)
    session.flush()

    membership = TenantMembership(
        user_id=user.id,
        tenant_id=sample_tenant.id,
        global_role=GlobalRole.STEWARD
    )
    session.add(membership)
    session.commit()
    return user


@pytest.fixture
def sample_space(session, sample_tenant, sample_user):
    """Create a sample space."""
    space = Space(
        tenant_id=sample_tenant.id,
        name='Default Space',
        description='The default space',
        is_default=True,
        visibility_policy=VisibilityPolicy.TENANT_VISIBLE,
        created_by_id=sample_user.id
    )
    session.add(space)
    session.commit()
    return space


@pytest.fixture
def sample_decision(session, sample_tenant, sample_user):
    """Create a sample decision."""
    from models import ArchitectureDecision
    decision = ArchitectureDecision(
        title='Test Decision',
        context='Test context for the decision',
        decision='The decision text',
        status='proposed',
        consequences='Expected consequences',
        domain=sample_tenant.domain,
        tenant_id=sample_tenant.id,
        created_by_id=sample_user.id,
        decision_number=1
    )
    session.add(decision)
    session.commit()
    return decision


@pytest.fixture
def client(app):
    """Create test client for making HTTP requests."""
    return app.test_client()


@pytest.fixture
def authenticated_client(app, sample_user):
    """Create authenticated test client."""
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = sample_user.id
        sess['_csrf_token'] = 'test-csrf-token'
    client.environ_base['HTTP_X_CSRF_TOKEN'] = 'test-csrf-token'
    return client


@pytest.fixture
def admin_client(app, admin_user):
    """Create admin authenticated test client."""
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['user_id'] = admin_user.id
        sess['_csrf_token'] = 'test-csrf-token'
    client.environ_base['HTTP_X_CSRF_TOKEN'] = 'test-csrf-token'
    return client


@pytest.fixture
def sample_master(session):
    """Create a sample master account for testing."""
    master = MasterAccount(username='testadmin')
    master.set_password('testpassword')
    session.add(master)
    session.commit()
    return master


@pytest.fixture
def master_session(app, sample_master):
    """Create a logged-in master session for testing superadmin endpoints."""
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['master_id'] = sample_master.id
        sess['is_master'] = True
        sess['master_username'] = sample_master.username
        sess['_csrf_token'] = 'test-csrf-token'
    client.environ_base['HTTP_X_CSRF_TOKEN'] = 'test-csrf-token'
    return client
