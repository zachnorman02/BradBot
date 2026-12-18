"""scripts/baseline_schema.sql + scripts/migrate.py.

New schemas are built from the baseline (production's captured structure);
existing ones apply MIGRATIONS. The key check: production's real structure
at migration 035 (tests/fixtures/prod_schema_035.json, from the live
catalog) plus Migration044 is identical to the baseline.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

FIXTURE = os.path.join(ROOT, 'tests', 'fixtures', 'prod_schema_035.json')
PG = os.getenv('BRADBOT_PG_TESTS') == '1' and os.getenv('DB_DIALECT') == 'postgres'
needs_pg = pytest.mark.skipif(not PG, reason='needs a scratch Postgres (BRADBOT_PG_TESTS=1, DB_DIALECT=postgres)')
SCHEMAS = ('bl_new', 'bl_prod')


def _migrate_module():
    import importlib
    import migrate
    return importlib.reload(migrate)


def test_baseline_file_parses():
    migrate = _migrate_module()
    version, statements = migrate.load_baseline()
    assert any(s.startswith('CREATE TABLE app.schema_migrations') for s in statements)
    for s in statements:
        assert s.startswith(('CREATE TABLE app.', 'CREATE INDEX ASYNC IF NOT EXISTS ',
                             'CREATE UNIQUE INDEX ASYNC')), s[:60]
    # Migrations never sit below the baseline (they'd be skipped on new
    # databases and should have been deleted when the baseline moved).
    assert all(m.version >= version for m in migrate.MIGRATIONS)


def test_migration_044_uses_only_baseline_objects():
    migrate = _migrate_module()
    for table in ("rules_agreement_log", "member_departure_roles", "verify_sticky_roles"):
        assert migrate.baseline_statement('table', table)
    for index in ("idx_reminders_due", "idx_timers_due", "idx_task_logs_task_name",
                  "idx_task_logs_guild", "idx_task_logs_status", "idx_task_logs_started",
                  "idx_scheduled_roles_due", "idx_polls_due"):
        assert migrate.baseline_statement('index', index)


def _run(schema):
    env = dict(os.environ, DB_SCHEMA=schema)
    return subprocess.run([sys.executable, 'scripts/migrate.py', 'migrate'], cwd=ROOT, env=env,
                          capture_output=True, text=True)


@pytest.fixture
def tools(monkeypatch):
    monkeypatch.setenv('DB_SCHEMA', 'app')
    import schema_tools
    conn = schema_tools.Conn()
    for s in SCHEMAS:
        conn.ddl(f'DROP SCHEMA IF EXISTS {s} CASCADE')
    yield schema_tools, conn
    for s in SCHEMAS:
        conn.ddl(f'DROP SCHEMA IF EXISTS {s} CASCADE')
    conn.close()


def _build_prod_035(st, conn, schema):
    """Recreate production's 035 structure (from the fixture) in `schema`."""
    d = json.load(open(FIXTURE))
    conn.ddl(f'CREATE SCHEMA {schema}')
    tables = {}
    for name, t in d['tables'].items():
        table = st.Table(name, pk=t['pk'], uniques=t['uniques'], indexes=t['indexes'])
        for i, (col, typ, nullable, default) in enumerate(t['columns']):
            table.columns.append(st.Column(col, i + 1, typ, typ, nullable, default))
        tables[name] = table
        conn.ddl(st._create_table_sql(schema, table))
    for table in tables.values():
        for name, normalized in table.indexes.items():
            conn.ddl(st._create_index_sql(conn, schema, name, normalized))
    with conn.raw.cursor() as cur:
        cur.executemany(f"INSERT INTO {schema}.schema_migrations (version, description) VALUES (%s, 'prod')",
                        [(v,) for v in d['migrations']])
    conn.raw.commit()
    assert st.structure_diff(st.load_schema(conn, schema), tables, 'rebuilt', 'fixture') == []


@needs_pg
def test_new_schema_is_built_from_baseline_exactly(tools):
    st, conn = tools
    r = _run('bl_new')
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'from the baseline' in r.stdout
    migrate = _migrate_module()
    version, statements = migrate.load_baseline()
    assert st.dump_ddl(conn, 'bl_new') == statements          # round trip
    assert {r[0] for r in conn.query('SELECT version FROM bl_new.schema_migrations')} == {version}
    r = _run('bl_new')
    assert r.returncode == 0 and 'up to date' in r.stdout, r.stdout + r.stderr


@needs_pg
def test_production_at_035_plus_044_equals_baseline(tools):
    st, conn = tools
    _build_prod_035(st, conn, 'bl_prod')
    conn.query("INSERT INTO bl_prod.message_audit_logs (id, event_type) VALUES (1, 'edit')")  # 3,627 rows in prod
    conn.query("INSERT INTO bl_prod.role_rules (id, guild_id, rule_name, trigger_role_id) VALUES (1, 1, 'r', 1)")
    r = _run('bl_prod')
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'Applying migration 044' in r.stdout
    assert _run('bl_new').returncode == 0
    diff = st.structure_diff(st.load_schema(conn, 'bl_prod'), st.load_schema(conn, 'bl_new'), 'prod+044', 'baseline')
    assert diff == []
    assert conn.query("SELECT enabled, trigger_role_ids, match_all, undo_when_unmatched "
                      "FROM bl_prod.role_rules")[0] == (True, '1', False, False)
    r = _run('bl_prod')
    assert r.returncode == 0 and 'up to date' in r.stdout


@needs_pg
def test_044_refuses_to_drop_starboard_with_rows(tools):
    st, conn = tools
    _build_prod_035(st, conn, 'bl_prod')
    conn.query("INSERT INTO bl_prod.starboard_boards (id, guild_id, channel_id, emoji, threshold) "
               "VALUES (1, 1, 1, '⭐', 3)")
    r = _run('bl_prod')
    assert r.returncode != 0 and 'refusing to drop' in (r.stdout + r.stderr)
    assert '044' not in {r[0] for r in conn.query('SELECT version FROM bl_prod.schema_migrations')}


@needs_pg
def test_too_old_schema_is_refused(tools):
    st, conn = tools
    conn.ddl('CREATE SCHEMA bl_new')
    conn.ddl('CREATE TABLE bl_new.schema_migrations (version VARCHAR(10) PRIMARY KEY, description TEXT, '
             'applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)')
    conn.query("INSERT INTO bl_new.schema_migrations (version, description) VALUES ('020', 'old')")
    r = _run('bl_new')
    assert r.returncode != 0 and 'older than migration 035' in (r.stdout + r.stderr)
