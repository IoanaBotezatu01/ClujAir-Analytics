"""Silver to Gold Spark batch job.

The driver resolves ``silver/latest.json``, stages that run's Parquet on the shared
Docker volume, lets Spark build the analytics datasets, uploads them under an isolated
``gold/runs/<run-id>/`` prefix and finally repoints ``gold/latest.json``.

Aggregation rules (documented in docs/GOLD.md):

* Values flagged ``out_of_range`` are counted in ``flagged_count`` but excluded from
  averages, minima and maxima. They remain untouched in Silver.
* City averages weight every reporting sensor equally: they are the mean of the
  per-sensor means for the period, so a sensor that reports every minute does not
  dominate one that reports hourly.
* Sensor coverage is the share of sensors that reported the metric in the period,
  relative to all sensors that reported that metric anywhere in the processed range.
* Weather is city-level context from one reference point, joined on the UTC hour.
  The comparison series is descriptive; it carries no causal interpretation.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import boto3

GOLD_VERSION = 1
SILVER_DATASETS = ("measurements", "weather", "sensors", "quality")
PARTITIONED_DATASETS = (
    "sensor_hourly",
    "sensor_daily",
    "city_hourly",
    "city_daily",
    "weather_comparison",
    "quality",
)
SINGLE_FILE_DATASETS = ("latest_readings", "sensors", "availability")
GOLD_DATASETS = PARTITIONED_DATASETS + SINGLE_FILE_DATASETS
WEATHER_COLUMNS = (
    "temperature_c",
    "relative_humidity_pct",
    "precipitation_mm",
    "wind_speed_kmh",
    "wind_direction_deg",
)


def resolve_silver(client: Any, bucket: str) -> dict[str, Any]:
    """Return the published Silver manifest that Gold must be built from."""
    body = client.get_object(Bucket=bucket, Key="silver/latest.json")["Body"].read()
    manifest: dict[str, Any] = json.loads(body)
    if manifest.get("version") != 1 or manifest.get("status") != "ok":
        raise ValueError("silver/latest.json does not describe a successful version 1 run")
    if not str(manifest.get("prefix", "")).startswith("silver/runs/"):
        raise ValueError("silver/latest.json has an unexpected prefix")
    return manifest


def stage_silver(client: Any, bucket: str, prefix: str, target: Path) -> dict[str, int]:
    """Download the Silver datasets Gold needs and return the file count per dataset."""
    counts = dict.fromkeys(SILVER_DATASETS, 0)
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for item in page.get("Contents", []):
            relative = item["Key"][len(prefix) :]
            dataset = relative.split("/", 1)[0]
            name = relative.rsplit("/", 1)[-1]
            if dataset not in counts or not name.endswith(".parquet"):
                continue
            path = target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            client.download_file(bucket, item["Key"], str(path))
            counts[dataset] += 1
    if not counts["measurements"]:
        raise ValueError(f"Silver run {prefix} contains no measurement Parquet files")
    return counts


def silver_schemas() -> dict[str, Any]:
    """Explicit read schemas so empty Silver datasets still load as empty frames."""
    from pyspark.sql.types import (
        ArrayType,
        DoubleType,
        IntegerType,
        LongType,
        StringType,
        StructField,
        StructType,
        TimestampType,
    )

    def fields(spec: str) -> list[StructField]:
        kinds = {
            "s": StringType(),
            "d": DoubleType(),
            "t": TimestampType(),
            "l": LongType(),
            "i": IntegerType(),
        }
        result = []
        for token in spec.split():
            name, kind = token.split(":")
            result.append(
                StructField(name, ArrayType(StringType()) if kind == "a" else kinds[kind])
            )
        return result

    return {
        "measurements": StructType(
            fields(
                "sensor_id:s observed_at_utc:t metric:s value:d unit:s latitude:d longitude:d "
                "quality_flags:a observed_date:s"
            )
        ),
        "weather": StructType(
            fields(
                "observed_at_utc:t latitude:d longitude:d temperature_c:d "
                "relative_humidity_pct:d precipitation_mm:d wind_speed_kmh:d "
                "wind_direction_deg:d observed_date:s"
            )
        ),
        "sensors": StructType(
            fields(
                "sensor_id:s latitude:d longitude:d sensor_type:s description:s comments:s "
                "status:s observed_date:s"
            )
        ),
        "quality": StructType(
            fields(
                "input_rows:l accepted_before_dedup:l missing_field_count:l "
                "invalid_value_count:l invalid_timestamp_count:l invalid_position_count:l "
                "quarantined_rows:l unknown_metric_count:l out_of_range_count:l "
                "exact_duplicates_removed:l conflicting_duplicates_removed:l silver_rows:l "
                "active_sensors:l covered_hours:l first_observation:t last_observation:t "
                "maximum_gap_minutes:d gaps_above_threshold:l hourly_coverage_pct:d "
                "gap_threshold_minutes:i observed_date:s"
            )
        ),
    }


def load_silver(spark: Any, root: Path) -> dict[str, Any]:
    """Read staged Silver Parquet with fixed schemas; missing datasets become empty."""
    from pyspark.sql import functions as f

    frames = {}
    for name, schema in silver_schemas().items():
        path = root / name
        if path.exists() and any(path.rglob("*.parquet")):
            frame = spark.read.schema(schema).parquet(str(path))
        else:
            frame = spark.createDataFrame([], schema)
        frames[name] = frame.withColumn("observed_date", f.col("observed_date").cast("string"))
    return frames


def build_gold(silver: dict[str, Any]) -> dict[str, Any]:
    """Return every Gold dataset as a Spark DataFrame. Pure transformation, no I/O."""
    from pyspark.sql import Window
    from pyspark.sql import functions as f

    flagged = f.array_contains(f.coalesce("quality_flags", f.array()), "out_of_range")
    measurements = (
        silver["measurements"]
        .withColumn("_flagged", flagged)
        .withColumn("_usable", f.when(~f.col("_flagged"), f.col("value")))
        .withColumn("hour_utc", f.date_trunc("hour", "observed_at_utc"))
        .withColumn("date", f.date_format("observed_at_utc", "yyyy-MM-dd"))
    )

    def stats(*keys: str) -> Any:
        return measurements.groupBy(*keys).agg(
            f.first("unit", ignorenulls=True).alias("unit"),
            f.count("*").alias("reading_count"),
            f.sum(f.col("_flagged").cast("long")).alias("flagged_count"),
            f.avg("_usable").alias("avg_value"),
            f.min("_usable").alias("min_value"),
            f.max("_usable").alias("max_value"),
            f.countDistinct("hour_utc").alias("hours_covered"),
        )

    sensor_hourly = stats("date", "hour_utc", "sensor_id", "metric").drop("hours_covered")
    sensor_daily = stats("date", "sensor_id", "metric")

    known = measurements.groupBy("metric").agg(f.countDistinct("sensor_id").alias("sensors_known"))

    def city(sensor_level: Any, keys: list[str]) -> Any:
        hours = (
            measurements.groupBy(*keys).agg(f.countDistinct("hour_utc").alias("hours_covered"))
            if "hour_utc" not in keys
            else None
        )
        result = (
            sensor_level.groupBy(*keys)
            .agg(
                f.first("unit", ignorenulls=True).alias("unit"),
                f.sum("reading_count").alias("reading_count"),
                f.sum("flagged_count").alias("flagged_count"),
                f.countDistinct("sensor_id").alias("sensor_count"),
                # Mean of sensor means: every reporting sensor carries equal weight.
                f.avg("avg_value").alias("avg_value"),
                f.min("min_value").alias("min_value"),
                f.max("max_value").alias("max_value"),
            )
            .join(known, "metric")
            .withColumn(
                "sensor_coverage_pct",
                f.round(f.col("sensor_count") * 100.0 / f.col("sensors_known"), 2),
            )
        )
        return result.join(hours, keys) if hours is not None else result

    city_hourly = city(sensor_hourly, ["date", "hour_utc", "metric"])
    city_daily = city(sensor_daily, ["date", "metric"])

    weather_hourly = (
        silver["weather"]
        .withColumn("hour_utc", f.date_trunc("hour", "observed_at_utc"))
        .groupBy("hour_utc")
        # One reference point; averaging keeps the join one-to-one if that ever changes.
        .agg(*[f.avg(name).alias(name) for name in WEATHER_COLUMNS])
    )
    weather_comparison = (
        city_hourly.select(
            "date",
            "hour_utc",
            "metric",
            "unit",
            "avg_value",
            "min_value",
            "max_value",
            "sensor_count",
            "reading_count",
        )
        .join(weather_hourly, "hour_utc", "left")
        .withColumn("weather_available", f.col("temperature_c").isNotNull())
    )

    weather_days = (
        silver["weather"]
        .groupBy(f.col("observed_date").alias("date"))
        .agg(f.countDistinct(f.date_trunc("hour", "observed_at_utc")).alias("weather_hours"))
    )
    quality = (
        silver["quality"]
        .withColumnRenamed("observed_date", "date")
        .join(weather_days, "date", "full")
        .fillna(0, subset=["weather_hours"])
    )

    latest_order = Window.partitionBy("sensor_id", "metric").orderBy(
        f.col("observed_at_utc").desc()
    )
    latest_readings = (
        measurements.withColumn("_rank", f.row_number().over(latest_order))
        .filter("_rank = 1")
        .select(
            "sensor_id",
            "metric",
            "unit",
            "observed_at_utc",
            "value",
            "latitude",
            "longitude",
            f.coalesce("quality_flags", f.array().cast("array<string>")).alias("quality_flags"),
        )
    )

    activity = measurements.groupBy("sensor_id").agg(
        f.sort_array(f.collect_set("metric")).alias("metrics"),
        f.min("observed_at_utc").alias("first_observation"),
        f.max("observed_at_utc").alias("last_observation"),
        f.count("*").alias("reading_count"),
    )
    snapshot_order = Window.partitionBy("sensor_id").orderBy(f.col("observed_date").desc())
    catalogue = (
        silver["sensors"]
        .withColumn("_rank", f.row_number().over(snapshot_order))
        .filter("_rank = 1")
        .drop("_rank")
        .withColumnRenamed("observed_date", "snapshot_date")
    )
    sensors = (
        catalogue.join(activity, "sensor_id", "full")
        .withColumn("metrics", f.coalesce("metrics", f.array().cast("array<string>")))
        .fillna(0, subset=["reading_count"])
    )

    availability = measurements.groupBy("metric").agg(
        f.first("unit", ignorenulls=True).alias("unit"),
        f.min("observed_at_utc").alias("first_observation"),
        f.max("observed_at_utc").alias("last_observation"),
        f.count("*").alias("reading_count"),
        f.sum(f.col("_flagged").cast("long")).alias("flagged_count"),
        f.countDistinct("sensor_id").alias("sensor_count"),
        f.countDistinct("date").alias("days_with_data"),
    )

    return {
        "sensor_hourly": sensor_hourly,
        "sensor_daily": sensor_daily,
        "city_hourly": city_hourly,
        "city_daily": city_daily,
        "weather_comparison": weather_comparison,
        "quality": quality,
        "latest_readings": latest_readings,
        "sensors": sensors,
        "availability": availability,
    }


SORT_KEYS = {
    "sensor_hourly": ["metric", "sensor_id", "hour_utc"],
    "sensor_daily": ["metric", "sensor_id"],
    "city_hourly": ["metric", "hour_utc"],
    "city_daily": ["metric"],
    "weather_comparison": ["metric", "hour_utc"],
    "quality": ["date"],
    "latest_readings": ["metric", "sensor_id"],
    "sensors": ["sensor_id"],
    "availability": ["metric"],
}


def write_gold(datasets: dict[str, Any], output: Path) -> dict[str, int]:
    """Write deterministic Parquet (one sorted file per partition) and return row counts."""
    counts = {}
    for name, frame in datasets.items():
        frame = frame.cache()
        counts[name] = frame.count()
        if name in PARTITIONED_DATASETS:
            writer = (
                frame.repartition("date")
                .sortWithinPartitions(*SORT_KEYS[name])
                .write.partitionBy("date")
            )
        else:
            writer = frame.coalesce(1).sortWithinPartitions(*SORT_KEYS[name]).write
        writer.mode("overwrite").parquet(str(output / name))
        frame.unpersist()
    return counts


def summarize(datasets: dict[str, Any], silver: dict[str, Any]) -> dict[str, Any]:
    """Collect the small freshness and availability summary stored in the manifest."""
    from pyspark.sql import functions as f

    def iso(value: Any) -> str | None:
        return value.replace(tzinfo=UTC).isoformat() if value is not None else None

    metrics = {}
    for row in datasets["availability"].orderBy("metric").collect():
        metrics[row["metric"]] = {
            "unit": row["unit"],
            "first_observation": iso(row["first_observation"]),
            "last_observation": iso(row["last_observation"]),
            "reading_count": row["reading_count"],
            "sensor_count": row["sensor_count"],
            "days_with_data": row["days_with_data"],
        }
    weather = (
        silver["weather"]
        .agg(
            f.min("observed_at_utc").alias("first"),
            f.max("observed_at_utc").alias("last"),
            f.count("*").alias("rows"),
        )
        .first()
    )
    last_values = [item["last_observation"] for item in metrics.values()]
    return {
        "as_of": max(last_values) if last_values else None,
        "measurements": {
            "first_observation": min(
                (item["first_observation"] for item in metrics.values()), default=None
            ),
            "last_observation": max(last_values, default=None),
            "metrics": metrics,
        },
        "weather": {
            "first_observation": iso(weather["first"]),
            "last_observation": iso(weather["last"]),
            "hours": weather["rows"],
        },
    }


def main() -> None:
    from pyspark.sql import SparkSession

    argparse.ArgumentParser(description=__doc__).parse_args()
    # collect() returns naive datetimes in the process zone; summarize() treats them as UTC.
    os.environ["TZ"] = "UTC"
    time.tzset()  # type: ignore[attr-defined,unused-ignore]  # POSIX-only; job runs on Linux
    client = boto3.client(
        "s3",
        endpoint_url=os.environ["MINIO_ENDPOINT"],
        aws_access_key_id=os.environ["MINIO_ROOT_USER"],
        aws_secret_access_key=os.environ["MINIO_ROOT_PASSWORD"],
        region_name="us-east-1",
    )
    bucket = os.environ.get("MINIO_BUCKET", "clujair-data")
    silver_manifest = resolve_silver(client, bucket)
    run = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = f"gold/runs/{run}/"
    spark = (
        SparkSession.builder.appName("clujair-gold")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "8")
        .config("spark.sql.sources.partitionColumnTypeInference.enabled", "false")
        # Microsecond UTC timestamps read cleanly in pyarrow as timestamp[us, tz=UTC].
        .config("spark.sql.parquet.outputTimestampType", "TIMESTAMP_MICROS")
        .getOrCreate()
    )
    try:
        with tempfile.TemporaryDirectory(
            prefix="clujair-gold-", dir="/opt/clujair/staging"
        ) as temporary:
            root = Path(temporary)
            staged = stage_silver(client, bucket, silver_manifest["prefix"], root / "silver")
            silver = load_silver(spark, root / "silver")
            datasets = build_gold(silver)
            counts = write_gold(datasets, root / "output")
            freshness = summarize(datasets, silver)
            for path in sorted((root / "output").rglob("*.parquet")):
                client.upload_file(
                    str(path), bucket, prefix + path.relative_to(root / "output").as_posix()
                )
            manifest = {
                "version": GOLD_VERSION,
                "status": "ok",
                "run_id": run,
                "prefix": prefix,
                "silver": {
                    "run_id": silver_manifest["run_id"],
                    "prefix": silver_manifest["prefix"],
                    "start_date": silver_manifest["start_date"],
                    "end_date": silver_manifest["end_date"],
                    "completed_at": silver_manifest["completed_at"],
                    "counts": silver_manifest.get("counts", {}),
                    "staged_files": staged,
                },
                "start_date": silver_manifest["start_date"],
                "end_date": silver_manifest["end_date"],
                "datasets": {name: {"rows": counts[name]} for name in GOLD_DATASETS},
                "freshness": freshness,
                "as_of": freshness["as_of"],
                "application_id": spark.sparkContext.applicationId,
                "completed_at": datetime.now(UTC).isoformat(),
            }
            body = json.dumps(manifest, indent=2).encode()
            client.put_object(
                Bucket=bucket,
                Key=prefix + "manifest.json",
                Body=body,
                ContentType="application/json",
            )
            client.put_object(
                Bucket=bucket, Key="gold/latest.json", Body=body, ContentType="application/json"
            )
            print(body.decode())
    finally:
        spark.stop()
