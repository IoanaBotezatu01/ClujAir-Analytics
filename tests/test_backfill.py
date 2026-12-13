from datetime import date, datetime
from typing import Any

import pytest
from fakes import http_error, make_store

from clujair.ingestion.backfill import format_result, run_backfill, summarize
from clujair.ingestion.chunks import ChunkResult
from clujair.ingestion.manifest import Manifest
from clujair.ingestion.resilience import Pacer
from clujair.ingestion.sources import PULSE_METRICS

TODAY = date(2026, 12, 13)


class FakePulse:
    def __init__(self) -> None:
        self.sensor_calls = 0
        self.raw_calls: list[tuple[str, datetime, datetime]] = []
        self.failing: set[tuple[str, date]] = set()

    def get_sensors(self) -> list[dict[str, Any]]:
        self.sensor_calls += 1
        return [{"sensorId": "s1"}]

    def get_raw_measurements(
        self, *, metric: str, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        self.raw_calls.append((metric, start, end))
        if (metric, start.date()) in self.failing:
            raise http_error(503)
        return [{"sensorId": "s1", "type": metric, "stamp": start.isoformat()}]


class FakeWeather:
    """Stands in for OpenMeteoClient; ``nulls`` makes every day incomplete."""

    def __init__(self, nulls: bool = False) -> None:
        self.nulls = nulls
        self.days: list[date] = []

    def get_hourly_weather(self, *, start_date: date, **_: Any) -> dict[str, Any]:
        self.days.append(start_date)
        temperature = [None if self.nulls else 1.0] * 24
        hours = [f"h{hour}" for hour in range(24)]
        return {"hourly": {"time": hours, "temperature_2m": temperature}}


def go(
    days: int = 2,
    *,
    pulse: FakePulse | None = None,
    weather: FakeWeather | None = None,
    store_and_fake: Any = None,
    **kwargs: Any,
) -> tuple[list[ChunkResult], FakePulse, FakeWeather, Any, list[str]]:
    store, fake = store_and_fake or make_store()
    pulse = pulse or FakePulse()
    weather = weather or FakeWeather()
    lines: list[str] = []
    results = run_backfill(
        days=days,
        today=TODAY,
        store=store,
        manifest=Manifest.load(store),
        pulse=pulse,  # type: ignore[arg-type]
        weather=weather,  # type: ignore[arg-type]
        pacer=Pacer(0),
        log=lines.append,
        sleep=lambda seconds: None,
        **kwargs,
    )
    return results, pulse, weather, (store, fake), lines


def test_first_run_fetches_sensors_weather_and_every_metric_per_day() -> None:
    results, pulse, weather, (store, _), _ = go(days=2)

    expected = 1 + 2 + 2 * len(PULSE_METRICS)
    assert summarize(results) == {"fetched": expected, "skipped": 0, "failed": 0}
    assert weather.days == [date(2026, 12, 11), date(2026, 12, 12)]
    assert store.exists("bronze/pulse/sensors/ingestion_date=2026-12-13/sensors.json")
    assert store.exists("bronze/open_meteo/observed_date=2026-12-12/weather.json")
    assert store.exists("bronze/pulse/measurements/observed_date=2026-12-11/metric=pressure.json")
    assert Manifest.load(store).summary()["ok"] == len(results)


def test_each_pulse_request_covers_exactly_one_utc_day() -> None:
    _, pulse, _, _, _ = go(days=1)

    assert len(pulse.raw_calls) == len(PULSE_METRICS)
    for metric, start, end in pulse.raw_calls:
        assert metric in PULSE_METRICS
        assert (start.date(), end.date()) == (date(2026, 12, 12), date(2026, 12, 13))
        assert (start.hour, end.hour) == (0, 0)


def test_rerun_skips_everything_and_makes_no_api_calls() -> None:
    first = go(days=2)
    store_and_fake = first[3]

    results, pulse, weather, _, _ = go(days=2, store_and_fake=store_and_fake)

    assert summarize(results) == {"fetched": 0, "skipped": len(results), "failed": 0}
    assert (pulse.sensor_calls, pulse.raw_calls, weather.days) == (0, [], [])


def test_a_failed_chunk_does_not_stop_the_run_and_is_retried_alone_next_time() -> None:
    broken = FakePulse()
    broken.failing = {("pm25", date(2026, 12, 12))}
    first = go(days=2, pulse=broken)
    results = first[0]

    assert summarize(results)["failed"] == 1
    failed = next(result for result in results if result.outcome == "failed")
    assert failed.chunk == "2026-12-12/pm25"
    assert summarize(results)["fetched"] == len(results) - 1

    healthy = FakePulse()
    second = go(days=2, pulse=healthy, store_and_fake=first[3])

    assert summarize(second[0]) == {"fetched": 1, "skipped": len(results) - 1, "failed": 0}
    assert [call[0] for call in healthy.raw_calls] == ["pm25"]


def test_force_refetches_everything() -> None:
    first = go(days=1)

    results, pulse, _, _, _ = go(days=1, store_and_fake=first[3], force=True)

    assert summarize(results) == {"fetched": len(results), "skipped": 0, "failed": 0}
    assert len(pulse.raw_calls) == len(PULSE_METRICS)


def test_incomplete_weather_days_fail_and_are_not_stored() -> None:
    results, _, _, (store, _), _ = go(days=1, weather=FakeWeather(nulls=True))

    weather_result = next(result for result in results if result.chunk.endswith("/weather"))
    assert weather_result.outcome == "failed"
    assert "null values in temperature_2m" in (weather_result.error or "")
    assert store.exists("bronze/open_meteo/observed_date=2026-12-12/weather.json") is False


def test_progress_lines_are_numbered() -> None:
    results, _, _, _, lines = go(days=1)

    assert len(lines) == len(results)
    assert lines[0].startswith(f"[1/{len(results)}] fetched")
    assert lines[0].rstrip().endswith("rows=1")


SKIPPED = ChunkResult("2026-12-12/pm10", "skipped")
FAILED = ChunkResult("2026-12-12/pm10", "failed", error="boom")


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (SKIPPED, "[1/9] skipped 2026-12-12/pm10  already in bronze"),
        (FAILED, "[1/9] failed  2026-12-12/pm10  boom"),
    ],
)
def test_format_result(result: ChunkResult, expected: str) -> None:
    assert format_result(1, 9, result) == expected
