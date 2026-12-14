"""Filtered reads of the published Gold run, from MinIO or a local directory.

The store resolves ``gold/latest.json`` (cached for a few seconds) and opens each Gold
dataset as a hive-partitioned ``pyarrow.dataset``. Queries pass partition and row
filters to pyarrow, so a request for one week reads only that week's ``date=``
partitions instead of the full 30-day history.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.fs as pafs

from clujair.config import Settings

LATEST_KEY = "gold/latest.json"
_PARTITIONING = ds.partitioning(pa.schema([("date", pa.string())]), flavor="hive")


class GoldUnavailableError(RuntimeError):
    """The Gold pointer or one of its datasets cannot be read."""


@dataclass(frozen=True, slots=True)
class GoldManifest:
    """The parts of ``gold/latest.json`` the API relies on."""

    run_id: str
    prefix: str
    completed_at: datetime
    as_of: datetime | None
    start_date: date
    end_date: date
    silver_run_id: str | None
    silver_completed_at: datetime | None
    datasets: dict[str, int]
    raw: dict[str, Any] = field(repr=False)

    @classmethod
    def parse(cls, raw: dict[str, Any]) -> GoldManifest:
        if raw.get("version") != 1 or raw.get("status") != "ok":
            raise GoldUnavailableError("gold/latest.json does not describe a successful run")
        silver = raw.get("silver") or {}
        return cls(
            run_id=str(raw["run_id"]),
            prefix=str(raw["prefix"]),
            completed_at=_timestamp(raw["completed_at"]),
            as_of=_timestamp(raw["as_of"]) if raw.get("as_of") else None,
            start_date=date.fromisoformat(raw["start_date"]),
            end_date=date.fromisoformat(raw["end_date"]),
            silver_run_id=silver.get("run_id"),
            silver_completed_at=(
                _timestamp(silver["completed_at"]) if silver.get("completed_at") else None
            ),
            datasets={
                name: int(info.get("rows", 0)) for name, info in raw.get("datasets", {}).items()
            },
            raw=raw,
        )


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def utc(value: Any) -> Any:
    """Attach UTC to naive datetimes coming back from Parquet; pass other values through."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return value


class GoldStore:
    """Read-only access to the current Gold run."""

    def __init__(
        self,
        filesystem: pafs.FileSystem,
        root: str,
        *,
        description: str,
        manifest_ttl_seconds: float = 30.0,
    ) -> None:
        self._fs = filesystem
        self._root = root.rstrip("/")
        self.description = description
        self._ttl = manifest_ttl_seconds
        self._lock = threading.Lock()
        self._manifest: GoldManifest | None = None
        self._loaded_at = 0.0
        self._datasets: dict[tuple[str, str], ds.Dataset | None] = {}

    @classmethod
    def local(cls, directory: Path, **kwargs: Any) -> GoldStore:
        """Read a Gold tree laid out like the bucket (``<dir>/gold/latest.json``)."""
        path = directory.resolve().as_posix()
        return cls(pafs.LocalFileSystem(), path, description=f"local:{path}", **kwargs)

    @classmethod
    def from_settings(cls, settings: Settings) -> GoldStore:
        if settings.gold_dir is not None:
            return cls.local(settings.gold_dir)
        endpoint = urlparse(settings.minio_endpoint)
        filesystem = pafs.S3FileSystem(
            access_key=settings.minio_user,
            secret_key=settings.minio_password,
            endpoint_override=endpoint.netloc,
            scheme=endpoint.scheme or "http",
            region="us-east-1",
            connect_timeout=3,
            request_timeout=10,
        )
        return cls(
            filesystem,
            settings.minio_bucket,
            description=f"minio:{settings.minio_endpoint}/{settings.minio_bucket}",
        )

    def manifest(self, *, refresh: bool = False) -> GoldManifest:
        """Return the published manifest, re-reading it after the cache TTL."""
        with self._lock:
            fresh = time.monotonic() - self._loaded_at < self._ttl
            if self._manifest is not None and fresh and not refresh:
                return self._manifest
            try:
                with self._fs.open_input_stream(f"{self._root}/{LATEST_KEY}") as stream:
                    raw = json.loads(stream.read())
                manifest = GoldManifest.parse(raw)
            except GoldUnavailableError:
                raise
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise GoldUnavailableError(
                    f"Cannot read {LATEST_KEY} from {self.description}: {error}"
                ) from error
            if self._manifest is None or manifest.run_id != self._manifest.run_id:
                self._datasets.clear()
            self._manifest = manifest
            self._loaded_at = time.monotonic()
            return manifest

    def _dataset(self, name: str) -> ds.Dataset | None:
        manifest = self.manifest()
        key = (manifest.run_id, name)
        with self._lock:
            if key not in self._datasets:
                path = f"{self._root}/{manifest.prefix.rstrip('/')}/{name}"
                try:
                    info = self._fs.get_file_info(path)
                    if info.type == pafs.FileType.NotFound:
                        # Spark writes no files for an empty dataset.
                        self._datasets[key] = None
                    else:
                        self._datasets[key] = ds.dataset(
                            path,
                            filesystem=self._fs,
                            format="parquet",
                            partitioning=_PARTITIONING,
                        )
                except (OSError, pa.ArrowInvalid) as error:
                    raise GoldUnavailableError(
                        f"Cannot open Gold dataset {name}: {error}"
                    ) from error
            return self._datasets[key]

    def read(
        self,
        name: str,
        *,
        dates: tuple[date | None, date | None] = (None, None),
        where: ds.Expression | None = None,
        sort: list[tuple[str, str]] | None = None,
    ) -> pa.Table:
        """Read one dataset, pruning ``date=`` partitions and filtering rows in pyarrow."""
        dataset = self._dataset(name)
        if dataset is None:
            return pa.table({})
        expression = where
        first, last = dates
        if "date" in dataset.schema.names:
            if first is not None:
                expression = _and(expression, ds.field("date") >= first.isoformat())
            if last is not None:
                expression = _and(expression, ds.field("date") <= last.isoformat())
        try:
            table = dataset.to_table(filter=expression)
        except (OSError, pa.ArrowInvalid) as error:
            raise GoldUnavailableError(f"Cannot read Gold dataset {name}: {error}") from error
        if sort and table.num_rows:
            table = table.sort_by(sort)
        return table

    def rows(self, name: str, **kwargs: Any) -> list[dict[str, Any]]:
        """Like :meth:`read`, returned as dictionaries with UTC-aware datetimes."""
        return [
            {key: utc(value) for key, value in row.items()}
            for row in self.read(name, **kwargs).to_pylist()
        ]

    def count(self, name: str) -> int:
        dataset = self._dataset(name)
        return 0 if dataset is None else dataset.count_rows()


def _and(left: ds.Expression | None, right: ds.Expression) -> ds.Expression:
    return right if left is None else left & right
