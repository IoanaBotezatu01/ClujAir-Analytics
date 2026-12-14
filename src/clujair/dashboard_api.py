"""The dashboard's only data source: a thin client for the ClujAir FastAPI service."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests

LOCAL_TZ = ZoneInfo("Europe/Bucharest")
DEFAULT_API_URL = "http://localhost:8000"


class ApiError(RuntimeError):
    """The API is unreachable or answered with an error."""


def _default_session() -> Any:
    return requests.Session()


class ApiClient:
    """GET ``/api/v1`` resources and return the ``{data, meta}`` envelope."""

    # Tests replace this with a factory returning FastAPI's TestClient.
    session_factory: Callable[[], Any] = staticmethod(_default_session)

    def __init__(self, base_url: str | None = None, timeout: float = 15.0) -> None:
        url: str = base_url or os.getenv("CLUJAIR_API_URL") or DEFAULT_API_URL
        self.base_url = url.rstrip("/")
        self.timeout = timeout
        self._session = type(self).session_factory()

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        query = {k: v for k, v in params.items() if v is not None}
        try:
            response = self._session.get(
                f"{self.base_url}{path}", params=query, timeout=self.timeout
            )
        except Exception as error:  # requests and httpx raise different families
            raise ApiError(f"Cannot reach the API at {self.base_url}: {error}") from error
        if response.status_code != 200:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            raise ApiError(f"{path} returned HTTP {response.status_code}: {detail}")
        body: dict[str, Any] = response.json()
        return body


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def local_label(value: str | datetime | None) -> str:
    """Format a UTC timestamp for display in Europe/Bucharest, with the UTC time too."""
    moment = parse_time(value) if isinstance(value, str) else value
    if moment is None:
        return "unknown"
    local = moment.astimezone(LOCAL_TZ)
    utc_time = moment.astimezone(ZoneInfo("UTC"))
    return f"{local:%Y-%m-%d %H:%M} {local.tzname()} ({utc_time:%Y-%m-%d %H:%M} UTC)"


def frame(rows: list[dict[str, Any]], *time_columns: str) -> pd.DataFrame:
    """DataFrame with the given UTC columns as naive Europe/Bucharest wall-clock times.

    Naive local times render unchanged in Vega-Lite, whatever the viewer's browser zone.
    """
    data = pd.DataFrame(rows)
    for column in time_columns:
        if column in data:
            converted = pd.to_datetime(data[column], utc=True).dt.tz_convert(LOCAL_TZ)
            data[column] = converted.dt.tz_localize(None)
    return data
