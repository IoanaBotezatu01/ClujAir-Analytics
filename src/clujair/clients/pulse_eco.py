"""Reusable client for the Pulse.eco REST API."""

from __future__ import annotations

from typing import Any

import requests
from requests.auth import HTTPBasicAuth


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

    def _get(self, resource: str) -> Any:
        response = self._session.get(
            f"{self._base_url}/{resource.lstrip('/')}",
            auth=self._auth,
            timeout=self._timeout_seconds,
        )
        response.raise_for_status()
        return response.json()
