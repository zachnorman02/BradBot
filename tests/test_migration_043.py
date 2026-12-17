import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import scripts.migrate as migrate


def _fake(columns, alarm_rows=0):
    """columns: set of (table, column) that exist."""
    executed = []

    def execute_query(query, params=None, fetch=True):
        q = " ".join(query.split())
        executed.append(q)
        if "information_schema.columns" in q:
            return [(1,)] if tuple(params) in columns else []
        if q.startswith("SELECT COUNT(*) FROM app.alarms"):
            return [(alarm_rows,)]
        return None

    return execute_query, executed


PROD_SHAPE = {
    ("persistent_panels", "metadata"), ("persistent_panels", "updated_at"),
    ("member_activity", "last_message_at"),
    *(("alarms", c) for c in ["id", "creator_id", "tts", "tone", "alternate",
                              "repeat", "interval_seconds", "fire_at", "fired"]),
}


def test_noop_when_schema_already_current():
    fake, executed = _fake(PROD_SHAPE)
    with patch.object(migrate.db, "execute_query", side_effect=fake):
        migrate.Migration043().up()
    assert not [q for q in executed if q.startswith(("ALTER", "DROP", "CREATE"))]


def test_rebuilds_empty_legacy_alarms_and_adds_columns():
    legacy = {("alarms", "id"), ("alarms", "user_id"), ("alarms", "alarm_time")}
    fake, executed = _fake(legacy, alarm_rows=0)
    with patch.object(migrate.db, "execute_query", side_effect=fake):
        migrate.Migration043().up()
    ddl = [q for q in executed if q.startswith(("ALTER", "DROP", "CREATE"))]
    assert "ALTER TABLE app.persistent_panels ADD COLUMN metadata TEXT" in ddl
    assert "ALTER TABLE app.member_activity ADD COLUMN last_message_at TIMESTAMP" in ddl
    assert "DROP TABLE app.alarms" in ddl
    assert any(q.startswith("CREATE TABLE IF NOT EXISTS app.alarms") and "creator_id" in q for q in ddl)


def test_refuses_to_rebuild_legacy_alarms_with_rows():
    legacy = {("alarms", "id"), ("alarms", "user_id")}
    fake, executed = _fake(legacy, alarm_rows=2)
    with patch.object(migrate.db, "execute_query", side_effect=fake):
        with pytest.raises(RuntimeError, match="alarms"):
            migrate.Migration043().up()
    assert "DROP TABLE app.alarms" not in executed
