"""Run the Streamlit dashboard end to end against the API serving fixture Gold data."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from gold_fixture import write_gold_fixture
from streamlit.testing.v1 import AppTest

from clujair.api.app import create_app
from clujair.api.gold_store import GoldStore
from clujair.dashboard_api import ApiClient, frame, local_label

DASHBOARD = Path(__file__).resolve().parents[1] / "src" / "clujair" / "dashboard.py"


def _run(monkeypatch: pytest.MonkeyPatch, store: GoldStore) -> AppTest:
    client = TestClient(create_app(store))
    monkeypatch.setenv("CLUJAIR_API_URL", "http://testserver")
    monkeypatch.setattr(ApiClient, "session_factory", staticmethod(lambda: client))
    app = AppTest.from_file(str(DASHBOARD), default_timeout=60)
    app.run()
    return app


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    import streamlit as st

    st.cache_data.clear()


def test_all_four_views_render_from_batch_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    app = _run(monkeypatch, GoldStore.local(write_gold_fixture(tmp_path)))
    assert not app.exception, app.exception
    assert not app.error, [e.value for e in app.error]
    assert [t.label for t in app.tabs] == [
        "Overview", "Historical trends", "Weather comparison", "Data quality & freshness",
    ]
    assert "Batch data · as of 2026-12-03 01:00 EET" in app.info[0].value
    assert len(app.get("vega_lite_chart")) == 5
    assert len(app.get("deck_gl_json_chart")) == 1  # sensor map

    # Switching the trend to one sensor at daily granularity re-queries the API.
    app.selectbox(key="trend_sensor").set_value("s1")
    app.radio(key="trend_gran").set_value("day")
    app.run()
    assert not app.exception and not app.error


def test_dashboard_reports_missing_gold(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    app = _run(monkeypatch, GoldStore.local(tmp_path))
    assert not app.exception
    assert "not available" in app.error[0].value


def test_times_are_shown_in_bucharest() -> None:
    assert local_label("2026-07-01T09:00:00Z").startswith("2026-07-01 12:00 EEST")
    data = frame([{"t": "2026-12-01T22:30:00Z"}], "t")
    assert str(data["t"].iloc[0]) == "2026-12-02 00:30:00"
