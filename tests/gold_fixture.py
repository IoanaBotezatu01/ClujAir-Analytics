"""Write a small, deterministic Gold run laid out exactly like the MinIO bucket.

Two UTC days (2026-12-01 and 2026-12-02), two sensors, metrics ``pm10`` and
``temperature``. Sensor ``s1`` reads pm10 = 10 + hour; ``s2`` reads 20 + hour, except one
out-of-range reading that is counted but excluded from statistics. City weather
temperature is hour / 2, so pm10 and temperature correlate perfectly within the
fixture. ``s2`` has no data on the second day, which halves city coverage.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

RUN_ID = "20261203T000000Z-fixture"
PREFIX = f"gold/runs/{RUN_ID}/"
DAYS = (date(2026, 12, 1), date(2026, 12, 2))
UNITS = {"pm10": "µg/m³", "temperature": "°C"}
TS = pa.timestamp("us", tz="UTC")


def _value(sensor: str, metric: str, hour: int) -> float:
    base = 10.0 if sensor == "s1" else 20.0
    return base + hour if metric == "pm10" else base / 2 + hour / 4


def _sensor_hourly() -> list[dict[str, Any]]:
    rows = []
    for day in DAYS:
        for hour in range(24):
            moment = datetime(day.year, day.month, day.day, hour, tzinfo=UTC)
            for sensor in ("s1", "s2"):
                if sensor == "s2" and day == DAYS[1]:
                    continue
                for metric in ("pm10", "temperature"):
                    value = _value(sensor, metric, hour)
                    flagged = sensor == "s2" and metric == "pm10" and hour == 5 and day == DAYS[0]
                    rows.append(
                        {
                            "date": day.isoformat(),
                            "hour_utc": moment,
                            "sensor_id": sensor,
                            "metric": metric,
                            "unit": UNITS[metric],
                            "reading_count": 2 if flagged else 1,
                            "flagged_count": 1 if flagged else 0,
                            "avg_value": value,
                            "min_value": value,
                            "max_value": value,
                        }
                    )
    return rows


def _group(rows: list[dict[str, Any]], keys: tuple[str, ...]) -> dict[tuple[Any, ...], list[Any]]:
    groups: dict[tuple[Any, ...], list[Any]] = {}
    for row in rows:
        groups.setdefault(tuple(row[key] for key in keys), []).append(row)
    return groups


def build_rows() -> dict[str, list[dict[str, Any]]]:
    hourly = _sensor_hourly()
    sensor_daily = []
    for (day, sensor, metric), items in _group(hourly, ("date", "sensor_id", "metric")).items():
        sensor_daily.append(
            {
                "date": day,
                "sensor_id": sensor,
                "metric": metric,
                "unit": UNITS[metric],
                "reading_count": sum(i["reading_count"] for i in items),
                "flagged_count": sum(i["flagged_count"] for i in items),
                "avg_value": sum(i["avg_value"] for i in items) / len(items),
                "min_value": min(i["min_value"] for i in items),
                "max_value": max(i["max_value"] for i in items),
                "hours_covered": len(items),
            }
        )

    def city(source: list[dict[str, Any]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
        result = []
        for key, items in _group(source, keys).items():
            row = dict(zip(keys, key, strict=True))
            row.update(
                unit=UNITS[row["metric"]],
                reading_count=sum(i["reading_count"] for i in items),
                flagged_count=sum(i["flagged_count"] for i in items),
                sensor_count=len(items),
                avg_value=sum(i["avg_value"] for i in items) / len(items),
                min_value=min(i["min_value"] for i in items),
                max_value=max(i["max_value"] for i in items),
                sensors_known=2,
                sensor_coverage_pct=len(items) * 50.0,
            )
            if "hour_utc" not in keys:
                row["hours_covered"] = 24
            result.append(row)
        return result

    city_hourly = city(hourly, ("date", "hour_utc", "metric"))
    city_daily = city(sensor_daily, ("date", "metric"))
    weather_comparison = []
    for row in city_hourly:
        hour = row["hour_utc"].hour
        weather_comparison.append(
            {
                **{k: row[k] for k in ("date", "hour_utc", "metric", "unit", "avg_value",
                                        "min_value", "max_value", "sensor_count",
                                        "reading_count")},
                "temperature_c": hour / 2,
                "relative_humidity_pct": 80.0 - hour,
                "precipitation_mm": 0.0,
                "wind_speed_kmh": 5.0 + (hour % 3),
                "wind_direction_deg": 180.0,
                "weather_available": True,
            }
        )
    quality = []
    for index, day in enumerate(DAYS):
        quality.append(
            {
                "date": day.isoformat(),
                "input_rows": 100 - index * 50,
                "accepted_before_dedup": 98 - index * 50,
                "missing_field_count": 1,
                "invalid_value_count": 1 - index,
                "invalid_timestamp_count": 0,
                "invalid_position_count": 0,
                "quarantined_rows": 2 - index,
                "unknown_metric_count": 0,
                "out_of_range_count": 1 - index,
                "exact_duplicates_removed": 2,
                "conflicting_duplicates_removed": index,
                "silver_rows": 96 - index * 50,
                "active_sensors": 2 - index,
                "covered_hours": 24,
                "first_observation": datetime(day.year, day.month, day.day, 0, tzinfo=UTC),
                "last_observation": datetime(day.year, day.month, day.day, 23, tzinfo=UTC),
                "maximum_gap_minutes": 60.0 + 30 * index,
                "gaps_above_threshold": index,
                "hourly_coverage_pct": 100.0,
                "gap_threshold_minutes": 60,
                "weather_hours": 24,
            }
        )
    last = datetime(2026, 12, 2, 23, tzinfo=UTC)
    s2_last = datetime(2026, 12, 1, 23, tzinfo=UTC)
    latest = [
        {
            "sensor_id": sensor,
            "metric": metric,
            "unit": UNITS[metric],
            "observed_at_utc": last if sensor == "s1" else s2_last,
            "value": _value(sensor, metric, 23),
            "latitude": 46.77,
            "longitude": 23.62 if sensor == "s1" else 23.60,
            "quality_flags": [],
        }
        for sensor in ("s1", "s2")
        for metric in ("pm10", "temperature")
    ]
    sensors = [
        {
            "sensor_id": sensor,
            "latitude": 46.77,
            "longitude": 23.62 if sensor == "s1" else 23.60,
            "sensor_type": "3",
            "description": "Centru" if sensor == "s1" else "Mănăștur",
            "comments": "",
            "status": "ACTIVE",
            "snapshot_date": "2026-12-02",
            "metrics": ["pm10", "temperature"],
            "first_observation": datetime(2026, 12, 1, tzinfo=UTC),
            "last_observation": last if sensor == "s1" else s2_last,
            "reading_count": 96 if sensor == "s1" else 49,
        }
        for sensor in ("s1", "s2")
    ]
    availability = [
        {
            "metric": metric,
            "unit": UNITS[metric],
            "first_observation": datetime(2026, 12, 1, tzinfo=UTC),
            "last_observation": last,
            "reading_count": 73 if metric == "pm10" else 72,
            "flagged_count": 1 if metric == "pm10" else 0,
            "sensor_count": 2,
            "days_with_data": 2,
        }
        for metric in ("pm10", "temperature")
    ]
    return {
        "sensor_hourly": hourly,
        "sensor_daily": sensor_daily,
        "city_hourly": city_hourly,
        "city_daily": city_daily,
        "weather_comparison": weather_comparison,
        "quality": quality,
        "latest_readings": latest,
        "sensors": sensors,
        "availability": availability,
    }


def _table(rows: list[dict[str, Any]]) -> pa.Table:
    table = pa.Table.from_pylist(rows)
    fields = [
        pa.field(f.name, TS) if pa.types.is_timestamp(f.type) else f for f in table.schema
    ]
    return table.cast(pa.schema(fields))


def manifest(datasets: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    return {
        "version": 1,
        "status": "ok",
        "run_id": RUN_ID,
        "prefix": PREFIX,
        "silver": {
            "run_id": "20261202T235900Z-silverfx",
            "completed_at": "2026-12-02T23:59:00+00:00",
        },
        "start_date": DAYS[0].isoformat(),
        "end_date": DAYS[1].isoformat(),
        "datasets": {name: {"rows": len(rows)} for name, rows in datasets.items()},
        "freshness": {
            "as_of": "2026-12-02T23:00:00+00:00",
            "measurements": {
                "first_observation": "2026-12-01T00:00:00+00:00",
                "last_observation": "2026-12-02T23:00:00+00:00",
            },
            "weather": {
                "first_observation": "2026-12-01T00:00:00+00:00",
                "last_observation": "2026-12-02T23:00:00+00:00",
                "hours": 48,
            },
        },
        "as_of": "2026-12-02T23:00:00+00:00",
        "completed_at": "2026-12-03T00:00:00+00:00",
    }


def write_gold_fixture(root: Path) -> Path:
    """Write the fixture under ``root/gold`` and return ``root``."""
    datasets = build_rows()
    run = root / PREFIX
    for name, rows in datasets.items():
        table = _table(rows)
        if "date" in table.schema.names and name != "sensors":
            for day in sorted({row["date"] for row in rows}):
                part = table.filter(pc.equal(table["date"], day)).drop_columns(["date"])
                target = run / name / f"date={day}"
                target.mkdir(parents=True, exist_ok=True)
                pq.write_table(part, target / "part-00000.parquet")
        else:
            (run / name).mkdir(parents=True, exist_ok=True)
            pq.write_table(table, run / name / "part-00000.parquet")
    body = json.dumps(manifest(datasets), indent=2)
    (run / "manifest.json").write_text(body, encoding="utf-8")
    (root / "gold" / "latest.json").write_text(body, encoding="utf-8")
    return root

