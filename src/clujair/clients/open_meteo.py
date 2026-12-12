"""Reusable client for the Open-Meteo archive API."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

import requests

DEFAULT_HOURLY_VARIABLES = (
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "wind_speed_10m",
    "wind_direction_10m",
)


class OpenMeteoClient:
    """Client for hourly historical weather observations."""

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = 30,
        session: requests.Session | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._session = session or requests.Session()

    def get_hourly_weather(
        self,
        *,
        latitude: float,
        longitude: float,
        start_date: date,
        end_date: date,
        hourly: Sequence[str] = DEFAULT_HOURLY_VARIABLES,
        timezone: str = "Europe/Bucharest",
    ) -> dict[str, Any]:
        """Return hourly weather for an inclusive date range."""
        if end_date < start_date:
            raise ValueError("end_date must be on or after start_date.")

        response = self._session.get(
            self._base_url,
            params={
                "latitude": latitude,
                "longitude": longitude,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "hourly": list(hourly),
                "timezone": timezone,
            },
            timeout=self._timeout_seconds,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise TypeError("Open-Meteo response must be a JSON object.")
        return payload
