"""Fetch one chunk from a source and store it in Bronze, honouring the manifest."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import requests

from clujair.ingestion.bronze import BronzeStore
from clujair.ingestion.manifest import Manifest, iso_utc
from clujair.ingestion.resilience import Pacer, RetriesExhausted, call_with_retries

MAX_ERROR_LENGTH = 300


@dataclass(frozen=True, slots=True)
class ChunkResult:
    chunk: str
    outcome: str  # "fetched", "skipped" or "failed"
    row_count: int | None = None
    error: str | None = None


def _utc_now() -> datetime:
    return datetime.now(UTC)


def ingest_chunk(
    *,
    chunk: str,
    key: str,
    fetch: Callable[[], Any],
    count_rows: Callable[[Any], int],
    store: BronzeStore,
    manifest: Manifest,
    pacer: Pacer,
    force: bool = False,
    validate: Callable[[Any], str | None] | None = None,
    now: Callable[[], datetime] = _utc_now,
    sleep: Callable[[float], None] = time.sleep,
) -> ChunkResult:
    """Skip a finished chunk; otherwise fetch it, store the raw response and record the outcome."""
    if not force and manifest.is_done(chunk):
        return ChunkResult(chunk, "skipped")

    attempts = 0

    def operation() -> Any:
        nonlocal attempts
        attempts += 1
        pacer.wait()
        return fetch()

    def failed(message: str) -> ChunkResult:
        text = message[:MAX_ERROR_LENGTH]
        manifest.record_failure(chunk, error=text, fetched_at=now(), attempts=attempts)
        return ChunkResult(chunk, "failed", error=text)

    try:
        payload = call_with_retries(operation, sleep=sleep)
    except RetriesExhausted as error:
        return failed(f"gave up after {error.attempts} attempts: {error.last_error}")
    except requests.RequestException as error:
        return failed(f"request rejected: {error}")

    problem = validate(payload) if validate else None
    if problem:
        return failed(f"invalid response: {problem}")

    row_count = count_rows(payload)
    fetched_at = now()
    store.put_json(
        key,
        payload,
        metadata={"row_count": str(row_count), "fetched_at": iso_utc(fetched_at)},
        overwrite=force,
    )
    manifest.record_ok(
        chunk, key=key, row_count=row_count, fetched_at=fetched_at, attempts=attempts
    )
    return ChunkResult(chunk, "fetched", row_count=row_count)
