from datetime import UTC, date, datetime, timedelta

import pytest

from clujair.ingestion.windows import day_windows, last_complete_days


def test_single_day_is_one_half_open_window() -> None:
    (window,) = day_windows(date(2026, 12, 12), date(2026, 12, 12))

    assert window.start == datetime(2026, 12, 12, tzinfo=UTC)
    assert window.end == datetime(2026, 12, 13, tzinfo=UTC)
    assert window.day == date(2026, 12, 12)


def test_windows_are_contiguous_and_never_overlap() -> None:
    windows = day_windows(date(2026, 11, 29), date(2026, 12, 2))

    assert [w.day for w in windows] == [
        date(2026, 11, 29),
        date(2026, 11, 30),
        date(2026, 12, 1),
        date(2026, 12, 2),
    ]
    for previous, current in zip(windows, windows[1:], strict=False):
        assert previous.end == current.start
    assert all(w.end - w.start == timedelta(days=1) for w in windows)


def test_reversed_range_is_rejected() -> None:
    with pytest.raises(ValueError, match="on or after"):
        day_windows(date(2026, 12, 2), date(2026, 12, 1))


def test_last_complete_days_excludes_today() -> None:
    first, last = last_complete_days(30, today=date(2026, 12, 13))

    assert last == date(2026, 12, 12)
    assert first == date(2026, 11, 13)
    assert len(day_windows(first, last)) == 30


def test_last_complete_days_requires_a_positive_count() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        last_complete_days(0, today=date(2026, 12, 13))
