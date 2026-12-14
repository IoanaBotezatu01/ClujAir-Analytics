"""Gold aggregation rules, checked with a local Spark session.

Skipped on hosts without PySpark/Java. Run inside the project's Spark image:

    docker run --rm -u root -v "${PWD}/src:/opt/clujair/src:ro" `
      -v "${PWD}/tests:/opt/clujair/tests:ro" -w /tmp --entrypoint sh clujair-spark:3.5.10 -c `
      'export PYTHONPATH=/opt/clujair/src:/opt/spark/python:$(ls /opt/spark/python/lib/py4j-*.zip);
       uv pip install -q --python /opt/clujair/venv/bin/python pytest==9.0.2 &&
       python -m pytest -q -p no:cacheprovider /opt/clujair/tests/test_gold_spark.py'
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("pyspark")

from pyspark.sql import SparkSession  # noqa: E402

from clujair.processing.gold import (  # noqa: E402
    GOLD_DATASETS,
    build_gold,
    silver_schemas,
    summarize,
    write_gold,
)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    # Spark's local session runs in UTC, so naive UTC wall-clock values are exact.
    return datetime(2026, 12, day, hour, minute)


@pytest.fixture(scope="module")
def spark() -> Any:
    session = (
        SparkSession.builder.master("local[2]")
        .appName("gold-test")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    yield session
    session.stop()


def measurement(
    sensor: str, when: datetime, metric: str, value: float, flags: list[str] | None = None
) -> tuple[Any, ...]:
    return (sensor, when, metric, value, "µg/m³", 46.77, 23.6, flags or [], when.date().isoformat())


@pytest.fixture(scope="module")
def gold(spark: Any) -> dict[str, Any]:
    schemas = silver_schemas()
    rows = [
        # Hour 08 on Dec 1: s1 reports twice (10, 20) and s2 once (40); s2 also has an
        # out-of-range reading that must be counted but not aggregated.
        measurement("s1", at(1, 8, 0), "pm10", 10.0),
        measurement("s1", at(1, 8, 30), "pm10", 20.0),
        measurement("s2", at(1, 8, 10), "pm10", 40.0),
        measurement("s2", at(1, 8, 20), "pm10", 5000.0, ["out_of_range"]),
        # Hour 09: only s1, so city coverage is 1 of 2 known pm10 sensors.
        measurement("s1", at(1, 9, 0), "pm10", 30.0),
        # Dec 2, an hour without weather.
        measurement("s1", at(2, 0, 0), "pm10", 12.0),
        measurement("s3", at(2, 0, 0), "noise", 55.0),
    ]
    weather = [
        (at(1, 8), 46.7712, 23.6236, 3.0, 80.0, 0.0, 5.0, 180.0, "2026-12-01"),
        (at(1, 9), 46.7712, 23.6236, 4.0, 75.0, 0.2, 6.0, 190.0, "2026-12-01"),
    ]
    sensors = [
        ("s1", 46.77, 23.6, "3", "old name", "", "ACTIVE", "2026-11-30"),
        ("s1", 46.77, 23.6, "3", "Centru", "", "ACTIVE", "2026-12-01"),
        ("s2", 46.78, 23.5, "3", "Mănăștur", "", "ACTIVE", "2026-12-01"),
        ("s9", 46.70, 23.5, "3", "never reported", "", "INACTIVE", "2026-12-01"),
    ]
    quality_schema = schemas["quality"]
    quality_row = {field.name: 0 for field in quality_schema.fields}
    quality_row.update(
        observed_date="2026-12-01", first_observation=None, last_observation=None,
        maximum_gap_minutes=None, hourly_coverage_pct=8.3, silver_rows=5, input_rows=6,
    )
    silver = {
        "measurements": spark.createDataFrame(rows, schemas["measurements"]),
        "weather": spark.createDataFrame(weather, schemas["weather"]),
        "sensors": spark.createDataFrame(sensors, schemas["sensors"]),
        "quality": spark.createDataFrame(
            [tuple(quality_row[f.name] for f in quality_schema.fields)], quality_schema
        ),
    }
    datasets = build_gold(silver)
    return {"datasets": datasets, "silver": silver}


def collect(frame: Any, **where: Any) -> list[dict[str, Any]]:
    rows = [row.asDict() for row in frame.collect()]
    return [r for r in rows if all(r[k] == v for k, v in where.items())]


def test_sensor_hourly_excludes_flagged_values_but_counts_them(gold: dict[str, Any]) -> None:
    (s2,) = collect(gold["datasets"]["sensor_hourly"], sensor_id="s2", metric="pm10")
    assert s2["reading_count"] == 2
    assert s2["flagged_count"] == 1
    assert (s2["avg_value"], s2["min_value"], s2["max_value"]) == (40.0, 40.0, 40.0)
    (s1,) = collect(gold["datasets"]["sensor_hourly"], sensor_id="s1", hour_utc=at(1, 8))
    assert (s1["avg_value"], s1["reading_count"], s1["date"]) == (15.0, 2, "2026-12-01")


def test_city_hourly_weights_sensors_equally_and_reports_coverage(gold: dict[str, Any]) -> None:
    city = gold["datasets"]["city_hourly"]
    (h8,) = collect(city, metric="pm10", hour_utc=at(1, 8))
    assert h8["avg_value"] == pytest.approx((15.0 + 40.0) / 2)  # not (10+20+40)/3
    assert (h8["min_value"], h8["max_value"]) == (10.0, 40.0)
    assert (h8["reading_count"], h8["flagged_count"], h8["sensor_count"]) == (4, 1, 2)
    assert (h8["sensors_known"], h8["sensor_coverage_pct"]) == (2, 100.0)
    (h9,) = collect(city, metric="pm10", hour_utc=at(1, 9))
    assert h9["sensor_coverage_pct"] == 50.0


def test_daily_aggregates(gold: dict[str, Any]) -> None:
    (day,) = collect(gold["datasets"]["city_daily"], metric="pm10", date="2026-12-01")
    # s1 day mean = (10+20+30)/3 = 20, s2 day mean = 40.
    assert day["avg_value"] == pytest.approx(30.0)
    assert (day["hours_covered"], day["sensor_count"], day["reading_count"]) == (2, 2, 5)
    (s1,) = collect(gold["datasets"]["sensor_daily"], sensor_id="s1", date="2026-12-01")
    assert (s1["hours_covered"], s1["avg_value"]) == (2, 20.0)


def test_weather_join_is_by_utc_hour_and_keeps_unmatched_hours(gold: dict[str, Any]) -> None:
    joined = gold["datasets"]["weather_comparison"]
    (h8,) = collect(joined, metric="pm10", hour_utc=at(1, 8))
    assert (h8["temperature_c"], h8["weather_available"]) == (3.0, True)
    (night,) = collect(joined, metric="pm10", hour_utc=at(2, 0))
    assert night["weather_available"] is False and night["temperature_c"] is None
    assert joined.count() == gold["datasets"]["city_hourly"].count()


def test_latest_sensors_quality_and_availability(gold: dict[str, Any]) -> None:
    d = gold["datasets"]
    (latest,) = collect(d["latest_readings"], sensor_id="s2", metric="pm10")
    assert latest["value"] == 5000.0 and latest["quality_flags"] == ["out_of_range"]
    sensors = {r["sensor_id"]: r for r in collect(d["sensors"])}
    assert sensors["s1"]["description"] == "Centru"  # newest snapshot wins
    assert sensors["s9"]["metrics"] == [] and sensors["s9"]["reading_count"] == 0
    assert sensors["s3"]["description"] is None and sensors["s3"]["metrics"] == ["noise"]
    quality = {r["date"]: r for r in collect(d["quality"])}
    assert quality["2026-12-01"]["weather_hours"] == 2
    (pm10,) = collect(d["availability"], metric="pm10")
    assert (pm10["reading_count"], pm10["flagged_count"], pm10["days_with_data"]) == (6, 1, 2)


def test_write_and_summarize(gold: dict[str, Any], tmp_path: Path, spark: Any) -> None:
    counts = write_gold(gold["datasets"], tmp_path)
    assert set(counts) == set(GOLD_DATASETS)
    assert sorted(p.name for p in (tmp_path / "city_hourly").iterdir() if p.is_dir()) == [
        "date=2026-12-01", "date=2026-12-02",
    ]
    reread = spark.read.parquet(str(tmp_path / "city_hourly"))
    assert reread.count() == counts["city_hourly"]
    summary = summarize(gold["datasets"], gold["silver"])
    assert summary["as_of"] == datetime(2026, 12, 2, tzinfo=UTC).isoformat()
    assert summary["weather"]["hours"] == 2
    assert set(summary["measurements"]["metrics"]) == {"pm10", "noise"}
