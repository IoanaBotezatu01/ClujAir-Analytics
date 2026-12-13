"""Bronze storage: raw, unmodified API responses kept in MinIO (S3-compatible)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import date
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from clujair.config import Settings

_METRIC = re.compile(r"[a-z0-9_]+")
_MISSING_CODES = {"404", "NoSuchKey", "NotFound"}


def pulse_measurements_key(day: date, metric: str) -> str:
    """Object key for one metric on one UTC day; the same input always gives the same key."""
    if not _METRIC.fullmatch(metric):
        raise ValueError(f"Invalid metric name for an object key: {metric!r}")
    return f"bronze/pulse/measurements/observed_date={day.isoformat()}/metric={metric}.json"


def pulse_sensors_key(day: date) -> str:
    return f"bronze/pulse/sensors/ingestion_date={day.isoformat()}/sensors.json"


def open_meteo_key(day: date) -> str:
    return f"bronze/open_meteo/observed_date={day.isoformat()}/weather.json"


class BronzeStore:
    """Write-once JSON objects in a single bucket."""

    def __init__(self, client: Any, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    @classmethod
    def from_settings(cls, settings: Settings) -> BronzeStore:
        client = boto3.client(
            "s3",
            endpoint_url=settings.minio_endpoint,
            aws_access_key_id=settings.minio_user,
            aws_secret_access_key=settings.minio_password,
            region_name="us-east-1",
            config=Config(connect_timeout=5, read_timeout=30, retries={"max_attempts": 3}),
        )
        return cls(client, settings.minio_bucket)

    def exists(self, key: str) -> bool:
        try:
            self._client.head_object(Bucket=self._bucket, Key=key)
        except ClientError as error:
            if str(error.response.get("Error", {}).get("Code")) in _MISSING_CODES:
                return False
            raise
        return True

    def put_json(
        self,
        key: str,
        payload: object,
        *,
        metadata: Mapping[str, str] | None = None,
        overwrite: bool = False,
    ) -> bool:
        """Store ``payload`` as JSON. Return False, writing nothing, if the key already exists."""
        if not overwrite and self.exists(key):
            return False
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
            Metadata=dict(metadata or {}),
        )
        return True

    def get_json(self, key: str) -> Any:
        response = self._client.get_object(Bucket=self._bucket, Key=key)
        return json.loads(response["Body"].read().decode("utf-8"))

    def list_keys(self, prefix: str) -> list[str]:
        keys: list[str] = []
        token: str | None = None
        while True:
            extra = {} if token is None else {"ContinuationToken": token}
            page = self._client.list_objects_v2(Bucket=self._bucket, Prefix=prefix, **extra)
            keys.extend(item["Key"] for item in page.get("Contents", []))
            if not page.get("IsTruncated"):
                return keys
            token = page["NextContinuationToken"]
