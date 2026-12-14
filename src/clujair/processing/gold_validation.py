"""Read the published Gold run back and print a human-checkable validation report."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pyarrow.dataset as ds

from clujair.api.gold_store import GoldStore

REQUIRED = ("city_hourly", "city_daily", "weather_comparison", "quality", "availability")


def _fmt(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.2f}"
    if value is None:
        return "-"
    return str(value)


def _table(rows: list[dict[str, Any]], columns: list[str], emit: Callable[[str], None]) -> None:
    if not rows:
        emit("    (no rows)")
        return
    cells = [[_fmt(row.get(c)) for c in columns] for row in rows]
    widths = [max(len(c), *(len(r[i]) for r in cells)) for i, c in enumerate(columns)]
    emit("    " + "  ".join(c.ljust(w) for c, w in zip(columns, widths, strict=True)))
    for row in cells:
        emit("    " + "  ".join(v.ljust(w) for v, w in zip(row, widths, strict=True)))


def validate_gold(store: GoldStore, emit: Callable[[str], None] = print) -> list[str]:
    """Print counts, trends, weather joins and quality; return the problems found."""
    manifest = store.manifest(refresh=True)
    problems: list[str] = []
    emit(f"Gold run {manifest.run_id} from Silver run {manifest.silver_run_id}")
    emit(f"  range {manifest.start_date} .. {manifest.end_date}, as_of {manifest.as_of}")
    emit(f"  completed {manifest.completed_at}; store {store.description}\n")

    emit("Record counts (manifest vs. read back):")
    for name, expected in sorted(manifest.datasets.items()):
        actual = store.count(name)
        status = "ok" if actual == expected else "MISMATCH"
        emit(f"    {name:<20} {expected:>9} {actual:>9}  {status}")
        if actual != expected:
            problems.append(f"{name}: manifest says {expected} rows, read {actual}")
        if name in REQUIRED and actual == 0:
            problems.append(f"{name} is empty")

    metrics = store.rows("availability", sort=[("metric", "ascending")])
    emit("\nAvailability per metric:")
    _table(
        metrics,
        ["metric", "unit", "first_observation", "last_observation", "reading_count",
         "sensor_count", "days_with_data", "flagged_count"],
        emit,
    )

    trend_metric = next((m["metric"] for m in metrics if m["metric"] == "pm10"), None)
    trend_metric = trend_metric or (metrics[0]["metric"] if metrics else None)
    if trend_metric is not None:
        last = manifest.end_date
        first = max(manifest.start_date, last - timedelta(days=6))
        daily = store.rows(
            "city_daily",
            dates=(first, last),
            where=ds.field("metric") == trend_metric,
            sort=[("date", "ascending")],
        )
        emit(f"\nSample historical trend: city-level daily {trend_metric}, last 7 days:")
        _table(
            daily,
            ["date", "avg_value", "min_value", "max_value", "reading_count", "sensor_count",
             "sensor_coverage_pct", "hours_covered"],
            emit,
        )
        joined = store.rows(
            "weather_comparison",
            dates=(last, last),
            where=ds.field("metric") == trend_metric,
            sort=[("hour_utc", "ascending")],
        )
        matched = sum(1 for row in joined if row["weather_available"])
        emit(
            f"\nSample weather join on {last} ({trend_metric}): "
            f"{matched}/{len(joined)} hours have weather"
        )
        _table(
            joined[:6],
            ["hour_utc", "avg_value", "sensor_count", "temperature_c", "relative_humidity_pct",
             "precipitation_mm", "wind_speed_kmh"],
            emit,
        )
        if joined and not matched:
            problems.append(f"No weather matched {trend_metric} hours on {last}")

    quality = store.rows("quality", sort=[("date", "ascending")])
    emit("\nQuality statistics per day:")
    _table(
        quality,
        ["date", "input_rows", "silver_rows", "quarantined_rows", "exact_duplicates_removed",
         "conflicting_duplicates_removed", "out_of_range_count", "active_sensors",
         "hourly_coverage_pct", "maximum_gap_minutes", "gaps_above_threshold", "weather_hours"],
        emit,
    )
    if problems:
        emit("\nPROBLEMS:")
        for problem in problems:
            emit(f"  - {problem}")
    else:
        emit("\nGold validation passed.")
    return problems
