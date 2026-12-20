"""Integration tests for scripts/schema_tools.py against a real Postgres.

Needs a database the tests may freely create schemas in. Set
BRADBOT_PG_TESTS=1 plus the usual DB_* settings (DB_DIALECT=postgres,
USE_IAM_AUTH=false) to run them; CI's postgres job does. Skipped otherwise,
and refused outright against DSQL.
"""
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

pytestmark = pytest.mark.skipif(
    os.getenv('BRADBOT_PG_TESTS') != '1' or os.getenv('DB_DIALECT') != 'postgres',
    reason='needs a scratch Postgres (BRADBOT_PG_TESTS=1, DB_DIALECT=postgres)')

# Separate schema names so a developer's local app/app_staging are untouched.
PROD, STAGING, BACKUP = 'st_app', 'st_app_staging', 'st_app_backup'


def _run(*args, schema=None):
    env = dict(os.environ)
    if schema:
        env['DB_SCHEMA'] = schema
    return subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, text=True)


@pytest.fixture
def st(monkeypatch):
    monkeypatch.setenv('DB_SCHEMA', 'app')
    import schema_tools
    conn = schema_tools.Conn()
    for s in (PROD, STAGING, BACKUP):
        conn.ddl(f'DROP SCHEMA IF EXISTS {s} CASCADE')
    r = _run('scripts/migrate.py', 'migrate', schema=PROD)
    assert r.returncode == 0, r.stdout + r.stderr
    conn.ddl(f'CREATE SCHEMA {STAGING}')
    conn.ddl(f'CREATE SCHEMA {BACKUP}')
    conn.query(f"""
        INSERT INTO {PROD}.alarms (id, guild_id, creator_id, channel_id, message, tts, tone, alternate,
                                   repeat, interval_seconds, fire_at, created_at, fired)
        SELECT 'a' || g, 1, 2, 3, 'm' || g, false, true, false, 0, 0, now(), now(), false
        FROM generate_series(1, 3000) g""")
    conn.query(f"INSERT INTO {PROD}.persistent_panels (message_id, channel_id, guild_id, panel_type) "
               f"VALUES (10, 20, 30, 'x'), (11, 20, 30, 'y')")
    schema_tools.copy_schema(conn, PROD, STAGING)
    yield schema_tools, conn
    schema_tools._after_batch = lambda stage, table: None
    for s in (PROD, STAGING, BACKUP):
        conn.ddl(f'DROP SCHEMA IF EXISTS {s} CASCADE')
    conn.close()


def _branch_changes(conn):
    conn.query(f"UPDATE {STAGING}.alarms SET fired = true WHERE id IN ('a1', 'a2')")
    conn.query(f"DELETE FROM {STAGING}.alarms WHERE id = 'a3'")
    conn.query(f"INSERT INTO {STAGING}.persistent_panels (message_id, channel_id, guild_id, panel_type) "
               f"VALUES (12, 20, 30, 'z')")


def _data_tables(tools, conn, schema):
    return {k: v for k, v in tools.load_schema(conn, schema).items() if k != tools.MIGRATIONS_TABLE}


def test_copy_is_exact_including_indexes(st):
    tools, conn = st
    a, b = tools.load_schema(conn, PROD), tools.load_schema(conn, STAGING)
    assert tools.structure_diff(a, b, PROD, STAGING) == []
    assert any(t.indexes for t in b.values())          # secondary indexes were rebuilt
    assert tools.verify_same_data(conn, PROD, STAGING, a) == []


def test_copy_refuses_to_write_production(st):
    tools, conn = st
    with pytest.raises(tools.Refused):
        tools.copy_schema(conn, STAGING, 'app')


def test_data_diff_by_primary_key(st):
    tools, conn = st
    _branch_changes(conn)
    t = tools.load_schema(conn, STAGING)
    alarms = tools.data_diff_table(conn, STAGING, PROD, t['alarms'])
    panels = tools.data_diff_table(conn, STAGING, PROD, t['persistent_panels'])
    assert (len(alarms.added), len(alarms.changed), len(alarms.removed)) == (0, 2, 1)
    assert (len(panels.added), len(panels.changed), len(panels.removed)) == (1, 0, 0)


