"""ClujAir Streamlit dashboard: four batch views, built only on the FastAPI service.

Run locally with ``streamlit run src/clujair/dashboard.py`` (set ``CLUJAIR_API_URL`` if
the API is not on ``http://localhost:8000``). Times are shown in Europe/Bucharest.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from clujair.dashboard_api import LOCAL_TZ, ApiClient, ApiError, frame, local_label, parse_time

# Categorical slots 1 and 2 of the reference palette: air quality is always blue,
# weather is always orange, so the same entity keeps its colour across views.
AIR = "#257de0"
WEATHER = "#f47230"
NEUTRAL = "#8c8c8c"
WEATHER_LABELS = {
    "temperature_c": "Temperature (°C)",
    "relative_humidity_pct": "Relative humidity (%)",
    "precipitation_mm": "Precipitation (mm)",
    "wind_speed_kmh": "Wind speed (km/h)",
    "wind_direction_deg": "Wind direction (°)",
}
DISCLAIMER = (
    "Descriptive data from community sensors and modelled weather. "
    "Not an official air-quality assessment and not health advice."
)
TIME_AXIS = "Time (Europe/Bucharest)"


def _fetch(path: str, **params: Any) -> dict[str, Any]:
    return ApiClient().get(path, **params)


fetch: Callable[..., dict[str, Any]] = st.cache_data(ttl=60, show_spinner=False)(_fetch)


def _utc_bounds(first: date, last: date) -> tuple[str, str]:
    """Local calendar days → inclusive UTC instants for the API."""
    start = datetime.combine(first, time.min, LOCAL_TZ)
    end = datetime.combine(last, time(23, 59, 59), LOCAL_TZ)
    return start.isoformat(), end.isoformat()


def _date_range(key: str, lo: date, hi: date, default_days: int | None) -> tuple[date, date]:
    start = max(lo, hi - timedelta(days=default_days - 1)) if default_days else lo
    picked = st.date_input(
        "Date range (local)", value=(start, hi), min_value=lo, max_value=hi, key=key
    )
    if isinstance(picked, tuple) and len(picked) == 2:
        return picked[0], picked[1]
    single = picked[0] if isinstance(picked, tuple) else picked
    return single, single


def _base(data: pd.DataFrame) -> alt.Chart:
    return alt.Chart(data).properties(height=280)


def _axis_config(chart: alt.Chart | alt.LayerChart | alt.VConcatChart) -> Any:
    return chart.configure_axis(
        gridColor="#e6e6e6", domainColor="#bdbdbd", labelColor="#666666", titleColor="#666666"
    ).configure_view(strokeWidth=0)


def _series_chart(
    data: pd.DataFrame, x: str, y: str, title: str, color: str, band: bool = False,
    tooltip: list[Any] | None = None,
) -> alt.LayerChart:
    """Line with an optional min–max band, a crosshair rule and a hover tooltip."""
    base = _base(data)
    layers: list[Any] = []
    if band:
        layers.append(
            base.mark_area(opacity=0.15, color=color).encode(
                x=alt.X(f"{x}:T", title=TIME_AXIS),
                y=alt.Y("min_value:Q", title=title),
                y2="max_value:Q",
            )
        )
    line = base.mark_line(strokeWidth=2, color=color).encode(
        x=alt.X(f"{x}:T", title=TIME_AXIS), y=alt.Y(f"{y}:Q", title=title)
    )
    hover = alt.selection_point(
        name=f"hover_{y}", fields=[x], nearest=True, on="pointerover", empty=False
    )
    points = base.mark_point(size=80, filled=True, color=color).encode(
        x=f"{x}:T",
        y=f"{y}:Q",
        opacity=alt.condition(hover, alt.value(1), alt.value(0)),
        tooltip=tooltip or [alt.Tooltip(f"{x}:T", format="%Y-%m-%d %H:%M"), f"{y}:Q"],
    ).add_params(hover)
    rule = base.mark_rule(color=NEUTRAL).encode(x=f"{x}:T").transform_filter(hover)
    return alt.layer(*layers, line, rule, points)


def header(freshness: dict[str, Any]) -> None:
    st.title("ClujAir Analytics")
    as_of = freshness["as_of"]
    st.info(
        f"**Batch data · as of {local_label(as_of)}** — from Gold run "
        f"`{freshness['gold_run_id']}`, covering {freshness['start_date']} to "
        f"{freshness['end_date']} (UTC days). Latest readings come from the batch layer, "
        "not a live feed.",
        icon="🗂️",
    )
    st.caption(DISCLAIMER)


def overview(metrics: list[dict[str, Any]], freshness: dict[str, Any]) -> None:
    sensors = fetch("/api/v1/sensors")["data"]
    latest = fetch("/api/v1/readings/latest")
    cols = st.columns(4)
    cols[0].metric("Sensors in catalogue", len(sensors))
    cols[1].metric("Metrics", len(metrics))
    cols[2].metric("Latest readings", latest["meta"]["count"])
    cols[3].metric("Days with data", max((m["days_with_data"] for m in metrics), default=0))
    st.caption(
        f"Latest-reading source: **{latest['meta']['source']}** · as of "
        f"{local_label(latest['meta']['as_of'])}"
    )

    names = [m["metric"] for m in metrics]
    metric = st.selectbox("Metric", names, index=names.index("pm10") if "pm10" in names else 0,
                          key="overview_metric")
    rows = [r for r in latest["data"] if r["metric"] == metric]
    described = {s["sensor_id"]: s.get("description") or "" for s in sensors}
    table = frame(rows, "observed_at_utc")
    if table.empty:
        st.warning("No latest readings for this metric.")
        return
    table.insert(1, "location", table["sensor_id"].map(described))
    table = table.rename(columns={"observed_at_utc": "observed (local)"})
    left, right = st.columns([3, 2])
    with left:
        st.dataframe(
            table[["sensor_id", "location", "value", "unit", "observed (local)", "quality_flags"]]
            .sort_values("value", ascending=False),
            hide_index=True,
            width="stretch",
        )
    with right:
        located = table.dropna(subset=["latitude", "longitude"])
        if not located.empty:
            st.map(located, latitude="latitude", longitude="longitude", size=60, color=AIR)
    stale = table[table["observed (local)"] < table["observed (local)"].max() - timedelta(hours=6)]
    if not stale.empty:
        st.caption(
            f"{len(stale)} sensor(s) stopped reporting {metric} more than 6 hours before the "
            "newest reading in this batch."
        )


def trends(metrics: list[dict[str, Any]]) -> None:
    names = [m["metric"] for m in metrics]
    c1, c2, c3 = st.columns([2, 3, 2])
    metric = c1.selectbox("Metric", names, index=names.index("pm10") if "pm10" in names else 0,
                          key="trend_metric")
    sensors = fetch("/api/v1/sensors", metric=metric)["data"]
    options = ["City-wide"] + [s["sensor_id"] for s in sensors]
    labels = {s["sensor_id"]: f"{s['sensor_id']} · {s.get('description') or ''}" for s in sensors}
    sensor = c2.selectbox("Sensor", options, format_func=lambda o: labels.get(o, o),
                          key="trend_sensor")
    granularity = c3.radio("Granularity", ["hour", "day"], horizontal=True, key="trend_gran")
    info = next(m for m in metrics if m["metric"] == metric)
    lo = parse_time(info["first_observation"])
    hi = parse_time(info["last_observation"])
    assert lo is not None and hi is not None
    first, last = _date_range(
        "trend_range", lo.astimezone(LOCAL_TZ).date(), hi.astimezone(LOCAL_TZ).date(),
        7 if granularity == "hour" else None,
    )
    start, end = _utc_bounds(first, last)
    body = fetch(
        "/api/v1/timeseries", metric=metric,
        sensor_id=None if sensor == "City-wide" else sensor,
        granularity=granularity, start=start, end=end, limit=5000,
    )
    data = frame(body["data"], "timestamp")
    if body["meta"]["truncated"]:
        st.warning("More than 5,000 points matched; narrow the date range to see all of them.")
    if data.empty:
        st.warning("No data for this selection.")
        return
    unit = data["unit"].dropna().iloc[0] if data["unit"].notna().any() else ""
    title = f"{metric} ({unit})" if unit else metric
    tooltip = [
        alt.Tooltip("timestamp:T", title="Time", format="%Y-%m-%d %H:%M"),
        alt.Tooltip("avg_value:Q", title="Average", format=".2f"),
        alt.Tooltip("min_value:Q", title="Min", format=".2f"),
        alt.Tooltip("max_value:Q", title="Max", format=".2f"),
        alt.Tooltip("reading_count:Q", title="Readings"),
    ]
    if sensor == "City-wide":
        tooltip.append(alt.Tooltip("sensor_coverage_pct:Q", title="Sensor coverage %"))
    st.altair_chart(
        _axis_config(_series_chart(data, "timestamp", "avg_value", title, AIR, True, tooltip)),
        width="stretch",
    )
    scope = "city-wide mean of sensor means" if sensor == "City-wide" else f"sensor {sensor}"
    st.caption(
        f"Line: {granularity}ly average ({scope}). Shaded band: minimum to maximum. "
        "Readings flagged out of range are excluded from these statistics."
    )
    with st.expander("Data table"):
        st.dataframe(data, hide_index=True, width="stretch")


def weather(metrics: list[dict[str, Any]]) -> None:
    names = [m["metric"] for m in metrics]
    c1, c2 = st.columns(2)
    metric = c1.selectbox("Air-quality metric", names,
                          index=names.index("pm10") if "pm10" in names else 0, key="wx_metric")
    variable = c2.selectbox("Weather variable", list(WEATHER_LABELS),
                            format_func=WEATHER_LABELS.get, key="wx_var")
    info = next(m for m in metrics if m["metric"] == metric)
    lo = parse_time(info["first_observation"])
    hi = parse_time(info["last_observation"])
    assert lo is not None and hi is not None
    first, last = _date_range(
        "wx_range", lo.astimezone(LOCAL_TZ).date(), hi.astimezone(LOCAL_TZ).date(), 7
    )
    start, end = _utc_bounds(first, last)
    body = fetch("/api/v1/weather-comparison", metric=metric, start=start, end=end, limit=5000)
    series = frame(body["data"]["series"], "hour_utc")
    if series.empty:
        st.warning("No hourly data for this selection.")
        return
    unit = series["unit"].dropna().iloc[0] if series["unit"].notna().any() else ""
    metric_title = f"{metric} ({unit})" if unit else metric
    missing = int((~series["weather_available"]).sum())
    if missing:
        st.caption(f"{missing} hour(s) have no weather record; the weather chart skips them.")

    # Two aligned charts on a shared time axis instead of one chart with two y-scales.
    top = _series_chart(series, "hour_utc", "avg_value", metric_title, AIR).properties(height=220)
    bottom = _series_chart(
        series.dropna(subset=[variable]), "hour_utc", variable, WEATHER_LABELS[variable], WEATHER
    ).properties(height=180)
    st.altair_chart(
        _axis_config(alt.vconcat(top, bottom).resolve_scale(x="shared")),
        width="stretch",
    )

    left, right = st.columns([3, 2])
    paired = series.dropna(subset=["avg_value", variable])
    with left:
        scatter = (
            alt.Chart(paired)
            .mark_circle(size=64, opacity=0.6, color=AIR, stroke="white", strokeWidth=1)
            .encode(
                x=alt.X(f"{variable}:Q", title=WEATHER_LABELS[variable]),
                y=alt.Y("avg_value:Q", title=metric_title),
                tooltip=[
                    alt.Tooltip("hour_utc:T", title="Hour", format="%Y-%m-%d %H:%M"),
                    alt.Tooltip(f"{variable}:Q", title=WEATHER_LABELS[variable], format=".1f"),
                    alt.Tooltip("avg_value:Q", title=metric_title, format=".2f"),
                ],
            )
            .properties(height=300)
        )
        st.altair_chart(_axis_config(scatter), width="stretch")
    with right:
        st.markdown("**Pearson correlation with each weather variable**")
        table = pd.DataFrame(body["data"]["correlations"])
        table["variable"] = table["variable"].map(WEATHER_LABELS)
        st.dataframe(
            table.rename(columns={"pearson_r": "r", "pairs": "hours"}),
            hide_index=True, width="stretch",
            column_config={
                "r": st.column_config.NumberColumn(format="%.2f"),
                "metric_mean": st.column_config.NumberColumn(f"mean {metric}", format="%.2f"),
                "variable_mean": st.column_config.NumberColumn("mean variable", format="%.2f"),
            },
        )
    for note in body["meta"]["notes"]:
        st.caption(note)


def quality(freshness: dict[str, Any]) -> None:
    age = freshness.get("age_seconds")
    cols = st.columns(4)
    cols[0].metric("Data as of", local_label(freshness["as_of"]).split(" (")[0])
    cols[1].metric("Age of newest reading", f"{age / 3600:.1f} h" if age is not None else "–")
    cols[2].metric("Gold run finished", local_label(freshness["gold_completed_at"]).split(" (")[0])
    cols[3].metric("Weather up to",
                   local_label(freshness["weather"]["last_observation"]).split(" (")[0])
    st.caption(
        f"Gold run `{freshness['gold_run_id']}` built from Silver run "
        f"`{freshness['silver_run_id']}` "
        f"(finished {local_label(freshness['silver_completed_at'])})."
    )

    report = fetch("/api/v1/quality")["data"]
    totals = report["totals"]
    cols = st.columns(5)
    cols[0].metric("Input records", f"{totals['input_rows']:,}")
    cols[1].metric("Invalid (quarantined)", f"{totals['quarantined_rows']:,}")
    duplicates = totals["exact_duplicates_removed"] + totals["conflicting_duplicates_removed"]
    cols[2].metric("Duplicates removed", f"{duplicates:,}")
    cols[3].metric("Out-of-range flags", f"{totals['out_of_range_count']:,}")
    cols[4].metric("Gaps over threshold", f"{totals['gaps_above_threshold']:,}")

    days = pd.DataFrame(report["days"])
    if days.empty:
        st.warning("No quality statistics in this Gold run.")
        return
    days["date"] = pd.to_datetime(days["date"])
    days["duplicates_removed"] = (
        days["exact_duplicates_removed"] + days["conflicting_duplicates_removed"]
    )
    issues = days.melt(
        id_vars="date",
        value_vars=["quarantined_rows", "duplicates_removed", "out_of_range_count",
                    "gaps_above_threshold"],
        var_name="issue", value_name="count",
    )
    labels = {
        "quarantined_rows": "Invalid records (quarantined)",
        "duplicates_removed": "Duplicates removed",
        "out_of_range_count": "Out-of-range readings (kept, flagged)",
        "gaps_above_threshold": "Gaps above threshold",
    }
    issues["issue"] = issues["issue"].map(labels)
    # Small multiples, one per issue type: different magnitudes, no shared y-scale.
    bars = (
        alt.Chart(issues)
        .mark_bar(color=AIR, cornerRadiusTopLeft=2, cornerRadiusTopRight=2)
        .encode(
            x=alt.X("yearmonthdate(date):O", title="Date (UTC)",
                    axis=alt.Axis(labelAngle=-45, format="%m-%d")),
            y=alt.Y("count:Q", title=None),
            tooltip=[alt.Tooltip("date:T", format="%Y-%m-%d"), "issue:N", "count:Q"],
        )
        .properties(height=140)
        .facet(row=alt.Row("issue:N", title=None, header=alt.Header(labelAngle=0,
                                                                     labelAlign="left")))
        .resolve_scale(y="independent")
    )
    left, right = st.columns([3, 2])
    with left:
        st.markdown("**Issues per day**")
        st.altair_chart(_axis_config(bars), width="stretch")
    with right:
        st.markdown("**Coverage per day**")
        coverage = alt.Chart(days).mark_bar(color=AIR).encode(
            x=alt.X("hourly_coverage_pct:Q", title="Hours with data (%)",
                    scale=alt.Scale(domain=[0, 100])),
            y=alt.Y("yearmonthdate(date):O", title=None, axis=alt.Axis(format="%m-%d")),
            tooltip=[alt.Tooltip("date:T", format="%Y-%m-%d"), "hourly_coverage_pct:Q",
                     "active_sensors:Q", "weather_hours:Q", "maximum_gap_minutes:Q"],
        )
        st.altair_chart(_axis_config(coverage), width="stretch")
    st.markdown("**Data availability per metric**")
    availability = frame(freshness["metrics"], "first_observation", "last_observation")
    st.dataframe(availability, hide_index=True, width="stretch")
    with st.expander("Daily quality table"):
        st.dataframe(days, hide_index=True, width="stretch")


def main() -> None:
    st.set_page_config(page_title="ClujAir Analytics", page_icon="🌬️", layout="wide")
    with st.sidebar:
        st.caption(f"API: `{ApiClient().base_url}`")
        if st.button("Refresh data"):
            st.cache_data.clear()
    try:
        freshness = fetch("/api/v1/freshness")["data"]
        metrics = fetch("/api/v1/metrics")["data"]
    except ApiError as error:
        st.title("ClujAir Analytics")
        st.error(f"The batch data is not available: {error}")
        st.caption("Start the API and publish a Gold run (`python -m clujair gold`).")
        return
    header(freshness)
    if not metrics:
        st.warning("The Gold run contains no metrics.")
        return
    views = st.tabs(
        ["Overview", "Historical trends", "Weather comparison", "Data quality & freshness"]
    )
    renderers: list[Callable[[], None]] = [
        lambda: overview(metrics, freshness),
        lambda: trends(metrics),
        lambda: weather(metrics),
        lambda: quality(freshness),
    ]
    for view, render in zip(views, renderers, strict=True):
        with view:
            try:
                render()
            except ApiError as error:
                st.error(str(error))


main()
