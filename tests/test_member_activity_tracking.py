"""Unit tests for the member-activity buffering in core/tasks.py.

on_message used to call db.log_member_activity synchronously on every
message -- a blocking DB call on the bot's event loop thread, implicated
in a gateway heartbeat-miss/RESUME incident. record_member_activity now
just buffers in memory; member_activity_flush_check periodically persists
the buffer off the event loop. Nothing reads this data yet (it's for a
planned inactive-member-removal feature), so only the buffering/flushing
mechanics are tested here, not end-to-end usage.

No pytest-asyncio dependency, same as the rest of this suite.
"""
import datetime as dt
import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import core.tasks as tasks


def setup_function(_):
    tasks._pending_member_activity.clear()


def test_record_member_activity_buffers_without_db_call():
    now = dt.datetime.now(dt.timezone.utc)
    with patch.object(tasks, "db") as mock_db:
        tasks.record_member_activity(1, 2, now)
        mock_db.log_member_activity.assert_not_called()
    assert tasks._pending_member_activity[(1, 2)] == now


def test_record_member_activity_overwrites_with_latest_timestamp():
    first = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
    second = dt.datetime(2026, 1, 2, tzinfo=dt.timezone.utc)
    tasks.record_member_activity(1, 2, first)
    tasks.record_member_activity(1, 2, second)
    assert tasks._pending_member_activity[(1, 2)] == second


def test_flush_batch_calls_log_member_activity_for_each_entry():
    now = dt.datetime.now(dt.timezone.utc)
    batch = [((1, 2), now), ((1, 3), now)]
    with patch.object(tasks, "db") as mock_db:
        tasks._flush_member_activity_batch(batch)
        assert mock_db.log_member_activity.call_count == 2
        mock_db.log_member_activity.assert_any_call(1, 2, now)
        mock_db.log_member_activity.assert_any_call(1, 3, now)


def test_flush_batch_continues_past_a_failing_entry():
    now = dt.datetime.now(dt.timezone.utc)
    batch = [((1, 2), now), ((1, 3), now)]
    with patch.object(tasks, "db") as mock_db:
        mock_db.log_member_activity.side_effect = [Exception("boom"), None]
        tasks._flush_member_activity_batch(batch)  # should not raise
        assert mock_db.log_member_activity.call_count == 2
