from datetime import date
from unittest.mock import Mock

import pytest

from clujair.clients import OpenMeteoClient


def test_get_hourly_weather_builds_expected_request() -> None:
    response = Mock()
    response.json.return_value = {"hourly": {"time": ["2026-11-14T00:00"]}}
    session = Mock()
    session.get.return_value = response
    client = OpenMeteoClient(
        base_url="https://weather.example.test/archive/",
        timeout_seconds=15,
        session=session,
    )

    result = client.get_hourly_weather(
        latitude=46.7712,
        longitude=23.6236,
        start_date=date(2026, 11, 14),
        end_date=date(2026, 11, 15),
        hourly=("temperature_2m", "precipitation"),
        timezone="UTC",
    )

    assert result["hourly"]["time"] == ["2026-11-14T00:00"]
    response.raise_for_status.assert_called_once_with()
    session.get.assert_called_once_with(
        "https://weather.example.test/archive",
        params={
            "latitude": 46.7712,
            "longitude": 23.6236,
            "start_date": "2026-11-14",
            "end_date": "2026-11-15",
            "hourly": ["temperature_2m", "precipitation"],
            "timezone": "UTC",
        },
        timeout=15,
    )


def test_end_date_must_not_precede_start_date() -> None:
    client = OpenMeteoClient(base_url="https://weather.example.test/archive")

    with pytest.raises(ValueError, match="end_date"):
        client.get_hourly_weather(
            latitude=46.7712,
            longitude=23.6236,
            start_date=date(2026, 11, 15),
            end_date=date(2026, 11, 14),
        )
