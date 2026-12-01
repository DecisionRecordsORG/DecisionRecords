"""
Migration 2.10.0: decision history event fields, idempotency keys, decision
governance settings and the extended retention erasure record.

Nullable columns added without a database default (no existing row is
written), and a partial unique index created with CREATE INDEX IF NOT EXISTS.
Applied twice, the second run changes nothing.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from models import db
from tests.app_test_utils import load_test_app
from tests.test_migrations import _RecordingConnection, _add_legacy_decisions, _create_legacy_schema, _sqlite_columns

NEW_COLUMNS = {
    'decision_history': {'event_type', 'previous_status', 'new_status', 'changed_fields', 'channel',
                         'client_ref_kind', 'client_ref_id', 'related_decision_id'},
    'architecture_decisions': {'idempotency_key', 'idempotency_key_at'},
    'tenant_settings': {'status_change_authority', 'status_change_note_required', 'accepted_text_policy'},
    'retention_erasures': {'status_at_deletion', 'deleted_by_id'},
}
INDEX = 'uq_architecture_decisions_tenant_idempotency_key'


def _rows(db_path: Path):
    conn = sqlite3.connect(db_path)
    try:
        return (
            conn.execute('SELECT * FROM architecture_decisions ORDER BY id').fetchall(),
            conn.execute('SELECT * FROM decision_history ORDER BY id').fetchall(),
            conn.execute('SELECT * FROM tenant_settings ORDER BY id').fetchall(),
        )
    finally:
        conn.close()


def _drop_new_columns_and_index():
    """Put the fixture database back as 2.9.0 left it."""
    db.session.remove()
    with db.engine.connect() as conn:
        conn.execute(db.text(f'DROP INDEX IF EXISTS {INDEX}'))
        for table, columns in NEW_COLUMNS.items():
            for column in sorted(columns):
                conn.execute(db.text(f'ALTER TABLE {table} DROP COLUMN {column}'))
        conn.commit()


def test_startup_adds_the_columns_and_index_and_leaves_existing_rows_alone(tmp_path: Path) -> None:
    from migrations import column_exists, index_exists, migrate_2_10_0, run_migrations

    db_path = tmp_path / 'legacy-schema.db'
    _create_legacy_schema(db_path)
    _add_legacy_decisions(db_path)
    for table, columns in NEW_COLUMNS.items():
        if table != 'retention_erasures':
            assert not columns & _sqlite_columns(db_path, table), table
    before = _rows(db_path)

    app_module, test_app = load_test_app(secret_key='migration-decision-integrity',
                                         database_url=f'sqlite:///{db_path}')
    with test_app.app_context():
        app_module._db_initialized = False
        app_module.init_database()

        for table, columns in NEW_COLUMNS.items():
            assert all(column_exists(db, table, column) for column in columns), table
        assert index_exists(db, INDEX)

        # Existing rows keep every value they had; the new columns are NULL
        after = _rows(db_path)
        assert [row[:len(old)] for row, old in zip(after[0], before[0])] == before[0]
        assert [row[:len(old)] for row, old in zip(after[1], before[1])] == before[1]
        new_history = db.session.execute(db.text(
            'SELECT event_type, previous_status, new_status, changed_fields, channel, client_ref_kind, '
            'client_ref_id, related_decision_id FROM decision_history')).fetchall()
        assert new_history == [(None,) * 8]
        settings = db.session.execute(db.text(
            'SELECT status_change_authority, status_change_note_required, accepted_text_policy '
            'FROM tenant_settings')).fetchall()
        assert set(settings) == {(None, None, None)}

        versions = {row[0] for row in db.session.execute(db.text('SELECT version FROM schema_migrations'))}
        assert '2.10.0' in versions

        # Applied twice: nothing to do the second time
        assert run_migrations(db) == 0
        assert migrate_2_10_0(db) == 0
        assert _rows(db_path)[0] == after[0]

        db.session.remove()
        app_module._db_initialized = False


def test_the_migration_on_the_fixture_database(app) -> None:
    """On the fixture database (PostgreSQL in CI): a fresh one has everything from the models,
    and the migration's own statements put it back when it is missing, twice over."""
    from migrations import column_exists, index_exists, migrate_2_10_0
    from models import ArchitectureDecision, Tenant, TenantSettings

    assert all(column_exists(db, t, c) for t, cs in NEW_COLUMNS.items() for c in cs)
    assert index_exists(db, INDEX)
    assert migrate_2_10_0(db) == 0

    _drop_new_columns_and_index()
    assert not any(column_exists(db, t, c) for t, cs in NEW_COLUMNS.items() for c in cs)
    assert not index_exists(db, INDEX)

    assert migrate_2_10_0(db) == sum(len(cs) for cs in NEW_COLUMNS.values()) + 1
    assert migrate_2_10_0(db) == 0
    assert all(column_exists(db, t, c) for t, cs in NEW_COLUMNS.items() for c in cs)

    tenant = Tenant(domain='fixture.test', name='Fixture')
    db.session.add(tenant)
    db.session.flush()
    db.session.add(TenantSettings(tenant_id=tenant.id, status_change_authority='stewards',
                                  status_change_note_required=True, accepted_text_policy='locked'))
    for title in ('One', 'Two'):
        db.session.add(ArchitectureDecision(title=title, context='', decision='', consequences='',
                                            domain='fixture.test', tenant_id=tenant.id, idempotency_key='same'))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_the_migration_sql_for_postgresql() -> None:
    """No PostgreSQL server here: check the statements the migration would send to one."""
    from migrations import migrate_2_10_0

    statements: list[str] = []

    class EveryTableExists(_RecordingConnection):
        def execute(self, statement, params=None):
            text = str(statement)
            if 'information_schema.tables' in text:
                self.statements.append(text)
                return SimpleNamespace(fetchone=lambda: ('x',))
            if 'pg_indexes' in text:
                self.statements.append(text)
                return SimpleNamespace(fetchone=lambda: None)
            return super().execute(statement, params)

    fake_db = SimpleNamespace(
        engine=SimpleNamespace(dialect=SimpleNamespace(name='postgresql'),
                               connect=lambda: EveryTableExists(statements)),
        text=lambda sql: sql,
    )

    assert migrate_2_10_0(fake_db) == 16
    ddl = [s for s in statements if 'information_schema' not in s and 'pg_indexes' not in s]
    assert ddl[:3] == [
        'ALTER TABLE decision_history ADD COLUMN event_type VARCHAR(30)',
        'ALTER TABLE decision_history ADD COLUMN previous_status VARCHAR(50)',
        'ALTER TABLE decision_history ADD COLUMN new_status VARCHAR(50)',
    ]
    assert ddl[-1] == (
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_architecture_decisions_tenant_idempotency_key '
        'ON architecture_decisions (tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL')
    joined = '\n'.join(ddl)
    assert 'DEFAULT' not in joined, 'no default: adding the column writes no existing row'
    for sqlite_only in ('AUTOINCREMENT', 'PRAGMA', 'sqlite_master', 'DATETIME'):
        assert sqlite_only not in joined
