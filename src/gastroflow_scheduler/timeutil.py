"""Wall-clock and instant arithmetic with the semantics of ``time.ts`` in the domain package."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

_TIME_PATTERN = re.compile(r"^(\d{2}):(\d{2})$")
_MINUTE = timedelta(minutes=1)
_LAST_HOUR = 23
_LAST_MINUTE = 59


@dataclass(frozen=True, slots=True)
class Interval:
    """Real time span between two instants."""

    start: datetime
    end: datetime

    @property
    def minutes(self) -> int:
        """Elapsed minutes, which differ from wall-clock minutes on a DST change day."""
        return round((self.end - self.start) / _MINUTE)


@lru_cache(maxsize=64)
def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def minutes_of_day(time: str) -> int:
    """Return the minutes since local midnight of an ``HH:mm`` string.

    Args:
        time: Wall-clock time, 00:00 to 23:59.

    Returns:
        Minutes since midnight.

    Raises:
        ValueError: If the text is not a valid wall-clock time.
    """
    match = _TIME_PATTERN.match(time)
    hours = int(match[1]) if match else -1
    minutes = int(match[2]) if match else -1
    if not match or hours > _LAST_HOUR or minutes > _LAST_MINUTE:
        msg = f'Expected a wall-clock time (HH:mm), got "{time}"'
        raise ValueError(msg)
    return hours * 60 + minutes


def time_of_minutes(minutes: int) -> str:
    """Format minutes since local midnight (0 to 1439) as ``HH:mm``.

    Args:
        minutes: Minutes since midnight.

    Returns:
        The wall-clock text.
    """
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def to_instant(date_text: str, time: str, tz: str) -> datetime:
    """Convert a wall-clock date and time in an IANA zone to a UTC instant.

    A time skipped by a spring-forward change moves forward by the gap; an ambiguous time after
    a fall-back change takes the earlier instant (``fold=0``).

    Args:
        date_text: ISO date.
        time: Wall-clock ``HH:mm``.
        tz: IANA zone name.

    Returns:
        The timezone-aware instant in UTC.
    """
    day = date.fromisoformat(date_text)
    minutes = minutes_of_day(time)
    wall = datetime(day.year, day.month, day.day, minutes // 60, minutes % 60, tzinfo=_zone(tz))
    return wall.astimezone(UTC)


def local_date_time(instant: datetime, tz: str) -> tuple[str, str]:
    """Return the wall-clock date and ``HH:mm`` of an instant in an IANA zone."""
    local = instant.astimezone(_zone(tz))
    return local.date().isoformat(), f"{local.hour:02d}:{local.minute:02d}"


def add_days(date_text: str, days: int) -> str:
    """Add (or subtract) calendar days to an ISO date."""
    return (date.fromisoformat(date_text) + timedelta(days=days)).isoformat()


def iso_weekday(date_text: str) -> int:
    """Return the ISO weekday of a date: Monday is 1, Sunday is 7."""
    return date.fromisoformat(date_text).isoweekday()


def iso_week_start(date_text: str) -> str:
    """Return the Monday of the ISO week containing the date."""
    return add_days(date_text, 1 - iso_weekday(date_text))


def shift_interval(date_text: str, start: str, end: str, tz: str) -> Interval | None:
    """Return the real interval of a shift in the store's zone.

    A shift whose end is not after its start ends on the next day. When the start or end falls
    into the spring-forward gap the length can be zero or negative; that is invalid input and
    gives ``None``.

    Args:
        date_text: Start date of the shift.
        start: Start wall-clock time.
        end: End wall-clock time.
        tz: IANA zone name.

    Returns:
        The interval, or ``None`` when it has no positive length.
    """
    end_date = add_days(date_text, 1) if minutes_of_day(end) <= minutes_of_day(start) else date_text
    interval = Interval(to_instant(date_text, start, tz), to_instant(end_date, end, tz))
    return interval if interval.minutes > 0 else None
