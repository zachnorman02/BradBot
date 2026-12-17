"""scripts/baseline_schema.sql: new databases are built from production's
captured structure instead of replaying the migration history."""
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

PG = os.getenv('BRADBOT_PG_TESTS') == '1' and os.getenv('DB_DIALECT') == 'postgres'
needs_pg = pytest.mark.skipif(not PG, reason='needs a scratch Postgres (BRADBOT_PG_TESTS=1, DB_DIALECT=postgres)')


def _migrate_module():
    import importlib
    import migrate
    return importlib.reload(migrate)


def test_baseline_file_parses_and_matches_a_real_migration():
    migrate = _migrate_module()
    version, statements = migrate.load_baseline()
    versions = [m.version for m in migrate.MIGRATIONS]
    assert version in versions
    assert any(s.startswith('CREATE TABLE app.schema_migrations') for s in statements)
    # Only CREATE statements, all against the app schema (retargeted at runtime).
    for s in statements:
        assert s.startswith(('CREATE TABLE app.', 'CREATE INDEX ASYNC IF NOT EXISTS ', 'CREATE UNIQUE INDEX ASYNC')), s[:60]


def _run(schema, **extra):
    env = dict(os.environ, DB_SCHEMA=schema, **extra)
    return subprocess.run([sys.executable, 'scripts/migrate.py', 'migrate'], cwd=ROOT, env=env,
                          capture_output=True, text=True)


@pytest.fixture
def tools(monkeypatch):
    monkeypatch.setenv('DB_SCHEMA', 'app')
    import schema_tools
    conn = schema_tools.Conn()
    for s in ('bl_new', 'bl_replay'):
        conn.ddl(f'DROP SCHEMA IF EXISTS {s} CASCADE')
    yield schema_tools, conn
    for s in ('bl_new', 'bl_replay'):
        conn.ddl(f'DROP SCHEMA IF EXISTS {s} CASCADE')
    conn.close()


@needs_pg
def test_new_schema_is_built_from_baseline_exactly(tools):
    st, conn = tools
    r = _run('bl_new')
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'from the baseline' in r.stdout
    # Round trip: dumping the built schema reproduces the file's statements.
    migrate = _migrate_module()
    _, statements = migrate.load_baseline()
    assert st.dump_ddl(conn, 'bl_new') == statements
    # Every migration up to the baseline is recorded; a rerun is a no-op.
    version, _ = migrate.load_baseline()
    recorded = {r[0] for r in conn.query('SELECT version FROM bl_new.schema_migrations')}
    assert recorded == {m.version for m in migrate.MIGRATIONS if m.version <= version}
    r = _run('bl_new')
    assert r.returncode == 0 and 'up to date' in r.stdout, r.stdout + r.stderr


@needs_pg
def test_full_history_replay_still_works(tools):
    st, conn = tools
    r = _run('bl_replay', MIGRATE_FROM_SCRATCH='1')
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'from the baseline' not in r.stdout
    assert 'counting_penalties' not in st.load_schema(conn, 'bl_replay')  # 036 runs again
