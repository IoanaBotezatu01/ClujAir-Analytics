from datetime import date
from typing import Any
from unittest.mock import Mock

import pytest

from clujair.clients import OpenMeteoClient
from clujair.ingestion.bronze import open_meteo_key, pulse_measurements_key
from clujair.ingestion.sources import (
    PULSE_METRICS,
    fetch_weather_day,
    weather_problem,
    weather_row_count,
)


def weather_day(hours: int = 24, **overrides: Any) -> dict[str, Any]:
    hourly: dict[str, Any] = {
        "time": [f"2026-12-12T{hour:02d}:00" for hour in range(hours)],
        "temperature_2m": [1.0] * hours,
        "relative_humidity_2m": [60] * hours,
        "precipitation": [0.0] * hours,
        "wind_speed_10m": [5.0] * hours,
        "wind_direction_10m": [90] * hours,
    }
    hourly.update(overrides)
    return {"hourly": hourly}


def test_pulse_metrics_are_the_seven_verified_names_and_valid_in_keys() -> None:
    assert PULSE_METRICS == (
        "pm10",
        "pm25",
        "temperature",
        "humidity",
        "noise",
        "pressure",
        "noise_dba",
    )
    for metric in PULSE_METRICS:
        assert pulse_measurements_key(date(2026, 12, 12), metric).endswith(f"metric={metric}.json")


def test_open_meteo_key_is_partitioned_by_day() -> None:
    assert (
        open_meteo_key(date(2026, 12, 12))
        == "bronze/open_meteo/observed_date=2026-12-12/weather.json"
    )


def test_a_complete_day_has_no_problem() -> None:
    day = weather_day()

    assert weather_problem(day) is None
    assert weather_row_count(day) == 24


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({}, "missing hourly.time"),
        ({"hourly": {"time": "x"}}, "missing hourly.time"),
        (weather_day(hours=23), "expected 24 hours, got 23"),
        (
            weather_day(temperature_2m=[None] + [1.0] * 23, precipitation=[None] * 24),
            "null values in precipitation, temperature_2m",
        ),
    ],
)
def test_incomplete_days_are_reported(payload: dict[str, Any], expected: str) -> None:
    assert weather_problem(payload) == expected


def test_fetch_weather_day_asks_for_one_utc_day_at_cluj() -> None:
    response = Mock()
    response.json.return_value = {"hourly": {"time": []}}
    session = Mock()
    session.get.return_value = response
    client = OpenMeteoClient(base_url="https://example.test/archive", session=session)

    fetch_weather_day(client, date(2026, 12, 12))

    params = session.get.call_args.kwargs["params"]
    assert params["start_date"] == params["end_date"] == "2026-12-12"
    assert params["timezone"] == "UTC"
    assert (params["latitude"], params["longitude"]) == (46.7712, 23.6236)
