import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from database import Database

QUERY = "CREATE INDEX ASYNC IF NOT EXISTS idx ON app.t(a)"


def _db(monkeypatch, dialect):
    if dialect is None:
        monkeypatch.delenv("DB_DIALECT", raising=False)
    else:
        monkeypatch.setenv("DB_DIALECT", dialect)
    return Database()


def test_default_dialect_is_dsql_and_leaves_async(monkeypatch):
    db = _db(monkeypatch, None)
    assert db.dialect == "dsql"
    assert db._adapt_query(QUERY) == QUERY


def test_postgres_dialect_strips_async(monkeypatch):
    db = _db(monkeypatch, "postgres")
    assert db._adapt_query(QUERY) == "CREATE INDEX IF NOT EXISTS idx ON app.t(a)"


def test_invalid_dialect_rejected(monkeypatch):
    with pytest.raises(ValueError):
        _db(monkeypatch, "mysql")
