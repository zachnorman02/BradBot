"""Unit tests for the slow-call warning in database.py's execute_query --
added after a gateway heartbeat-miss/RESUME incident where a slow
synchronous DB call likely blocked the event loop with no trace in the
logs. This doesn't fix the blocking (callers still run synchronously
unless wrapped in asyncio.to_thread); it just makes a slow call visible.
"""
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database
from database import db


def _fake_connection(fetch_result=None):
    cursor = MagicMock()
    cursor.fetchall.return_value = fetch_result or []
    cursor.__enter__.return_value = cursor
    cursor.__exit__.return_value = False
    conn = MagicMock()
    conn.cursor.return_value = cursor
    return conn


def test_warns_when_call_exceeds_threshold():
    conn = _fake_connection()
    times = iter([0.0, database.SLOW_QUERY_THRESHOLD_SECONDS + 5])
    with patch.object(db, "get_connection", return_value=conn), \
         patch.object(db, "release_connection"), \
         patch.object(database.time, "monotonic", side_effect=lambda: next(times)), \
         patch.object(database, "logger") as mock_logger:
        db.execute_query("SELECT 1", fetch=False)
        mock_logger.warning.assert_called_once()
        assert "SELECT 1" in mock_logger.warning.call_args[0][0]


def test_no_warning_for_a_fast_call():
    conn = _fake_connection()
    times = iter([0.0, 0.01])
    with patch.object(db, "get_connection", return_value=conn), \
         patch.object(db, "release_connection"), \
         patch.object(database.time, "monotonic", side_effect=lambda: next(times)), \
         patch.object(database, "logger") as mock_logger:
        db.execute_query("SELECT 1", fetch=False)
        mock_logger.warning.assert_not_called()


def test_warns_even_when_the_query_raises():
    conn = _fake_connection()
    conn.cursor.return_value.execute.side_effect = Exception("db error")
    times = iter([0.0, database.SLOW_QUERY_THRESHOLD_SECONDS + 1])
    with patch.object(db, "get_connection", return_value=conn), \
         patch.object(db, "release_connection"), \
         patch.object(database.time, "monotonic", side_effect=lambda: next(times)), \
         patch.object(database, "logger") as mock_logger:
        try:
            db.execute_query("SELECT 1", fetch=False)
        except Exception:
            pass
        mock_logger.warning.assert_called_once()
