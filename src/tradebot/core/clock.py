"""Time arithmetic on UTC milliseconds. Nothing here reads the system clock."""

from datetime import UTC, datetime

MINUTE_MS = 60_000
DAY_MS = 86_400_000
INTERVAL_MS = {"1m": MINUTE_MS, "4h": 4 * 60 * MINUTE_MS, "1d": DAY_MS}

_WEEK_MS = 7 * DAY_MS
# 1970-01-01 was a Thursday, so ISO weeks (Monday start) are offset by three days.
_WEEK_OFFSET_MS = 3 * DAY_MS


def utc_day(ms: int) -> int:
    return ms // DAY_MS


def iso_week(ms: int) -> int:
    return (ms + _WEEK_OFFSET_MS) // _WEEK_MS


def to_datetime(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=UTC)


def to_ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def add_months(ms: int, months: int) -> int:
    """Shift by whole calendar months, keeping the day (which must be the 1st to 28th)."""
    start = to_datetime(ms)
    index = start.year * 12 + start.month - 1 + months
    return to_ms(start.replace(year=index // 12, month=index % 12 + 1))
