"""DB_SCHEMA: all SQL is written against "app" and retargeted in
Database._adapt_query. These pin the rewrite rules and guard against SQL
that bypasses Database (and so would ignore DB_SCHEMA)."""
import ast
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from database import Database


def _db(monkeypatch, schema=None, dialect="dsql"):
    monkeypatch.setenv("DB_DIALECT", dialect)
    if schema is None:
        monkeypatch.delenv("DB_SCHEMA", raising=False)
    else:
        monkeypatch.setenv("DB_SCHEMA", schema)
    return Database()


QUERIES = [
    "SELECT * FROM app.settings WHERE guild_id = %s",
    "INSERT INTO app.alarms (id) VALUES (%s)",
    "UPDATE app.role_rules SET enabled = TRUE",
    "SELECT 1 FROM information_schema.columns WHERE table_schema = 'app' AND table_name = %s",
    "CREATE SCHEMA IF NOT EXISTS app",
    "GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA app TO admin",
    "CREATE INDEX ASYNC IF NOT EXISTS idx ON app.t(a)",
]


def test_default_schema_is_app_and_queries_unchanged(monkeypatch):
    db = _db(monkeypatch)
    assert db.schema == "app"
    for q in QUERIES:
        assert db._adapt_query(q) == q


def test_retargets_every_reference(monkeypatch):
    db = _db(monkeypatch, "app_staging")
    out = [db._adapt_query(q) for q in QUERIES]
    assert out == [
        "SELECT * FROM app_staging.settings WHERE guild_id = %s",
        "INSERT INTO app_staging.alarms (id) VALUES (%s)",
        "UPDATE app_staging.role_rules SET enabled = TRUE",
        "SELECT 1 FROM information_schema.columns WHERE table_schema = 'app_staging' AND table_name = %s",
        "CREATE SCHEMA IF NOT EXISTS app_staging",
        "GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA app_staging TO admin",
        "CREATE INDEX ASYNC IF NOT EXISTS idx ON app_staging.t(a)",
    ]


def test_leaves_lookalikes_alone(monkeypatch):
    db = _db(monkeypatch, "app_staging")
    q = "SELECT 'see whatsapp.com or my.app.dev', apple.x, application FROM app_staging.t, mapp.y"
    assert db._adapt_query(q) == q


def test_postgres_dialect_still_strips_async(monkeypatch):
    db = _db(monkeypatch, "app_staging", dialect="postgres")
    assert db._adapt_query("CREATE INDEX ASYNC i ON app.t(a)") == "CREATE INDEX i ON app_staging.t(a)"


@pytest.mark.parametrize("bad", ["App", "app-staging", "app.staging", "1app", "app; drop", ""])
def test_rejects_unsafe_schema_names(monkeypatch, bad):
    with pytest.raises(ValueError):
        _db(monkeypatch, bad)


# One-off historical scripts that manage schemas themselves, outside the bot.
# scripts/schema_tools.py works across several schemas by name and manages
# its own transactions (batching), so it names schemas explicitly instead.
DIRECT_DB_ALLOWED = {
    "database.py",
    os.path.join("scripts", "migrate_schema_data.py"),
    os.path.join("scripts", "schema_tools.py"),
}


def test_no_sql_bypasses_database_class():
    offenders = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in {".git", "discordpy", "tests", "__pycache__", ".venv", "venv"}]
        for fn in filenames:
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, ROOT)
            if rel in DIRECT_DB_ALLOWED:
                continue
            for node in ast.walk(ast.parse(open(path).read())):
                if isinstance(node, ast.Attribute) and node.attr in ("connect", "cursor") and \
                        isinstance(node.value, ast.Name) and node.value.id == "psycopg2":
                    offenders.append(f"{rel}:{node.lineno}")
                if isinstance(node, ast.Attribute) and node.attr == "cursor" and rel != "database.py":
                    offenders.append(f"{rel}:{node.lineno} (.cursor)")
    assert not offenders, "SQL must go through Database so DB_SCHEMA applies: " + ", ".join(offenders)
