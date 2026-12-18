"""Pure time-parsing helpers for reminders/timers."""
import datetime as dt
import re
from typing import Optional

from dateutil import parser

_UNIT_SECONDS = {
    's': 1, 'sec': 1, 'secs': 1, 'second': 1, 'seconds': 1,
    'm': 60, 'min': 60, 'mins': 60, 'minute': 60, 'minutes': 60,
    'h': 3600, 'hr': 3600, 'hrs': 3600, 'hour': 3600, 'hours': 3600,
    'd': 86400, 'day': 86400, 'days': 86400,
    'w': 604800, 'wk': 604800, 'wks': 604800, 'week': 604800, 'weeks': 604800,
}
_UNIT_ALT = '|'.join(sorted(_UNIT_SECONDS, key=len, reverse=True))
_DURATION_PART = re.compile(rf'(\d+)\s*({_UNIT_ALT})(?![a-z])')
_DURATION_FULL = re.compile(rf'^(?:\d+\s*(?:{_UNIT_ALT})(?![a-z])[\s,]*(?:and\s+)?)+$')


def parse_duration(duration: str) -> Optional[int]:
    """Parse a relative duration into seconds.

    Accepts compact and spelled-out forms, optionally prefixed with "in",
    and combinations: '5m', '2h', '1d', 'in 3 hours', '2h30m',
    '1 hour 30 minutes', '1 day, 2 hours and 5 minutes'.
    Returns None for anything that isn't purely a duration, so absolute
    times ('3pm', 'tomorrow') fall through to parse_datetime.
    """
    text = duration.strip().lower()
    if text.startswith('in '):
        text = text[3:].strip()
    if not text or not _DURATION_FULL.match(text):
        return None
    return sum(int(n) * _UNIT_SECONDS[u] for n, u in _DURATION_PART.findall(text))


def parse_datetime(time_str: str, timezone_offset: int = 0) -> Optional[dt.datetime]:
    """Parse an absolute date/time, given in the user's UTC offset, into UTC.

    Missing parts default to the user's *local* today at 9:00. A leading
    'today' or 'tomorrow'/'tmr' sets the date, and any time after it is
    kept ('tomorrow 2pm' -> tomorrow at 14:00 local).
    """
    text = time_str.strip().lower()
    local_tz = dt.timezone(dt.timedelta(hours=timezone_offset))
    local_now = dt.datetime.now(local_tz)
    base = local_now.replace(hour=9, minute=0, second=0, microsecond=0)

    match = re.match(r'^(today|tomorrow|tmr)\b\s*(?:at\s+)?(.*)$', text)
    if match:
        if match.group(1) != 'today':
            base += dt.timedelta(days=1)
        text = match.group(2).strip()
        if not text:
            return base.astimezone(dt.timezone.utc)

    try:
        parsed = parser.parse(text, fuzzy=True, default=base.replace(tzinfo=None))
    except (ValueError, OverflowError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=local_tz)
    return parsed.astimezone(dt.timezone.utc)