def test_carry_over_makes_production_match_staging(st):
    tools, conn = st
    _branch_changes(conn)
    batches = []
    tools._after_batch = lambda stage, table: batches.append((stage, table))
    tools.carry_over(conn, STAGING, PROD, BACKUP)
    assert tools.verify_same_data(conn, STAGING, PROD, _data_tables(tools, conn, STAGING)) == []
    # Backup holds production as it was before the carry-over.
    assert conn.query(f"SELECT count(*) FROM {BACKUP}.alarms")[0][0] == 3000
    # 3,000 alarm rows copied into the backup needed more than one batch.
    assert sum(1 for s, t in batches if s == 'copy' and t == 'alarms') >= 2


def test_failure_partway_restores_production(st):
    tools, conn = st
    _branch_changes(conn)
    before = {t: tools.read_rows(conn, PROD, tab) for t, tab in _data_tables(tools, conn, PROD).items()}
    count = {'n': 0}

    def boom(stage, table):
        if stage == 'carry-over':
            count['n'] += 1
            if count['n'] == 2:
                raise RuntimeError('injected failure')
    tools._after_batch = boom
    with pytest.raises(tools.CarryOverFailed):
        tools.carry_over(conn, STAGING, PROD, BACKUP)
    assert count['n'] >= 2  # it really did fail partway, after writing
    after = {t: tools.read_rows(conn, PROD, tab) for t, tab in _data_tables(tools, conn, PROD).items()}
    assert {t: sorted(map(repr, r)) for t, r in after.items()} == {t: sorted(map(repr, r)) for t, r in before.items()}


def test_carry_over_skips_when_layouts_differ(st):
    tools, conn = st
    _branch_changes(conn)
    conn.ddl(f'ALTER TABLE {STAGING}.alarms ADD COLUMN extra TEXT')
    with pytest.raises(tools.Skipped, match='alarms.extra'):
        tools.carry_over(conn, STAGING, PROD, BACKUP)
    assert conn.query(f"SELECT count(*) FROM {PROD}.alarms")[0][0] == 3000


def test_carry_over_skips_when_migrations_differ(st):
    tools, conn = st
    conn.query(f"INSERT INTO {STAGING}.schema_migrations (version, description) VALUES ('999', 'branch only')")
    with pytest.raises(tools.Skipped, match='999'):
        tools.carry_over(conn, STAGING, PROD, BACKUP)


def test_cli_exit_codes(st):
    tools, conn = st
    r = _run('scripts/schema_tools.py', 'diff', PROD, STAGING, '--data')
    assert r.returncode == 0, r.stdout + r.stderr
    _branch_changes(conn)
    r = _run('scripts/schema_tools.py', 'diff', STAGING, PROD, '--data', '--markdown')
    assert r.returncode == 1 and '| alarms | 0 | 2 | 1 |' in r.stdout
    r = _run('scripts/schema_tools.py', 'carry-over', '--staging', STAGING, '--prod', PROD, '--backup', BACKUP)
    assert r.returncode == 2  # no --yes
    conn.ddl(f'ALTER TABLE {STAGING}.alarms ADD COLUMN extra TEXT')
    r = _run('scripts/schema_tools.py', '--github', 'carry-over', '--staging', STAGING,
             '--prod', PROD, '--backup', BACKUP, '--yes')
    assert r.returncode == 3 and '::warning::' in r.stdout


def test_missing_schema_gives_the_fix(st):
    tools, conn = st
    with pytest.raises(tools.Refused, match='CREATE SCHEMA IF NOT EXISTS st_nope'):
        tools.copy_schema(conn, PROD, 'st_nope')


def test_copy_grants_admin_access(st):
    tools, conn = st
    conn.query("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'admin') "
               "THEN CREATE ROLE admin; END IF; END $$")
    tools.copy_schema(conn, PROD, STAGING)
    ungranted = conn.query(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        f"WHERE n.nspname = '{STAGING}' AND c.relkind = 'r' "
        "AND NOT has_table_privilege('admin', c.oid, 'SELECT,INSERT,UPDATE,DELETE')")
    assert ungranted == []
