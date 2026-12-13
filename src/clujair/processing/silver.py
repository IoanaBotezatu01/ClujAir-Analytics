"""Manifest-driven Bronze to Silver Spark batch job.

The driver stages S3 JSON and uploads Spark's Parquet output. Executors normalize
records using the same contracts as the offline quality CLI.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import boto3

from clujair.normalization import (
    InvalidRecordError,
    parse_measurement,
    parse_sensor,
    parse_utc_timestamp,
    parse_weather,
)


def normalize(envelope: dict[str, Any]) -> list[str]:
    """Return JSON rows with explicit accepted/rejected provenance."""
    raw = envelope["raw"]
    base = {key: value for key, value in envelope.items() if key != "raw"}

    def rejected(value: Any, reason: str, detail: str) -> str:
        return json.dumps(
            {
                **base,
                "accepted": False,
                "error_code": reason,
                "error_detail": detail,
                "raw_json": json.dumps(value),
            }
        )

    try:
        kind = envelope["dataset"]
        if kind == "measurements":
            records = [
                parse_measurement(raw, ingested_at=parse_utc_timestamp(envelope["ingested_at_utc"]))
            ]
            errors: list[Any] = []
        elif kind == "sensors":
            records, errors = [parse_sensor(raw)], []
        else:
            records, errors = parse_weather(raw)
        result = []
        for record in records:
            item = record.model_dump(mode="json")
            # Acquisition time is provenance, not part of the business payload hash.
            business = {k: v for k, v in item.items() if k != "ingested_at_utc"}
            digest = hashlib.sha256(json.dumps(business, sort_keys=True).encode()).hexdigest()
            day = item.get("observed_at_utc", base["observed_date"])[:10]
            result.append(
                json.dumps(
                    {**base, **item, "observed_date": day, "accepted": True, "payload_hash": digest}
                )
            )
        result.extend(rejected(value, error.reason, error.detail) for value, error in errors)
        return result
    except (InvalidRecordError, ValueError, TypeError) as error:
        return [rejected(raw, getattr(error, "reason", "invalid_payload"), str(error))]


def schema() -> Any:
    from pyspark.sql.types import (
        ArrayType,
        BooleanType,
        DoubleType,
        LongType,
        StringType,
        StructField,
        StructType,
    )

    strings = """dataset source_key ingested_at_utc observed_date sensor_id metric unit
        observed_at_utc sensor_type description comments status payload_hash
        error_code error_detail raw_json""".split()
    numbers = """latitude longitude value temperature_c relative_humidity_pct
        precipitation_mm wind_speed_kmh wind_direction_deg""".split()
    return StructType(
        [StructField(name, StringType()) for name in strings]
        + [StructField(name, DoubleType()) for name in numbers]
        + [
            StructField("source_position", LongType()),
            StructField("accepted", BooleanType()),
            StructField("quality_flags", ArrayType(StringType())),
        ]
    )


def stage(client: Any, bucket: str, start: date, end: date, target: Path) -> list[str]:
    manifest = json.loads(
        client.get_object(Bucket=bucket, Key="bronze/_manifests/backfill.json")["Body"].read()
    )
    if manifest.get("version") != 1:
        raise ValueError("Unsupported Bronze manifest version")
    selected = []
    with target.open("w", encoding="utf-8") as output:
        for chunk, record in sorted(manifest["chunks"].items()):
            if record["status"] != "ok":
                continue
            key = record["key"]
            kind = (
                "sensors"
                if key.startswith("bronze/pulse/sensors/")
                else "measurements"
                if key.startswith("bronze/pulse/measurements/")
                else "weather"
                if key.startswith("bronze/open_meteo/")
                else None
            )
            if kind is None:
                continue
            day = date.fromisoformat(chunk.split("/")[0])
            # Include sensor snapshots for provenance, independently of observation dates.
            if kind != "sensors" and not start <= day <= end:
                continue
            response = client.get_object(Bucket=bucket, Key=key)
            payload = json.loads(response["Body"].read())
            # Prefer object metadata: an orphan adoption may have newer manifest metadata.
            acquired = response.get("Metadata", {}).get("fetched_at", record["fetched_at"])
            parse_utc_timestamp(acquired)
            selected.append(key)
            rows = payload if isinstance(payload, list) else [payload]
            for index, row in enumerate(rows):
                output.write(
                    json.dumps(
                        {
                            "dataset": kind,
                            "source_key": key,
                            "ingested_at_utc": acquired,
                            "observed_date": day.isoformat(),
                            "source_position": index,
                            "raw": row,
                        }
                    )
                    + "\n"
                )
    if not selected:
        raise ValueError("No successful Bronze inputs in the requested date range")
    return selected


def transform(
    spark: Any, path: Path, output: Path, gap_minutes: int, start: date, end: date
) -> dict[str, int]:
    from pyspark import StorageLevel
    from pyspark.sql import Window
    from pyspark.sql import functions as f

    # Driver and workers mount the same staging volume at the same absolute path.
    # Read file partitions directly instead of serializing all rows into task payloads.
    lines = spark.sparkContext.textFile(path.as_uri(), minPartitions=8)
    rows = (
        spark.read.schema(schema())
        .json(lines.flatMap(lambda line: normalize(json.loads(line))))
        .withColumn("observed_at_utc", f.to_timestamp("observed_at_utc"))
        .withColumn("ingested_at_utc", f.to_timestamp("ingested_at_utc"))
        .persist(StorageLevel.MEMORY_AND_DISK)
    )
    stats = {"input_normalized_rows": rows.count()}
    try:
        for kind, keys in [
            ("measurements", ["sensor_id", "observed_at_utc", "metric"]),
            ("sensors", ["sensor_id", "observed_date"]),
            ("weather", ["latitude", "longitude", "observed_at_utc"]),
        ]:
            source = rows.filter(f.col("dataset") == kind)
            if kind != "sensors":
                source = source.filter(
                    f.col("observed_date").between(start.isoformat(), end.isoformat())
                )
            valid = source.filter("accepted")
            order = Window.partitionBy(*keys).orderBy(
                f.col("ingested_at_utc").desc(),
                f.col("source_key").desc(),
                f.col("source_position").desc(),
                f.col("payload_hash").desc(),
            )
            unique = valid.withColumn("_rank", f.row_number().over(order)).filter("_rank = 1")
            rejected = source.filter("NOT accepted")
            stats[kind] = unique.count()
            stats[f"{kind}_quarantined"] = rejected.count()
            columns = {
                "measurements": (
                    "sensor_id observed_at_utc metric value unit latitude longitude quality_flags"
                ),
                "sensors": "sensor_id latitude longitude sensor_type description comments status",
                "weather": (
                    "observed_at_utc latitude longitude temperature_c relative_humidity_pct "
                    "precipitation_mm wind_speed_kmh wind_direction_deg"
                ),
            }[kind].split()
            provenance = (
                "observed_date source_key ingested_at_utc source_position payload_hash".split()
            )
            unique.select(*(columns + provenance)).write.mode("overwrite").partitionBy(
                "observed_date"
            ).parquet(str(output / kind))
            rejected.select(
                "observed_date",
                "source_key",
                "ingested_at_utc",
                "source_position",
                "error_code",
                "error_detail",
                "raw_json",
            ).write.mode("overwrite").partitionBy("observed_date").parquet(
                str(output / "quarantine" / kind)
            )
            if kind == "measurements":
                quality(source, valid, unique, keys, gap_minutes).write.mode(
                    "overwrite"
                ).partitionBy("observed_date").parquet(str(output / "quality"))
        return stats
    finally:
        rows.unpersist()


def quality(source: Any, valid: Any, unique: Any, keys: list[str], gap: int) -> Any:
    from pyspark.sql import Window
    from pyspark.sql import functions as f

    groups = ["observed_date"]
    counts = source.groupBy(*groups).agg(
        f.count("*").alias("input_rows"),
        f.sum(f.col("accepted").cast("long")).alias("accepted_before_dedup"),
        *[
            f.sum(f.when(f.col("error_code") == code, 1).otherwise(0)).alias(code + "_count")
            for code in ["missing_field", "invalid_value", "invalid_timestamp", "invalid_position"]
        ],
        f.sum(f.when(~f.col("accepted"), 1).otherwise(0)).alias("quarantined_rows"),
        f.sum(f.when(f.array_contains("quality_flags", "unknown_metric"), 1).otherwise(0)).alias(
            "unknown_metric_count"
        ),
        f.sum(f.when(f.array_contains("quality_flags", "out_of_range"), 1).otherwise(0)).alias(
            "out_of_range_count"
        ),
    )
    duplicates = (
        valid.groupBy(*keys)
        .agg(
            f.count("*").alias("n"),
            f.countDistinct("payload_hash").alias("variants"),
            f.first("observed_date").alias("observed_date"),
        )
        .groupBy(*groups)
        .agg(
            f.sum(f.col("n") - f.col("variants")).alias("exact_duplicates_removed"),
            f.sum(f.col("variants") - 1).alias("conflicting_duplicates_removed"),
        )
    )
    window = Window.partitionBy("observed_date", "sensor_id", "metric").orderBy("observed_at_utc")
    timed = unique.withColumn(
        "gap_minutes",
        (f.col("observed_at_utc").cast("long") - f.lag("observed_at_utc").over(window).cast("long"))
        / 60,
    )
    coverage = timed.groupBy(*groups).agg(
        f.count("*").alias("silver_rows"),
        f.countDistinct("sensor_id").alias("active_sensors"),
        f.countDistinct(f.date_trunc("hour", "observed_at_utc")).alias("covered_hours"),
        f.min("observed_at_utc").alias("first_observation"),
        f.max("observed_at_utc").alias("last_observation"),
        f.max("gap_minutes").alias("maximum_gap_minutes"),
        f.sum(f.when(f.col("gap_minutes") > gap, 1).otherwise(0)).alias("gaps_above_threshold"),
    )
    return (
        counts.join(duplicates, groups, "left")
        .join(coverage, groups, "left")
        .fillna(0)
        .withColumn("hourly_coverage_pct", f.col("covered_hours") * 100.0 / 24)
        .withColumn("gap_threshold_minutes", f.lit(gap))
    )


def main() -> None:
    from pyspark.sql import SparkSession

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", required=True, type=date.fromisoformat)
    parser.add_argument("--end-date", required=True, type=date.fromisoformat)
    parser.add_argument("--gap-minutes", type=int, default=60)
    args = parser.parse_args()
    if args.end_date < args.start_date or args.gap_minutes < 1:
        parser.error("Require start <= end and a positive gap threshold")
    client = boto3.client(
        "s3",
        endpoint_url=os.environ["MINIO_ENDPOINT"],
        aws_access_key_id=os.environ["MINIO_ROOT_USER"],
        aws_secret_access_key=os.environ["MINIO_ROOT_PASSWORD"],
        region_name="us-east-1",
    )
    bucket = os.environ.get("MINIO_BUCKET", "clujair-data")
    run = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    prefix = f"silver/runs/{run}/"
    spark = (
        SparkSession.builder.appName("clujair-silver")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "4")
        .getOrCreate()
    )
    try:
        with tempfile.TemporaryDirectory(
            prefix="clujair-silver-", dir="/opt/clujair/staging"
        ) as temporary:
            root = Path(temporary)
            inputs = stage(client, bucket, args.start_date, args.end_date, root / "input.jsonl")
            stats = transform(
                spark,
                root / "input.jsonl",
                root / "output",
                args.gap_minutes,
                args.start_date,
                args.end_date,
            )
            for path in sorted((root / "output").rglob("*")):
                if path.is_file() and not path.name.startswith("."):
                    client.upload_file(
                        str(path), bucket, prefix + path.relative_to(root / "output").as_posix()
                    )
            manifest = {
                "version": 1,
                "status": "ok",
                "run_id": run,
                "prefix": prefix,
                "start_date": str(args.start_date),
                "end_date": str(args.end_date),
                "inputs": inputs,
                "counts": stats,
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
                Bucket=bucket, Key="silver/latest.json", Body=body, ContentType="application/json"
            )
            print(body.decode())
    finally:
        spark.stop()
