"""Split a date range into one-day UTC windows for Pulse.eco /dataRaw requests."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta


@dataclass(frozen=True, slots=True)
class DayWindow:
    """One UTC day as a half-open interval: ``start`` is included, ``end`` is not."""

    start: datetime
    end: datetime

    @property
    def day(self) -> date:
        return self.start.date()


def day_windows(first_day: date, last_day: date) -> list[DayWindow]:
    """Return one window per UTC day from ``first_day`` to ``last_day`` inclusive."""
    if last_day < first_day:
        raise ValueError("last_day must be on or after first_day.")

    windows: list[DayWindow] = []
    current = first_day
    while current <= last_day:
        start = datetime(current.year, current.month, current.day, tzinfo=UTC)
        windows.append(DayWindow(start=start, end=start + timedelta(days=1)))
        current += timedelta(days=1)
    return windows


def last_complete_days(days: int, *, today: date) -> tuple[date, date]:
    """Return the first and last day of the ``days`` complete UTC days before ``today``."""
    if days < 1:
        raise ValueError("days must be at least 1.")
    last_day = today - timedelta(days=1)
    return last_day - timedelta(days=days - 1), last_day
