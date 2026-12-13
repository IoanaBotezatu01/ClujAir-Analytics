"""Source-specific details: which metrics, where, and how to validate a weather day."""

from __future__ import annotations

from datetime import date
from typing import Any

from clujair.clients import OpenMeteoClient

# Metrics verified against /dataRaw; the API answers an unknown name with an empty list.
PULSE_METRICS = (
    "pm10",
    "pm25",
    "temperature",
    "humidity",
    "noise",
    "pressure",
    "noise_dba",
)

CLUJ_LATITUDE = 46.7712
CLUJ_LONGITUDE = 23.6236
HOURS_PER_DAY = 24


def fetch_weather_day(client: OpenMeteoClient, day: date) -> dict[str, Any]:
    """Hourly weather for one UTC day, so it lines up with the one-day Pulse.eco chunks."""
    return client.get_hourly_weather(
        latitude=CLUJ_LATITUDE,
        longitude=CLUJ_LONGITUDE,
        start_date=day,
        end_date=day,
        timezone="UTC",
    )


def weather_row_count(payload: dict[str, Any]) -> int:
    return len(payload["hourly"]["time"])


def weather_problem(payload: dict[str, Any]) -> str | None:
    """Describe why a weather day is unusable, or return None if it is complete.

    Open-Meteo can return nulls for very recent days; storing that would lock it in forever.
    """
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict) or not isinstance(hourly.get("time"), list):
        return "missing hourly.time"
    if len(hourly["time"]) != HOURS_PER_DAY:
        return f"expected {HOURS_PER_DAY} hours, got {len(hourly['time'])}"
    missing = sorted(
        name
        for name, values in hourly.items()
        if isinstance(values, list) and any(value is None for value in values)
    )
    return f"null values in {', '.join(missing)}" if missing else None
