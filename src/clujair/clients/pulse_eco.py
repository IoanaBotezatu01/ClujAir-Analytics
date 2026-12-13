"""Reusable client for the Pulse.eco REST API."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import requests
from requests.auth import HTTPBasicAuth

# Pulse.eco rejects /dataRaw spans longer than one week.
MAX_RAW_SPAN = timedelta(days=7)


class PulseEcoClient:
    """Small authenticated Pulse.eco client with explicit timeouts."""

    def __init__(
        self,
        *,
        base_url: str,
        username: str,
        password: str,
        timeout_seconds: float = 30,
        session: requests.Session | None = None,
    ) -> None:
        if not username or not password:
            raise ValueError("Pulse.eco username and password must not be empty.")

        self._base_url = base_url.rstrip("/")
        self._auth = HTTPBasicAuth(username, password)
        self._timeout_seconds = timeout_seconds
        self._session = session or requests.Session()

    def get_sensors(self) -> list[dict[str, Any]]:
        """Return all sensors exposed by the selected city API."""
        payload = self._get("sensor")
        if not isinstance(payload, list):
            raise TypeError("Pulse.eco /sensor response must be a JSON array.")
        return payload

    def get_recent_measurements(self) -> list[dict[str, Any]]:
        """Return measurements reported during the last 24 hours."""
        payload = self._get("data24h")
        if not isinstance(payload, list):
            raise TypeError("Pulse.eco /data24h response must be a JSON array.")
        return payload

    def get_raw_measurements(
        self, *, metric: str, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Return every reading of one metric from all sensors in ``[start, end)``."""
        if not metric:
            raise ValueError("metric must not be empty.")
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("start and end must be timezone-aware.")
        if end <= start:
            raise ValueError("end must be after start.")
        if end - start > MAX_RAW_SPAN:
            raise ValueError("Pulse.eco /dataRaw spans are limited to one week.")

        payload = self._get(
            "dataRaw",
            params={"type": metric, "from": start.isoformat(), "to": end.isoformat()},
        )
        if not isinstance(payload, list):
            raise TypeError("Pulse.eco /dataRaw response must be a JSON array.")
        return payload

    def _get(self, resource: str, params: dict[str, str] | None = None) -> Any:
        extra: dict[str, Any] = {} if params is None else {"params": params}
        response = self._session.get(
            f"{self._base_url}/{resource.lstrip('/')}",
            auth=self._auth,
            timeout=self._timeout_seconds,
            **extra,
        )
        response.raise_for_status()
        return response.json()
