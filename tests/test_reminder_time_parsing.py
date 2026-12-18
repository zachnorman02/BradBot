"""Tests for commands.utility.helpers.parse_duration / parse_datetime
(used by /utility remind and /utility timer)."""
import datetime as dt
import os
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commands.utility.helpers as helpers
from commands.utility.helpers import parse_duration, parse_datetime


@pytest.mark.parametrize("raw, seconds", [
    ("5m", 300), ("2h", 7200), ("1d", 86400), ("30s", 30), ("  2H ", 7200),
    ("in 3 hours", 10800), ("3 hours", 10800), ("in 3h", 10800),
    ("in 30 minutes", 1800), ("1 hour", 3600), ("2 weeks", 1209600),
    ("2h30m", 9000), ("2h 30m", 9000), ("1 hour 30 minutes", 5400),
    ("1 day, 2 hours and 5 minutes", 93900),
])
def test_durations(raw, seconds):
    assert parse_duration(raw) == seconds


@pytest.mark.parametrize("raw", ["3pm", "tomorrow", "tomorrow 2pm", "Dec 25", "5", "abc", "", "in", "3 apples"])
def test_non_durations_return_none(raw):
    assert parse_duration(raw) is None


class _FrozenDatetime(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        # 2026-12-17 14:00 UTC
        return dt.datetime(2026, 12, 17, 14, 0, tzinfo=dt.timezone.utc).astimezone(tz)


@pytest.fixture
def frozen():
    with patch.object(helpers.dt, "datetime", _FrozenDatetime):
        yield


UTC = dt.timezone.utc


def test_tomorrow_keeps_time(frozen):
    assert parse_datetime("tomorrow 2pm") == dt.datetime(2026, 12, 18, 14, 0, tzinfo=UTC)
    assert parse_datetime("tomorrow at 2pm") == dt.datetime(2026, 12, 18, 14, 0, tzinfo=UTC)


def test_tomorrow_alone_is_9am_local(frozen):
    assert parse_datetime("tomorrow", -5) == dt.datetime(2026, 12, 18, 14, 0, tzinfo=UTC)


def test_time_is_interpreted_in_user_offset(frozen):
    # 3pm at UTC-5 is 20:00 UTC
    assert parse_datetime("3pm", -5) == dt.datetime(2026, 12, 17, 20, 0, tzinfo=UTC)


def test_explicit_date(frozen):
    assert parse_datetime("Dec 25 3pm") == dt.datetime(2026, 12, 25, 15, 0, tzinfo=UTC)
    assert parse_datetime("2027-01-02 14:30") == dt.datetime(2027, 1, 2, 14, 30, tzinfo=UTC)


def test_default_date_uses_local_day(frozen):
    # 14:00 UTC is already Dec 18 at UTC+12, so "8pm" means Dec 18 20:00 local
    assert parse_datetime("8pm", 12) == dt.datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
