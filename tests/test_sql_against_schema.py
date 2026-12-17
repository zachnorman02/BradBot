"""Every static SQL statement in the bot, checked against a freshly
migrated schema with PREPARE (validates tables, columns and types without
running anything). Also checks migrations are idempotent and land in the
DB_SCHEMA they're pointed at.

Needs a scratch Postgres: BRADBOT_PG_TESTS=1 plus DB_* settings with
DB_DIALECT=postgres. CI's postgres job runs it; skipped otherwise.
"""
import ast
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

pytestmark = pytest.mark.skipif(
    os.getenv('BRADBOT_PG_TESTS') != '1' or os.getenv('DB_DIALECT') != 'postgres',
    reason='needs a scratch Postgres (BRADBOT_PG_TESTS=1, DB_DIALECT=postgres)')

SCHEMA = 'sqlcheck_app'
SKIP_DIRS = {'.git', 'discordpy', 'tests', '__pycache__', '.venv', 'venv', 'scripts'}
SQL_RE = re.compile(r'^\s*(SELECT|INSERT|UPDATE|DELETE|WITH)\b', re.I | re.S)


def _statements():
    found = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if not fn.endswith('.py'):
                continue
            path = os.path.join(dirpath, fn)
            for node in ast.walk(ast.parse(open(path).read())):
                # f-strings are skipped: their SQL is only known at runtime.
                if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                        and SQL_RE.match(node.value) and 'app.' in node.value:
                    found.append((os.path.relpath(path, ROOT), node.lineno, node.value))
    return found


def _migrate():
    env = dict(os.environ, DB_SCHEMA=SCHEMA)
    return subprocess.run([sys.executable, 'scripts/migrate.py', 'migrate'], cwd=ROOT, env=env,
                          capture_output=True, text=True)


@pytest.fixture(scope='module')
def db():
    os.environ['DB_SCHEMA'] = SCHEMA
    from database import Database
    d = Database()
    d.execute_query(f'DROP SCHEMA IF EXISTS {SCHEMA} CASCADE', fetch=False)
    first = _migrate()
    assert first.returncode == 0, first.stdout + first.stderr
    yield d, first
    d.execute_query(f'DROP SCHEMA IF EXISTS {SCHEMA} CASCADE', fetch=False)
    os.environ.pop('DB_SCHEMA', None)


def test_migrations_land_in_db_schema_and_rerun_cleanly(db):
    d, first = db
    tables = d.execute_query("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'app'")
    assert tables[0][0] > 20  # 'app' here is retargeted to SCHEMA
    second = _migrate()
    assert second.returncode == 0, second.stdout + second.stderr
    assert 'up to date' in second.stdout


def test_every_static_sql_statement_prepares(db):
    d, _ = db
    statements = _statements()
    assert len(statements) > 100
    failures = []
    conn = d.get_connection()
    try:
        conn.rollback()  # get_connection's liveness check opens a transaction
        conn.autocommit = True
        with conn.cursor() as cur:
            for i, (rel, line, q) in enumerate(statements):
                n = iter(range(1, 1000))
                q = re.sub(r'%s', lambda m: f'${next(n)}', d.retarget_schema(q))
                try:
                    cur.execute(f'PREPARE chk{i} AS {q}')
                    cur.execute(f'DEALLOCATE chk{i}')
                except Exception as e:
                    failures.append(f'{rel}:{line}: {str(e).strip().splitlines()[0]}')
    finally:
        conn.autocommit = False
        d.release_connection(conn)
    assert not failures, '\n'.join(failures)
