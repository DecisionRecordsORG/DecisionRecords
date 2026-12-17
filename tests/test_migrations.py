"""
Regression tests for startup schema migrations.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from models import AuthConfig, TenantSettings, db
from tests.app_test_utils import load_test_app


LEGACY_MIGRATION_VERSIONS = (
    ("1.5.0", "Add governance model columns"),
    ("1.13.0", "Add AI, Slack, Teams feature columns"),
    ("1.14.0", "Add login history table"),
    ("1.14.1", "Add setup wizard support columns"),
    ("1.15.0", "Add decision comments table"),
    ("1.16.0", "Add decision relationships and tenant relationship settings"),
)


def _create_legacy_schema(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE schema_migrations (
            version TEXT PRIMARY KEY,
            description TEXT,
            applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE tenants (
            id INTEGER PRIMARY KEY,
            domain VARCHAR(255) NOT NULL UNIQUE,
            name VARCHAR(255),
            status VARCHAR(20) DEFAULT 'active',
            maturity_state VARCHAR(20) DEFAULT 'bootstrap'
        );

        CREATE TABLE tenant_settings (
            id INTEGER PRIMARY KEY,
            tenant_id INTEGER NOT NULL UNIQUE,
            auth_method VARCHAR(20) DEFAULT 'local',
            allow_password BOOLEAN DEFAULT 1,
            allow_passkey BOOLEAN DEFAULT 1,
            rp_name VARCHAR(255) DEFAULT 'Architecture Decisions',
            allow_registration BOOLEAN DEFAULT 1,
            require_approval BOOLEAN DEFAULT 0,
            tenant_prefix VARCHAR(3) UNIQUE,
            decision_relationship_pack_ids TEXT,
            decision_relationship_enabled_types TEXT,
            decision_relationship_custom_types TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE auth_configs (
            id INTEGER PRIMARY KEY,
            domain VARCHAR(255) NOT NULL UNIQUE,
            auth_method VARCHAR(20) NOT NULL DEFAULT 'local',
            allow_password BOOLEAN DEFAULT 1,
            allow_passkey BOOLEAN DEFAULT 1,
            allow_registration BOOLEAN DEFAULT 1,
            require_approval BOOLEAN DEFAULT 0,
            rp_name VARCHAR(255) NOT NULL DEFAULT 'Architecture Decisions',
            tenant_prefix VARCHAR(3) UNIQUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )

    cur.executemany(
        "INSERT INTO schema_migrations (version, description) VALUES (?, ?)",
        LEGACY_MIGRATION_VERSIONS,
    )
    cur.execute(
        "INSERT INTO tenants (id, domain, name, status, maturity_state) VALUES (?, ?, ?, ?, ?)",
        (1, "example.com", "Example Corp", "active", "bootstrap"),
    )
    cur.execute(
        """
        INSERT INTO tenant_settings (
            id, tenant_id, auth_method, allow_password, allow_passkey, rp_name,
            allow_registration, require_approval, tenant_prefix
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (1, 1, "local", 1, 1, "Architecture Decisions", 1, 0, "XMP"),
    )
    cur.execute(
        """
        INSERT INTO auth_configs (
            id, domain, auth_method, allow_password, allow_passkey,
            allow_registration, require_approval, rp_name, tenant_prefix
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (1, "example.com", "local", 1, 1, 1, 0, "Architecture Decisions", "XMP"),
    )

    conn.commit()
    conn.close()


def test_init_database_backfills_legacy_oauth_columns(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy-schema.db"
    _create_legacy_schema(db_path)

    app_module, test_app = load_test_app(
        secret_key="migration-regression-test",
        database_url=f"sqlite:///{db_path}",
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()

        tenant_settings = db.session.get(TenantSettings, 1)
        auth_config = db.session.get(AuthConfig, 1)

        assert tenant_settings is not None
        assert auth_config is not None
        assert tenant_settings.allow_slack_oidc is True
        assert tenant_settings.allow_google_oauth is True
        assert tenant_settings.allow_microsoft_oauth is True
        assert auth_config.allow_slack_oidc is True
        assert auth_config.allow_google_oauth is True
        assert auth_config.allow_microsoft_oauth is True

        migration_versions = {
            row[0]
            for row in db.session.execute(db.text("SELECT version FROM schema_migrations")).fetchall()
        }
        assert "1.16.1" in migration_versions


# ==================== Renamed display defaults (2.2.0) ====================

OLD_NAME = "Architecture Decisions"
NEW_NAME = "Decision Records"


def _load_legacy_app(tmp_path: Path):
    db_path = tmp_path / "legacy-schema.db"
    _create_legacy_schema(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute("INSERT INTO tenants (id, domain, name) VALUES (2, 'custom.test', 'Custom Corp')")
    conn.execute(
        "INSERT INTO tenant_settings (id, tenant_id, rp_name, tenant_prefix) VALUES (2, 2, 'Custom Corp Decisions', 'CST')"
    )
    conn.execute(
        "INSERT INTO auth_configs (id, domain, rp_name, tenant_prefix) VALUES (2, 'custom.test', 'Custom Corp Decisions', 'CST')"
    )
    conn.commit()
    conn.close()
    return load_test_app(secret_key="migration-display-defaults", database_url=f"sqlite:///{db_path}")


def test_startup_renames_only_values_still_on_the_old_default(tmp_path: Path) -> None:
    app_module, test_app = _load_legacy_app(tmp_path)

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()

        assert db.session.get(AuthConfig, 1).rp_name == NEW_NAME
        assert db.session.get(TenantSettings, 1).rp_name == NEW_NAME
        assert db.session.get(AuthConfig, 2).rp_name == "Custom Corp Decisions"
        assert db.session.get(TenantSettings, 2).rp_name == "Custom Corp Decisions"
        # Identifiers are not display text and are left alone
        assert db.session.get(AuthConfig, 1).tenant_prefix == "XMP"
        assert db.session.get(AuthConfig, 1).domain == "example.com"

        versions = {
            row[0]
            for row in db.session.execute(db.text("SELECT version FROM schema_migrations")).fetchall()
        }
        assert "2.2.0" in versions


def test_display_default_rename_covers_email_and_spaces_and_is_idempotent(tmp_path: Path) -> None:
    from migrations import migrate_2_2_0
    from models import EmailConfig, Space

    app_module, test_app = _load_legacy_app(tmp_path)

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()

        def email(domain, from_name):
            return EmailConfig(
                domain=domain, smtp_server="smtp.example.test", smtp_port=587, smtp_username="u",
                smtp_password="p", from_email="noreply@example.test", from_name=from_name)

        db.session.add_all([
            email("system", OLD_NAME),
            email("custom.test", "Custom Corp"),
            Space(tenant_id=1, name="General", is_default=True,
                  description="Default space for all architecture decisions"),
            Space(tenant_id=2, name="General", is_default=True, description="Everything we decide"),
        ])
        db.session.get(AuthConfig, 2).rp_name = OLD_NAME
        db.session.commit()

        assert migrate_2_2_0(db) == 3
        db.session.expire_all()

        assert EmailConfig.query.filter_by(domain="system").one().from_name == NEW_NAME
        assert EmailConfig.query.filter_by(domain="custom.test").one().from_name == "Custom Corp"
        assert db.session.get(AuthConfig, 2).rp_name == NEW_NAME
        assert Space.query.filter_by(tenant_id=1).one().description == "Default space for all decisions"
        assert Space.query.filter_by(tenant_id=2).one().description == "Everything we decide"

        assert migrate_2_2_0(db) == 0


def test_new_rows_default_to_decision_records(tmp_path: Path) -> None:
    from models import EmailConfig

    app_module, test_app = load_test_app(secret_key="migration-new-row-defaults")

    with test_app.app_context():
        db.create_all()
        try:
            auth_config = AuthConfig(domain="fresh.test")
            email_config = EmailConfig(
                domain="fresh.test", smtp_server="smtp.example.test", smtp_port=587,
                smtp_username="u", smtp_password="p", from_email="noreply@example.test")
            db.session.add_all([auth_config, email_config])
            db.session.commit()

            assert auth_config.rp_name == NEW_NAME
            assert email_config.from_name == NEW_NAME
        finally:
            db.session.remove()
            db.drop_all()
            app_module._db_initialized = False


# ==================== Inquiries and team profile (2.3.0) ====================

TEAM_PROFILE_COLUMNS = {
    "team_focus", "team_size", "team_profile_answered_at", "team_profile_answered_by_id",
}


def _sqlite_columns(db_path: Path, table: str) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    finally:
        conn.close()


def _sqlite_tables(db_path: Path) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    finally:
        conn.close()


def test_startup_adds_inquiries_and_team_profile_to_an_existing_database(tmp_path: Path) -> None:
    from models import Inquiry, Tenant

    db_path = tmp_path / "legacy-schema.db"
    _create_legacy_schema(db_path)
    assert "inquiries" not in _sqlite_tables(db_path)
    assert not TEAM_PROFILE_COLUMNS & _sqlite_columns(db_path, "tenants")

    app_module, test_app = load_test_app(
        secret_key="migration-inquiries", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()

        assert TEAM_PROFILE_COLUMNS <= _sqlite_columns(db_path, "tenants")
        assert {column.name for column in Inquiry.__table__.columns} <= _sqlite_columns(db_path, "inquiries")

        # The existing tenant is untouched and has no answers yet. (The legacy
        # fixture's tenants table is a minimal one, so it is read through the
        # new columns only, not the whole model.)
        team_profile = db.session.query(
            Tenant.domain, Tenant.name, Tenant.team_focus, Tenant.team_size,
            Tenant.team_profile_answered_at, Tenant.team_profile_answered_by_id,
        ).filter(Tenant.id == 1).one()
        assert tuple(team_profile) == ("example.com", "Example Corp", None, None, None, None)

        # Both are usable through the models straight away
        Tenant.query.filter(Tenant.id == 1).update(
            {"team_focus": "Hiring", "team_size": "6-25"}, synchronize_session=False
        )
        db.session.add(Inquiry(source="contact", name="Ada", email="ada@example.org", message="Hello"))
        db.session.commit()
        db.session.expire_all()
        assert db.session.query(Tenant.team_size).filter(Tenant.id == 1).scalar() == "6-25"
        stored = Inquiry.query.one()
        assert stored.email_sent is False and stored.handled is False and stored.created_at is not None

        versions = {
            row[0]
            for row in db.session.execute(db.text("SELECT version FROM schema_migrations")).fetchall()
        }
        assert "2.3.0" in versions

        db.session.remove()
        app_module._db_initialized = False


def test_starting_twice_changes_nothing_the_second_time(tmp_path: Path) -> None:
    from migrations import migrate_2_3_0, run_migrations
    from models import Inquiry

    db_path = tmp_path / "legacy-schema.db"
    _create_legacy_schema(db_path)
    app_module, test_app = load_test_app(
        secret_key="migration-inquiries-twice", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()
        db.session.add(Inquiry(source="feedback", email="ada@example.org", message="Kept"))
        db.session.commit()
        columns_before = _sqlite_columns(db_path, "tenants")

        app_module._db_initialized = False
        app_module.init_database()

        assert run_migrations(db) == 0
        assert migrate_2_3_0(db) == 0
        assert _sqlite_columns(db_path, "tenants") == columns_before
        assert Inquiry.query.one().message == "Kept"

        db.session.remove()
        app_module._db_initialized = False


def test_migration_creates_the_inquiries_table_itself_when_it_is_missing(tmp_path: Path) -> None:
    """Without db.create_all(): the migration's own SQL must match the model."""
    from migrations import migrate_2_3_0
    from models import Inquiry

    db_path = tmp_path / "legacy-schema.db"
    _create_legacy_schema(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255) NOT NULL)")
    conn.commit()
    conn.close()

    app_module, test_app = load_test_app(
        secret_key="migration-inquiries-raw", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        assert "inquiries" not in _sqlite_tables(db_path)

        # 1 table + 4 tenant columns
        assert migrate_2_3_0(db) == 5

        model_columns = {column.name for column in Inquiry.__table__.columns}
        assert _sqlite_columns(db_path, "inquiries") == model_columns
        assert TEAM_PROFILE_COLUMNS <= _sqlite_columns(db_path, "tenants")

        conn = sqlite3.connect(db_path)
        indexes = {row[1] for row in conn.execute("PRAGMA index_list(inquiries)").fetchall()}
        conn.execute(
            "INSERT INTO inquiries (source, email) VALUES ('contact', 'ada@example.org')"
        )
        conn.commit()
        row = conn.execute("SELECT email_sent, handled, created_at FROM inquiries").fetchone()
        conn.close()
        assert {f"ix_inquiries_{name}" for name in ("source", "email", "user_id", "created_at", "handled")} <= indexes
        # Defaults come from the table itself, not only from the model
        assert row[0] in (0, False) and row[1] in (0, False) and row[2] is not None

        assert migrate_2_3_0(db) == 0
        db.session.remove()
        app_module._db_initialized = False


def test_fresh_database_initialises_with_inquiries_and_team_profile(tmp_path: Path) -> None:
    from migrations import migrate_2_3_0
    from models import Inquiry, Tenant

    db_path = tmp_path / "fresh.db"
    app_module, test_app = load_test_app(
        secret_key="migration-inquiries-fresh", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()

        assert "inquiries" in _sqlite_tables(db_path)
        assert TEAM_PROFILE_COLUMNS <= _sqlite_columns(db_path, "tenants")
        assert migrate_2_3_0(db) == 0

        db.session.add(Tenant(domain="fresh.test", name="Fresh", team_focus="Hiring", team_size="1-5"))
        db.session.add(Inquiry(source="sponsorship", organisation="Fresh", email="a@fresh.test"))
        db.session.commit()
        assert Tenant.query.filter_by(domain="fresh.test").one().team_size == "1-5"

        versions = {
            row[0]
            for row in db.session.execute(db.text("SELECT version FROM schema_migrations")).fetchall()
        }
        assert "2.3.0" in versions

        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


class _RecordingConnection:
    """Stands in for a PostgreSQL connection: records SQL, answers the existence checks."""

    def __init__(self, statements):
        self.statements = statements

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append(sql)
        params = params or {}

        class Result:
            def __init__(self, row):
                self._row = row

            def fetchone(self):
                return self._row

            def fetchall(self):
                return [self._row] if self._row else []

        if "information_schema.tables" in sql:
            created = any("CREATE TABLE inquiries" in s for s in self.statements)
            exists = params.get("name") in ("tenants", "users") or (params.get("name") == "inquiries" and created)
            return Result(("x",) if exists else None)
        if "information_schema.columns" in sql:
            return Result(None)  # no column exists yet
        return Result(None)

    def commit(self):
        pass


def test_migration_sql_for_postgresql_uses_no_sqlite_only_syntax() -> None:
    """No PostgreSQL server here: check the statements the migration would send to one."""
    from types import SimpleNamespace

    import migrations
    from migrations import migrate_2_3_0

    statements: list[str] = []
    fake_db = SimpleNamespace(
        engine=SimpleNamespace(
            dialect=SimpleNamespace(name="postgresql"),
            connect=lambda: _RecordingConnection(statements),
        ),
        text=lambda sql: sql,
    )

    changes = migrate_2_3_0(fake_db)

    assert changes == 5
    ddl = "\n".join(s for s in statements if "information_schema" not in s)
    assert "CREATE TABLE inquiries" in ddl
    assert "id SERIAL PRIMARY KEY" in ddl
    for sqlite_only in ("AUTOINCREMENT", "PRAGMA", "sqlite_master", "DATETIME"):
        assert sqlite_only not in ddl
    for column in sorted(TEAM_PROFILE_COLUMNS):
        assert f"ALTER TABLE tenants ADD COLUMN {column} " in ddl
    assert "team_profile_answered_by_id INTEGER REFERENCES users(id) ON DELETE SET NULL" in ddl
    assert migrations.get_db_type(fake_db) == "postgresql"


# ==================== Retention run history (2.4.0) ====================

RETENTION_TABLES = {"retention_runs", "retention_erasures"}


def test_startup_adds_retention_tables_to_an_existing_database(tmp_path: Path) -> None:
    from migrations import migrate_2_4_0, run_migrations
    from models import RetentionRun

    db_path = tmp_path / "legacy-schema.db"
    _create_legacy_schema(db_path)
    assert not RETENTION_TABLES & _sqlite_tables(db_path)
    app_module, test_app = load_test_app(
        secret_key="migration-retention-legacy", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()

        assert RETENTION_TABLES <= _sqlite_tables(db_path)
        versions = {
            row[0]
            for row in db.session.execute(db.text("SELECT version FROM schema_migrations")).fetchall()
        }
        assert "2.4.0" in versions

        db.session.add(RetentionRun(trigger="automatic", claim_key="auto:2026-01-01"))
        db.session.commit()

        # Starting again changes nothing and keeps the row
        app_module._db_initialized = False
        app_module.init_database()
        assert run_migrations(db) == 0
        assert migrate_2_4_0(db) == 0
        assert RetentionRun.query.one().claim_key == "auto:2026-01-01"

        db.session.remove()
        app_module._db_initialized = False


def test_fresh_database_initialises_with_retention_tables(tmp_path: Path) -> None:
    from migrations import migrate_2_4_0

    db_path = tmp_path / "fresh.db"
    app_module, test_app = load_test_app(
        secret_key="migration-retention-fresh", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()

        assert RETENTION_TABLES <= _sqlite_tables(db_path)
        assert migrate_2_4_0(db) == 0

        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


def test_retention_migration_creates_the_tables_itself_with_the_unique_claim_key(app) -> None:
    """Without db.create_all(), on the fixture database (PostgreSQL in CI)."""
    import pytest
    from sqlalchemy.exc import IntegrityError
    from migrations import migrate_2_4_0, table_exists
    from models import RetentionErasure, RetentionRun

    db.session.remove()
    RetentionErasure.__table__.drop(bind=db.engine)
    RetentionRun.__table__.drop(bind=db.engine)
    assert not table_exists(db, "retention_runs") and not table_exists(db, "retention_erasures")

    assert migrate_2_4_0(db) == 2
    assert table_exists(db, "retention_runs") and table_exists(db, "retention_erasures")
    assert migrate_2_4_0(db) == 0

    db.session.add(RetentionRun(trigger="automatic", claim_key="auto:2026-01-01"))
    db.session.add(RetentionRun(trigger="cron"))
    db.session.add(RetentionRun(trigger="super_admin"))
    db.session.add(RetentionErasure(category="tenants", entity_type="tenant", entity_id=1, counts={"users": 2}))
    db.session.commit()
    assert RetentionErasure.query.one().counts == {"users": 2}

    db.session.add(RetentionRun(trigger="automatic", claim_key="auto:2026-01-01"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


# ==================== Decision templates, industry and decision type (2.6.0) ====================

DECISION_TEMPLATE_COLUMNS = {
    "tenants": {"industry"},
    "tenant_settings": {"decision_template_id", "decision_template_notice_dismissed_at"},
    "architecture_decisions": {"decision_type"},
    "decision_history": {"decision_type"},
}


def _add_legacy_decisions(db_path: Path) -> None:
    """Decisions and their history as an existing database has them: without a type column."""
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE architecture_decisions (
            id INTEGER PRIMARY KEY,
            title VARCHAR(255) NOT NULL,
            context TEXT NOT NULL,
            decision TEXT NOT NULL,
            status VARCHAR(50) NOT NULL DEFAULT 'proposed',
            consequences TEXT NOT NULL,
            decision_number INTEGER,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            domain VARCHAR(255) NOT NULL,
            tenant_id INTEGER
        );
        CREATE TABLE decision_history (
            id INTEGER PRIMARY KEY,
            decision_id INTEGER NOT NULL,
            title VARCHAR(255) NOT NULL,
            context TEXT NOT NULL,
            decision_text TEXT NOT NULL,
            status VARCHAR(50) NOT NULL,
            consequences TEXT NOT NULL,
            changed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            change_reason VARCHAR(500),
            changed_by_id INTEGER
        );
        INSERT INTO architecture_decisions
            (id, title, context, decision, status, consequences, decision_number, updated_at, domain, tenant_id)
        VALUES (1, 'Use PostgreSQL', 'We need a database', 'PostgreSQL', 'accepted', 'One more service',
                1, '2025-03-04 05:06:07', 'example.com', 1);
        INSERT INTO decision_history (id, decision_id, title, context, decision_text, status, consequences)
        VALUES (1, 1, 'Use a database', 'Old context', 'Old decision', 'proposed', 'Old consequences');
        """
    )
    conn.commit()
    conn.close()


def _decision_row(db_path: Path) -> tuple:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT title, context, decision, status, consequences, updated_at FROM architecture_decisions WHERE id = 1"
        ).fetchone()
    finally:
        conn.close()


def test_startup_adds_decision_template_columns_and_leaves_existing_rows_alone(tmp_path: Path) -> None:
    from models import ArchitectureDecision, DecisionHistory, Tenant

    db_path = tmp_path / "legacy-schema.db"
    _create_legacy_schema(db_path)
    _add_legacy_decisions(db_path)
    for table, columns in DECISION_TEMPLATE_COLUMNS.items():
        assert not columns & _sqlite_columns(db_path, table), table
    before = _decision_row(db_path)

    app_module, test_app = load_test_app(
        secret_key="migration-decision-templates", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()

        for table, columns in DECISION_TEMPLATE_COLUMNS.items():
            assert columns <= _sqlite_columns(db_path, table), table

        # Nothing existing was read into a new value or rewritten
        assert _decision_row(db_path) == before
        assert db.session.query(ArchitectureDecision.decision_type).filter_by(id=1).scalar() is None
        assert db.session.query(DecisionHistory.decision_type).filter_by(id=1).scalar() is None
        assert db.session.query(Tenant.industry).filter(Tenant.id == 1).scalar() is None
        settings = db.session.query(
            TenantSettings.decision_template_id, TenantSettings.decision_template_notice_dismissed_at
        ).filter(TenantSettings.tenant_id == 1).one()
        assert tuple(settings) == (None, None)

        # The columns are usable through the models straight away
        ArchitectureDecision.query.filter_by(id=1).update({"decision_type": "Policy"}, synchronize_session=False)
        TenantSettings.query.filter_by(tenant_id=1).update(
            {"decision_template_id": "governance"}, synchronize_session=False)
        Tenant.query.filter(Tenant.id == 1).update({"industry": "P"}, synchronize_session=False)
        db.session.commit()
        db.session.expire_all()
        assert db.session.query(ArchitectureDecision.decision_type).filter_by(id=1).scalar() == "Policy"
        assert db.session.query(Tenant.industry).filter(Tenant.id == 1).scalar() == "P"

        versions = {
            row[0]
            for row in db.session.execute(db.text("SELECT version FROM schema_migrations")).fetchall()
        }
        assert "2.6.0" in versions

        db.session.remove()
        app_module._db_initialized = False


def test_decision_template_migration_changes_nothing_the_second_time(tmp_path: Path) -> None:
    from migrations import migrate_2_6_0, run_migrations

    db_path = tmp_path / "legacy-schema.db"
    _create_legacy_schema(db_path)
    _add_legacy_decisions(db_path)
    app_module, test_app = load_test_app(
        secret_key="migration-decision-templates-twice", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()
        db.session.execute(db.text("UPDATE architecture_decisions SET decision_type = 'Policy' WHERE id = 1"))
        db.session.commit()
        columns_before = {table: _sqlite_columns(db_path, table) for table in DECISION_TEMPLATE_COLUMNS}

        app_module._db_initialized = False
        app_module.init_database()

        assert run_migrations(db) == 0
        assert migrate_2_6_0(db) == 0
        assert {table: _sqlite_columns(db_path, table) for table in DECISION_TEMPLATE_COLUMNS} == columns_before
        kept = db.session.execute(db.text("SELECT decision_type FROM architecture_decisions WHERE id = 1")).scalar()
        assert kept == "Policy"

        db.session.remove()
        app_module._db_initialized = False


def test_decision_template_migration_skips_tables_that_do_not_exist() -> None:
    """A database without the decision tables yet: only the tables that exist are altered."""
    from types import SimpleNamespace

    from migrations import migrate_2_6_0

    statements: list[str] = []
    fake_db = SimpleNamespace(
        engine=SimpleNamespace(
            dialect=SimpleNamespace(name="postgresql"),
            # _RecordingConnection reports only tenants and users as existing
            connect=lambda: _RecordingConnection(statements),
        ),
        text=lambda sql: sql,
    )

    assert migrate_2_6_0(fake_db) == 1
    ddl = [s for s in statements if "information_schema" not in s]
    assert ddl == ["ALTER TABLE tenants ADD COLUMN industry VARCHAR(8)"]


def test_decision_template_migration_sql_for_postgresql() -> None:
    """No PostgreSQL server here: check the statements the migration would send to one."""
    from types import SimpleNamespace

    from migrations import migrate_2_6_0

    statements: list[str] = []

    class EveryTableExists(_RecordingConnection):
        def execute(self, statement, params=None):
            if "information_schema.tables" in str(statement):
                self.statements.append(str(statement))
                return SimpleNamespace(fetchone=lambda: ("x",))
            return super().execute(statement, params)

    fake_db = SimpleNamespace(
        engine=SimpleNamespace(
            dialect=SimpleNamespace(name="postgresql"),
            connect=lambda: EveryTableExists(statements),
        ),
        text=lambda sql: sql,
    )

    assert migrate_2_6_0(fake_db) == 5
    ddl = [s for s in statements if "information_schema" not in s]
    assert ddl == [
        "ALTER TABLE tenants ADD COLUMN industry VARCHAR(8)",
        "ALTER TABLE tenant_settings ADD COLUMN decision_template_id VARCHAR(64)",
        "ALTER TABLE tenant_settings ADD COLUMN decision_template_notice_dismissed_at TIMESTAMP",
        "ALTER TABLE architecture_decisions ADD COLUMN decision_type VARCHAR(100)",
        "ALTER TABLE decision_history ADD COLUMN decision_type VARCHAR(100)",
    ]
    for sqlite_only in ("AUTOINCREMENT", "PRAGMA", "sqlite_master", "DATETIME"):
        assert sqlite_only not in "\n".join(ddl)


def test_decision_template_migration_on_the_fixture_database(app) -> None:
    """On the fixture database (PostgreSQL in CI): a fresh one has the columns from the
    models, and the migration's own ALTER TABLE statements put them back when they are missing."""
    from migrations import column_exists, migrate_2_6_0
    from models import ArchitectureDecision, Tenant

    present = [(table, column) for table, columns in DECISION_TEMPLATE_COLUMNS.items() for column in sorted(columns)]
    assert all(column_exists(db, table, column) for table, column in present)
    assert migrate_2_6_0(db) == 0

    db.session.remove()
    with db.engine.connect() as conn:
        for table, column in present:
            conn.execute(db.text(f"ALTER TABLE {table} DROP COLUMN {column}"))
        conn.commit()
    assert not any(column_exists(db, table, column) for table, column in present)

    assert migrate_2_6_0(db) == 5
    assert all(column_exists(db, table, column) for table, column in present)
    assert migrate_2_6_0(db) == 0

    tenant = Tenant(domain="fixture.test", name="Fixture", industry="K")
    db.session.add(tenant)
    db.session.flush()
    db.session.add(TenantSettings(tenant_id=tenant.id, decision_template_id="software"))
    db.session.add(ArchitectureDecision(
        title="Typed", context="c", decision="d", consequences="q", domain="fixture.test",
        tenant_id=tenant.id, decision_type="Architecture"))
    db.session.commit()
    db.session.expire_all()
    assert ArchitectureDecision.query.one().decision_type == "Architecture"
    assert TenantSettings.query.one().decision_template_id == "software"


# ==================== OAuth tables for the MCP server (2.7.0) ====================

OAUTH_TABLES = {"oauth_clients", "oauth_grants", "oauth_authorization_requests", "oauth_tokens"}


def test_startup_adds_oauth_tables_to_an_existing_database(tmp_path: Path) -> None:
    from migrations import migrate_2_7_0, run_migrations
    from models import OAuthClient

    db_path = tmp_path / "legacy-schema.db"
    _create_legacy_schema(db_path)
    assert not OAUTH_TABLES & _sqlite_tables(db_path)
    app_module, test_app = load_test_app(
        secret_key="migration-oauth-legacy", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()

        assert OAUTH_TABLES <= _sqlite_tables(db_path)
        versions = {
            row[0]
            for row in db.session.execute(db.text("SELECT version FROM schema_migrations")).fetchall()
        }
        assert "2.7.0" in versions

        db.session.add(OAuthClient(client_id="https://client.example/client.json", client_name="Client",
                                   redirect_uris=["https://client.example/callback"]))
        db.session.commit()

        # Starting again changes nothing and keeps the row
        app_module._db_initialized = False
        app_module.init_database()
        assert run_migrations(db) == 0
        assert migrate_2_7_0(db) == 0
        assert OAuthClient.query.one().redirect_uris == ["https://client.example/callback"]

        db.session.remove()
        app_module._db_initialized = False


def test_fresh_database_initialises_with_oauth_tables(tmp_path: Path) -> None:
    from migrations import migrate_2_7_0

    db_path = tmp_path / "fresh.db"
    app_module, test_app = load_test_app(
        secret_key="migration-oauth-fresh", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()

        assert OAUTH_TABLES <= _sqlite_tables(db_path)
        assert migrate_2_7_0(db) == 0

        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


def test_oauth_migration_creates_the_tables_itself_with_their_constraints(app) -> None:
    """Without db.create_all(), on the fixture database (PostgreSQL in CI)."""
    from datetime import datetime, timedelta
    import pytest
    from sqlalchemy.exc import IntegrityError
    from migrations import migrate_2_7_0, table_exists
    from models import OAuthAuthorizationRequest, OAuthClient, OAuthGrant, OAuthToken, Tenant, User

    db.session.remove()
    for model in (OAuthToken, OAuthAuthorizationRequest, OAuthGrant, OAuthClient):
        model.__table__.drop(bind=db.engine)
    assert not any(table_exists(db, name) for name in OAUTH_TABLES)

    assert migrate_2_7_0(db) == 4
    assert all(table_exists(db, name) for name in OAUTH_TABLES)
    assert migrate_2_7_0(db) == 0

    # A partly created set is completed, not skipped
    db.session.remove()
    OAuthToken.__table__.drop(bind=db.engine)
    assert migrate_2_7_0(db) == 1
    assert migrate_2_7_0(db) == 0

    now = datetime(2026, 11, 25, 12, 0, 0)
    tenant = Tenant(domain="fixture.test", name="Fixture")
    user = User(email="person@fixture.test", sso_domain="fixture.test", auth_type="local")
    client = OAuthClient(client_id="https://client.example/client.json", client_name="Client",
                         redirect_uris=["https://client.example/callback", "http://localhost/callback"])
    db.session.add_all([tenant, user, client])
    db.session.flush()
    grant = OAuthGrant(public_id="grant-1", user_id=user.id, tenant_id=tenant.id, oauth_client_id=client.id,
                       resource="https://decisions.example/api/mcp", scopes=["decisions:read"],
                       expires_at=now + timedelta(days=180))
    db.session.add(grant)
    db.session.flush()
    first = OAuthToken(grant_id=grant.id, kind=OAuthToken.KIND_REFRESH, token_hash="a" * 64,
                       expires_at=now + timedelta(days=30))
    db.session.add(first)
    db.session.flush()
    db.session.add(OAuthToken(grant_id=grant.id, kind=OAuthToken.KIND_ACCESS, token_hash="b" * 64,
                              parent_id=first.id, expires_at=now + timedelta(hours=1)))
    db.session.add(OAuthAuthorizationRequest(
        public_id="request-1", client_identifier=client.client_id, oauth_client_id=client.id,
        redirect_uri="https://client.example/callback", requested_scopes=["decisions:read"],
        state="x" * 2000, code_challenge="c" * 43, resource=grant.resource,
        expires_at=now + timedelta(minutes=10), code_hash="d" * 64, grant_id=grant.id))
    db.session.commit()
    db.session.expire_all()

    assert OAuthClient.query.one().redirect_uris == ["https://client.example/callback", "http://localhost/callback"]
    assert OAuthGrant.query.one().scopes == ["decisions:read"]
    assert OAuthGrant.query.one().expires_at == now + timedelta(days=180)
    assert len(OAuthAuthorizationRequest.query.one().state) == 2000
    assert OAuthGrant.query.one().tokens.count() == 2

    # Token hashes, code hashes and client ids are unique
    duplicates = [
        OAuthToken(grant_id=grant.id, kind=OAuthToken.KIND_ACCESS, token_hash="a" * 64,
                   expires_at=now + timedelta(hours=1)),
        OAuthClient(client_id="https://client.example/client.json", client_name="Again", redirect_uris=[]),
        OAuthAuthorizationRequest(
            public_id="request-2", client_identifier=client.client_id,
            redirect_uri="https://client.example/callback", code_challenge="c" * 43,
            resource=grant.resource, expires_at=now, code_hash="d" * 64),
        OAuthGrant(public_id="grant-1", user_id=user.id, tenant_id=tenant.id, oauth_client_id=client.id,
                   resource=grant.resource, expires_at=now),
    ]
    for duplicate in duplicates:
        db.session.add(duplicate)
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


# ==================== oauth_tokens.withdrawn_at and repeat_answered_at (2.8.0) ====================

OAUTH_REUSE_COLUMNS = ("withdrawn_at", "repeat_answered_at")

def test_startup_adds_the_withdrawn_column_to_a_database_that_has_the_2_7_0_tables(tmp_path: Path) -> None:
    from migrations import column_exists, migrate_2_8_0, run_migrations

    db_path = tmp_path / "fresh.db"
    app_module, test_app = load_test_app(
        secret_key="migration-oauth-withdrawn", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()
        assert all(column_exists(db, "oauth_tokens", name) for name in OAUTH_REUSE_COLUMNS)

        # As 2.7.0 left it: the table without the columns, and 2.8.0 not recorded
        db.session.remove()
        with db.engine.connect() as conn:
            for name in OAUTH_REUSE_COLUMNS:
                conn.execute(db.text(f"ALTER TABLE oauth_tokens DROP COLUMN {name}"))
            conn.execute(db.text("DELETE FROM schema_migrations WHERE version = '2.8.0'"))
            conn.commit()
        assert not any(column_exists(db, "oauth_tokens", name) for name in OAUTH_REUSE_COLUMNS)

        app_module._db_initialized = False
        app_module.init_database()

        assert all(column_exists(db, "oauth_tokens", name) for name in OAUTH_REUSE_COLUMNS)
        versions = {
            row[0]
            for row in db.session.execute(db.text("SELECT version FROM schema_migrations")).fetchall()
        }
        assert "2.8.0" in versions
        assert run_migrations(db) == 0
        assert migrate_2_8_0(db) == 0

        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


def test_withdrawn_column_migration_on_the_fixture_database(app) -> None:
    """On the fixture database (PostgreSQL in CI): add, add again, and use the column."""
    from datetime import datetime, timedelta
    from migrations import column_exists, migrate_2_8_0
    from models import OAuthClient, OAuthGrant, OAuthToken, Tenant, User

    assert all(column_exists(db, "oauth_tokens", name) for name in OAUTH_REUSE_COLUMNS)
    assert migrate_2_8_0(db) == 0

    db.session.remove()
    with db.engine.connect() as conn:
        for name in OAUTH_REUSE_COLUMNS:
            conn.execute(db.text(f"ALTER TABLE oauth_tokens DROP COLUMN {name}"))
        conn.commit()
    assert not any(column_exists(db, "oauth_tokens", name) for name in OAUTH_REUSE_COLUMNS)

    assert migrate_2_8_0(db) == 2
    assert all(column_exists(db, "oauth_tokens", name) for name in OAUTH_REUSE_COLUMNS)
    assert migrate_2_8_0(db) == 0

    # One of the two already there: only the other is added
    db.session.remove()
    with db.engine.connect() as conn:
        conn.execute(db.text("ALTER TABLE oauth_tokens DROP COLUMN repeat_answered_at"))
        conn.commit()
    assert migrate_2_8_0(db) == 1

    now = datetime(2026, 11, 25, 12, 0, 0)
    tenant = Tenant(domain="fixture.test", name="Fixture")
    user = User(email="person@fixture.test", sso_domain="fixture.test", auth_type="local")
    client = OAuthClient(client_id="https://client.example/client.json", client_name="Client", redirect_uris=[])
    db.session.add_all([tenant, user, client])
    db.session.flush()
    grant = OAuthGrant(public_id="grant-1", user_id=user.id, tenant_id=tenant.id, oauth_client_id=client.id,
                       resource="https://decisions.example/api/mcp", expires_at=now + timedelta(days=180))
    db.session.add(grant)
    db.session.flush()
    db.session.add(OAuthToken(grant_id=grant.id, kind=OAuthToken.KIND_ACCESS, token_hash="a" * 64,
                              expires_at=now + timedelta(hours=1), withdrawn_at=now, repeat_answered_at=now))
    db.session.commit()
    db.session.expire_all()
    assert OAuthToken.query.one().withdrawn_at == now
    assert OAuthToken.query.one().repeat_answered_at == now


def test_withdrawn_column_migration_does_nothing_without_the_table() -> None:
    from unittest.mock import MagicMock, patch
    from migrations import migrate_2_8_0

    with patch("migrations.table_exists", return_value=False), patch("migrations.add_column") as add_column:
        assert migrate_2_8_0(MagicMock()) == 0
    add_column.assert_not_called()


# ==================== users.welcome_email_sent_at (2.11.0) ====================

def _insert_raw_user(email: str) -> None:
    """An account as an older version wrote it: no welcome_email_sent_at column."""
    with db.engine.connect() as conn:
        conn.execute(db.text(
            "INSERT INTO users (email, sso_domain, auth_type, is_admin, email_verified, created_at) "
            "VALUES (:email, :domain, 'local', :false, :true, :now)"
        ), {"email": email, "domain": email.split("@")[1], "false": False, "true": True,
            "now": datetime(2026, 11, 1, 9, 0, 0)})
        conn.commit()


def _drop_welcome_column() -> None:
    db.session.remove()
    with db.engine.connect() as conn:
        conn.execute(db.text("ALTER TABLE users DROP COLUMN welcome_email_sent_at"))
        conn.commit()


def test_startup_adds_the_welcome_column_and_marks_existing_accounts(tmp_path: Path) -> None:
    from migrations import column_exists, run_migrations
    from models import User

    db_path = tmp_path / "welcome.db"
    app_module, test_app = load_test_app(
        secret_key="migration-welcome-column", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()
        assert column_exists(db, "users", "welcome_email_sent_at")

        # As 2.10.0 left it: accounts, no column, and 2.11.0 not recorded
        _drop_welcome_column()
        with db.engine.connect() as conn:
            conn.execute(db.text("DELETE FROM schema_migrations WHERE version = '2.11.0'"))
            conn.commit()
        _insert_raw_user("old-one@legacy.test")
        _insert_raw_user("old-two@legacy.test")

        app_module._db_initialized = False
        app_module.init_database()

        assert column_exists(db, "users", "welcome_email_sent_at")
        db.session.expire_all()
        assert all(user.welcome_email_sent_at is not None for user in User.query.all())
        versions = {row[0] for row in db.session.execute(db.text("SELECT version FROM schema_migrations"))}
        assert "2.11.0" in versions
        assert run_migrations(db) == 0

        # An account created afterwards is due its welcome
        newcomer = User(email="new@legacy.test", sso_domain="legacy.test", auth_type="local")
        db.session.add(newcomer)
        db.session.commit()
        assert newcomer.welcome_email_sent_at is None
        # A later start does not run the migration again
        app_module._db_initialized = False
        app_module.init_database()
        db.session.expire_all()
        assert db.session.get(User, newcomer.id).welcome_email_sent_at is None

        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


def test_welcome_column_migration_on_the_fixture_database(app) -> None:
    """On the fixture database (PostgreSQL in CI): add the column, stamp, and nobody is welcomed."""
    from unittest.mock import patch
    from migrations import column_exists, migrate_2_11_0
    from models import EmailConfig, User
    import signup_emails

    assert column_exists(db, "users", "welcome_email_sent_at")
    _drop_welcome_column()
    assert not column_exists(db, "users", "welcome_email_sent_at")
    _insert_raw_user("existing@fixture.test")

    assert migrate_2_11_0(db) == 2  # the column, and one account stamped
    assert column_exists(db, "users", "welcome_email_sent_at")
    assert migrate_2_11_0(db) == 0

    existing = User.query.filter_by(email="existing@fixture.test").one()
    assert existing.welcome_email_sent_at is not None

    db.session.add(EmailConfig(domain="system", smtp_server="smtp.example.test", smtp_port=587,
                               smtp_username="mailer", smtp_password="secret",
                               from_email="noreply@example.test", enabled=True))
    db.session.commit()
    with patch("notifications.send_email", return_value=True) as send:
        assert signup_emails.send_welcome_if_due(existing.id, "https://app.example.test") is False
    send.assert_not_called()


def test_welcome_column_migration_does_nothing_without_the_users_table() -> None:
    from unittest.mock import MagicMock, patch
    from migrations import migrate_2_11_0

    with patch("migrations.table_exists", return_value=False), patch("migrations.add_column") as add_column:
        assert migrate_2_11_0(MagicMock()) == 0
    add_column.assert_not_called()


def test_welcome_column_and_stamps_are_committed_together_on_postgresql() -> None:
    """The ALTER and the stamping UPDATE share one connection and one commit (one transaction on PostgreSQL)."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from migrations import migrate_2_11_0

    connections = []

    class Connection:
        def __init__(self):
            self.events = []
            connections.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, statement, params=None):
            self.events.append(str(statement))
            return SimpleNamespace(rowcount=3)

        def commit(self):
            self.events.append("COMMIT")

    fake_db = SimpleNamespace(
        engine=SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), connect=Connection),
        text=lambda sql: sql,
    )
    with patch("migrations.table_exists", return_value=True), \
            patch("migrations.column_exists", return_value=False):
        assert migrate_2_11_0(fake_db) == 4

    assert len(connections) == 1
    events = connections[0].events
    assert events[0] == "ALTER TABLE users ADD COLUMN welcome_email_sent_at TIMESTAMP"
    assert events[1].startswith("UPDATE users SET welcome_email_sent_at")
    assert events[2:] == ["COMMIT"]


# ==================== decision_comments.channel (2.12.0) ====================

def _drop_comment_channel_column() -> None:
    db.session.remove()
    with db.engine.connect() as conn:
        conn.execute(db.text("ALTER TABLE decision_comments DROP COLUMN channel"))
        conn.commit()


def test_startup_adds_the_comment_channel_column(tmp_path: Path) -> None:
    from migrations import column_exists, run_migrations

    db_path = tmp_path / "comment-channel.db"
    app_module, test_app = load_test_app(
        secret_key="migration-comment-channel", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()
        assert column_exists(db, "decision_comments", "channel")

        # As 2.11.0 left it: no column, and 2.12.0 not recorded
        _drop_comment_channel_column()
        with db.engine.connect() as conn:
            conn.execute(db.text("DELETE FROM schema_migrations WHERE version = '2.12.0'"))
            conn.commit()
        assert not column_exists(db, "decision_comments", "channel")

        app_module._db_initialized = False
        app_module.init_database()

        assert column_exists(db, "decision_comments", "channel")
        versions = {row[0] for row in db.session.execute(db.text("SELECT version FROM schema_migrations"))}
        assert "2.12.0" in versions
        assert run_migrations(db) == 0

        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


def test_comment_channel_migration_on_the_fixture_database(app) -> None:
    """On the fixture database (PostgreSQL in CI): the column is added once, existing rows keep NULL."""
    from migrations import column_exists, migrate_2_12_0
    from models import ArchitectureDecision, DecisionComment, Tenant

    tenant = Tenant(domain="channel.test", name="Channel")
    db.session.add(tenant)
    db.session.flush()
    decision = ArchitectureDecision(title="T", context="", decision="", consequences="",
                                    domain="channel.test", tenant_id=tenant.id, decision_number=1)
    db.session.add(decision)
    db.session.commit()
    decision_id, tenant_id = decision.id, tenant.id

    _drop_comment_channel_column()
    assert not column_exists(db, "decision_comments", "channel")
    with db.engine.connect() as conn:
        conn.execute(db.text(
            "INSERT INTO decision_comments (decision_id, tenant_id, body, created_at, updated_at) "
            "VALUES (:d, :t, 'Older comment', :now, :now)"
        ), {"d": decision_id, "t": tenant_id, "now": datetime(2026, 11, 1, 9, 0, 0)})
        conn.commit()

    assert migrate_2_12_0(db) == 1
    assert column_exists(db, "decision_comments", "channel")
    assert migrate_2_12_0(db) == 0
    db.session.expire_all()
    assert DecisionComment.query.filter_by(body="Older comment").one().channel is None


def test_comment_channel_migration_does_nothing_without_the_table() -> None:
    from unittest.mock import MagicMock, patch
    from migrations import migrate_2_12_0

    with patch("migrations.table_exists", return_value=False), patch("migrations.add_column") as add_column:
        assert migrate_2_12_0(MagicMock()) == 0
    add_column.assert_not_called()


# ==================== Decision emails by space (2.13.0) ====================

def _undo_space_notifications_schema() -> None:
    """As 2.12.0 left it: no subscriptions.space_scope, no subscription_spaces table."""
    from models import SubscriptionSpace

    db.session.remove()
    SubscriptionSpace.__table__.drop(bind=db.engine, checkfirst=True)
    with db.engine.connect() as conn:
        conn.execute(db.text("ALTER TABLE subscriptions DROP COLUMN space_scope"))
        conn.commit()


def _insert_raw_subscription(user_id: int) -> None:
    """A preferences row as an older version wrote it."""
    with db.engine.connect() as conn:
        conn.execute(db.text(
            "INSERT INTO subscriptions (user_id, notify_on_create, notify_on_update, notify_on_status_change, "
            "created_at, updated_at) VALUES (:user_id, :true, :false, :true, :now, :now)"
        ), {"user_id": user_id, "true": True, "false": False, "now": datetime(2026, 11, 1, 9, 0, 0)})
        conn.commit()


def test_startup_adds_the_space_choice_and_keeps_everyone_on_all_spaces(tmp_path: Path) -> None:
    from migrations import column_exists, run_migrations, table_exists
    from models import Subscription, User

    db_path = tmp_path / "space-notifications.db"
    app_module, test_app = load_test_app(
        secret_key="migration-space-notifications", database_url=f"sqlite:///{db_path}"
    )

    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()
        assert column_exists(db, "subscriptions", "space_scope")
        assert table_exists(db, "subscription_spaces")

        _undo_space_notifications_schema()
        with db.engine.connect() as conn:
            conn.execute(db.text("DELETE FROM schema_migrations WHERE version = '2.13.0'"))
            conn.commit()
        _insert_raw_user("saved@legacy.test")
        user_id = db.session.execute(db.text("SELECT id FROM users WHERE email = 'saved@legacy.test'")).scalar()
        _insert_raw_subscription(user_id)

        app_module._db_initialized = False
        app_module.init_database()

        assert column_exists(db, "subscriptions", "space_scope")
        assert table_exists(db, "subscription_spaces")
        versions = {row[0] for row in db.session.execute(db.text("SELECT version FROM schema_migrations"))}
        assert "2.13.0" in versions
        assert run_migrations(db) == 0

        # The existing row was not written, and reads as "All spaces"
        db.session.expire_all()
        row = Subscription.query.filter_by(user_id=user_id).one()
        assert row.space_scope is None
        assert row.to_dict()["space_scope"] == "all"
        assert row.to_dict()["spaces_no_longer_exist"] is False
        assert db.session.get(User, user_id).email == "saved@legacy.test"

        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


def test_space_choice_migration_runs_whichever_of_2_12_0_and_2_13_0_lands_first(tmp_path: Path) -> None:
    """The runner applies every version not yet recorded, in list order. A database that
    has 2.13.0 recorded but not an earlier version (the comments change merged second)
    still gets the earlier one, and 2.13.0 is not run again."""
    import migrations

    db_path = tmp_path / "order.db"
    app_module, test_app = load_test_app(secret_key="migration-order", database_url=f"sqlite:///{db_path}")
    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()

        ran = []
        earlier = {"version": "2.12.0", "description": "a version merged after 2.13.0",
                   "migrate": lambda db: ran.append("2.12.0") or 0}
        later = next(m for m in migrations.MIGRATIONS if m["version"] == "2.13.0")
        wrapped_later = dict(later, migrate=lambda db: ran.append("2.13.0") or later["migrate"](db))
        with db.engine.connect() as conn:
            conn.execute(db.text("DELETE FROM schema_migrations WHERE version = '2.12.0'"))
            conn.commit()
        others = [m for m in migrations.MIGRATIONS if m["version"] not in ("2.12.0", "2.13.0")]
        original = migrations.MIGRATIONS
        migrations.MIGRATIONS = others + [earlier, wrapped_later]
        try:
            assert migrations.run_migrations(db) == 1
            assert ran == ["2.12.0"]
            assert migrations.run_migrations(db) == 0
        finally:
            migrations.MIGRATIONS = original

        db.session.remove()
        db.drop_all()
        app_module._db_initialized = False


def test_space_choice_migration_on_the_fixture_database(app) -> None:
    """On the fixture database (PostgreSQL in CI): add, add again, and use the table."""
    import pytest
    from sqlalchemy.exc import IntegrityError
    from migrations import column_exists, migrate_2_13_0, table_exists
    from models import Space, Subscription, SubscriptionSpace, Tenant, User

    _undo_space_notifications_schema()
    assert not column_exists(db, "subscriptions", "space_scope")
    assert not table_exists(db, "subscription_spaces")

    assert migrate_2_13_0(db) == 2
    assert column_exists(db, "subscriptions", "space_scope")
    assert table_exists(db, "subscription_spaces")
    assert migrate_2_13_0(db) == 0

    tenant = Tenant(domain="fixture.test", name="Fixture")
    user = User(email="person@fixture.test", sso_domain="fixture.test", auth_type="local")
    db.session.add_all([tenant, user])
    db.session.flush()
    space = Space(tenant_id=tenant.id, name="Finance")
    db.session.add(space)
    db.session.flush()
    db.session.add_all([Subscription(user_id=user.id, space_scope="selected"),
                        SubscriptionSpace(user_id=user.id, space_id=space.id)])
    db.session.commit()
    assert Subscription.chosen_space_ids(user.id) == [space.id]

    db.session.add(SubscriptionSpace(user_id=user.id, space_id=space.id))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_space_choice_migration_does_nothing_without_the_tables() -> None:
    from unittest.mock import MagicMock, patch
    from migrations import migrate_2_13_0

    with patch("migrations.table_exists", return_value=False), patch("migrations.add_column") as add_column:
        assert migrate_2_13_0(MagicMock()) == 0
    add_column.assert_not_called()


def test_space_choice_migration_sql_for_postgresql() -> None:
    """The column is added with portable SQL and no default; the table comes from the model."""
    from types import SimpleNamespace
    from unittest.mock import patch
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateTable
    from migrations import migrate_2_13_0
    from models import SubscriptionSpace

    statements: list[str] = []
    fake_db = SimpleNamespace(
        engine=SimpleNamespace(dialect=SimpleNamespace(name="postgresql"),
                               connect=lambda: _RecordingConnection(statements)),
        text=lambda sql: sql,
    )
    with patch("migrations.table_exists", side_effect=lambda db, name: name != "subscription_spaces"), \
            patch.object(SubscriptionSpace.__table__, "create") as create:
        assert migrate_2_13_0(fake_db) == 2
    create.assert_called_once()
    assert "ALTER TABLE subscriptions ADD COLUMN space_scope VARCHAR(20)" in statements
    assert not any("DEFAULT" in s for s in statements if s.startswith("ALTER"))

    ddl = str(CreateTable(SubscriptionSpace.__table__).compile(dialect=postgresql.dialect()))
    assert "SERIAL" in ddl
    assert "UNIQUE (user_id, space_id)" in ddl
    assert ddl.count("ON DELETE CASCADE") == 2
