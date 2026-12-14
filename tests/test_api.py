"""Contract tests for the historical API, served from a fixture Gold tree."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from gold_fixture import RUN_ID, write_gold_fixture

from clujair.api import schemas
from clujair.api.app import create_app
from clujair.api.gold_store import GoldStore


@pytest.fixture(scope="module")
def gold_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_gold_fixture(tmp_path_factory.mktemp("gold"))


@pytest.fixture()
def client(gold_root: Path) -> TestClient:
    return TestClient(create_app(GoldStore.local(gold_root)))


def _get(client: TestClient, path: str, **params: Any) -> dict[str, Any]:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert set(body) == {"data", "meta"}
    return body


def _assert_batch_meta(meta: dict[str, Any], dataset: str) -> None:
    assert meta["source"] == "batch"
    assert meta["as_of"] == "2026-12-02T23:00:00Z"
    assert meta["provenance"]["layer"] == "gold"
    assert meta["provenance"]["dataset"] == dataset
    assert meta["provenance"]["gold_run_id"] == RUN_ID


def test_liveness(client: TestClient) -> None:
    assert client.get("/health/live").json() == {"status": "ok"}


def test_readiness_reports_gold_run(client: TestClient) -> None:
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["gold_run_id"] == RUN_ID


def test_readiness_and_data_endpoints_report_503_without_gold(tmp_path: Path) -> None:
    client = TestClient(create_app(GoldStore.local(tmp_path)))
    assert client.get("/health/ready").status_code == 503
    response = client.get("/api/v1/metrics")
    assert response.status_code == 503
    assert "not available" in response.json()["detail"]


def test_request_id_is_echoed(client: TestClient) -> None:
    response = client.get("/health/live", headers={"x-request-id": "abc123"})
    assert response.headers["x-request-id"] == "abc123"


def test_sensors(client: TestClient) -> None:
    body = _get(client, "/api/v1/sensors")
    _assert_batch_meta(body["meta"], "sensors")
    assert [s["sensor_id"] for s in body["data"]] == ["s1", "s2"]
    assert body["data"][1]["description"] == "Mănăștur"
    assert body["data"][0]["snapshot_date"] == "2026-12-02"
    assert _get(client, "/api/v1/sensors", metric="noise")["data"] == []


def test_metrics(client: TestClient) -> None:
    body = _get(client, "/api/v1/metrics")
    assert [m["metric"] for m in body["data"]] == ["pm10", "temperature"]
    assert body["data"][0]["flagged_count"] == 1
    assert body["data"][0]["last_observation"] == "2026-12-02T23:00:00Z"


def test_latest_readings_fall_back_to_gold(client: TestClient) -> None:
    body = _get(client, "/api/v1/readings/latest", metric="pm10")
    _assert_batch_meta(body["meta"], "latest_readings")
    assert [(r["sensor_id"], r["value"]) for r in body["data"]] == [("s1", 33.0), ("s2", 43.0)]
    assert body["meta"]["notes"]
    only = _get(client, "/api/v1/readings/latest", sensor_id="s2", metric="temperature")
    assert len(only["data"]) == 1


class _EmptyLive:
    source = "live"

    def latest(self, sensor_id: str | None, metric: str | None) -> Any:
        return [], None


class _Live:
    source = "replay"

    def latest(self, sensor_id: str | None, metric: str | None) -> Any:
        reading = schemas.LatestReading(
            sensor_id="s1", metric="pm10", unit="µg/m³",
            observed_at_utc=datetime.fromisoformat("2026-12-14T10:00:00+00:00"),
            value=12.0, latitude=None, longitude=None,
        )
        return [reading], reading.observed_at_utc


def test_latest_prefers_live_store_and_falls_back_when_empty(gold_root: Path) -> None:
    store = GoldStore.local(gold_root)
    empty = TestClient(create_app(store, live=_EmptyLive()))
    assert _get(empty, "/api/v1/readings/latest")["meta"]["source"] == "batch"
    live = _get(TestClient(create_app(store, live=_Live())), "/api/v1/readings/latest")
    assert live["meta"]["source"] == "replay"
    assert live["meta"]["provenance"]["layer"] == "redis"
    assert live["meta"]["as_of"] == "2026-12-14T10:00:00Z"


def test_city_hourly_timeseries_defaults_and_order(client: TestClient) -> None:
    body = _get(client, "/api/v1/timeseries", metric="pm10")
    _assert_batch_meta(body["meta"], "city_hourly")
    stamps = [p["timestamp"] for p in body["data"]]
    assert stamps == sorted(stamps)
    assert len(stamps) == 48  # default 7-day window covers the whole fixture
    first = body["data"][0]
    # Mean of sensor means: (10 + 20) / 2, both sensors reporting.
    assert first["avg_value"] == 15.0
    assert first["sensor_count"] == 2
    assert first["sensor_coverage_pct"] == 100.0
    assert body["data"][-1]["sensor_coverage_pct"] == 50.0


def test_timeseries_time_filter_and_limit(client: TestClient) -> None:
    body = _get(
        client, "/api/v1/timeseries", metric="pm10",
        start="2026-12-02T10:00:00Z", end="2026-12-02T12:00:00Z",
    )
    assert [p["timestamp"] for p in body["data"]] == [
        "2026-12-02T10:00:00Z", "2026-12-02T11:00:00Z", "2026-12-02T12:00:00Z",
    ]
    limited = _get(client, "/api/v1/timeseries", metric="pm10", limit=5)
    assert limited["meta"]["count"] == 5
    assert limited["meta"]["truncated"] is True


def test_naive_query_times_are_utc(client: TestClient) -> None:
    body = _get(client, "/api/v1/timeseries", metric="pm10",
                start="2026-12-02T10:00:00", end="2026-12-02T10:00:00")
    assert [p["timestamp"] for p in body["data"]] == ["2026-12-02T10:00:00Z"]


def test_sensor_daily_timeseries(client: TestClient) -> None:
    body = _get(client, "/api/v1/timeseries", metric="pm10", sensor_id="s2", granularity="day")
    _assert_batch_meta(body["meta"], "sensor_daily")
    assert len(body["data"]) == 1
    day = body["data"][0]
    assert day["timestamp"] == "2026-12-01T00:00:00Z"
    assert day["sensor_id"] == "s2"
    assert day["hours_covered"] == 24
    assert day["flagged_count"] == 1


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({}, 422),
        ({"metric": "pm10", "granularity": "week"}, 422),
        ({"metric": "pm10", "limit": 0}, 422),
        ({"metric": "pm10", "limit": 5001}, 422),
        ({"metric": "pm10", "start": "not-a-time"}, 422),
        ({"metric": "pm10", "start": "2026-12-02T00:00:00Z", "end": "2026-12-01T00:00:00Z"}, 422),
        ({"metric": "ozone"}, 404),
        ({"metric": "pm10", "sensor_id": "missing"}, 404),
    ],
)
def test_timeseries_validation(client: TestClient, params: dict[str, Any], status: int) -> None:
    assert client.get("/api/v1/timeseries", params=params).status_code == status


def test_weather_comparison(client: TestClient) -> None:
    body = _get(client, "/api/v1/weather-comparison", metric="pm10")
    _assert_batch_meta(body["meta"], "weather_comparison")
    assert "do not imply" in body["meta"]["notes"][0]
    series = body["data"]["series"]
    assert len(series) == 48 and all(p["weather_available"] for p in series)
    correlations = {c["variable"]: c for c in body["data"]["correlations"]}
    assert correlations["temperature_c"]["pairs"] == 48
    assert correlations["temperature_c"]["pearson_r"] > 0.9
    assert correlations["precipitation_mm"]["pearson_r"] is None  # no variance
    limited = _get(client, "/api/v1/weather-comparison", metric="pm10", limit=3)
    assert len(limited["data"]["series"]) == 3
    # Correlations still describe the whole range, not just the page.
    assert limited["data"]["correlations"][0]["pairs"] == 48


def test_quality(client: TestClient) -> None:
    body = _get(client, "/api/v1/quality")
    _assert_batch_meta(body["meta"], "quality")
    days = body["data"]["days"]
    assert [d["date"] for d in days] == ["2026-12-01", "2026-12-02"]
    assert body["data"]["totals"]["quarantined_rows"] == 3
    assert body["data"]["totals"]["exact_duplicates_removed"] == 4
    one = _get(client, "/api/v1/quality", start="2026-12-02", end="2026-12-02")
    assert len(one["data"]["days"]) == 1
    bad = client.get("/api/v1/quality", params={"start": "2026-12-02", "end": "2026-12-01"})
    assert bad.status_code == 422


def test_freshness(client: TestClient) -> None:
    body = _get(client, "/api/v1/freshness")
    data = body["data"]
    assert data["source"] == "batch"
    assert data["gold_run_id"] == RUN_ID
    assert data["silver_run_id"] == "20261202T235900Z-silverfx"
    assert data["weather"]["last_observation"] == "2026-12-02T23:00:00Z"
    assert data["datasets"]["city_hourly"] == 96
    assert data["age_seconds"] > 0


def test_openapi_documents_every_endpoint(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    for path in [
        "/health/live", "/health/ready", "/api/v1/sensors", "/api/v1/metrics",
        "/api/v1/readings/latest", "/api/v1/timeseries", "/api/v1/weather-comparison",
        "/api/v1/quality", "/api/v1/freshness",
    ]:
        assert path in spec["paths"], path
    assert client.get("/docs").status_code == 200
    assert "examples" in json.dumps(spec["components"]["schemas"]["TimeseriesPoint"])


def test_new_pointer_is_picked_up_after_refresh(gold_root: Path, tmp_path: Path) -> None:
    store = GoldStore.local(write_gold_fixture(tmp_path), manifest_ttl_seconds=0)
    assert store.manifest().run_id == RUN_ID
    latest = tmp_path / "gold" / "latest.json"
    raw = json.loads(latest.read_text(encoding="utf-8"))
    raw["status"] = "failed"
    latest.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(Exception, match="successful"):
        store.manifest()
