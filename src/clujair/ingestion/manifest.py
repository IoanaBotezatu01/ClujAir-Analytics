"""Backfill manifest: which day/metric chunks were fetched, kept next to the Bronze data."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime

from clujair.ingestion.bronze import BronzeStore

PULSE_MEASUREMENTS_MANIFEST_KEY = "bronze/_manifests/pulse_measurements.json"
MANIFEST_VERSION = 1


def chunk_id(day: date, metric: str) -> str:
    return f"{day.isoformat()}/{metric}"


@dataclass(frozen=True, slots=True)
class ChunkRecord:
    status: str  # "ok" or "failed"
    fetched_at: str
    attempts: int
    key: str | None = None
    row_count: int | None = None
    error: str | None = None


class Manifest:
    """Per-chunk ledger saved to the bucket after every change, so a crash loses nothing."""

    def __init__(self, store: BronzeStore, key: str, chunks: dict[str, ChunkRecord]) -> None:
        self._store = store
        self._key = key
        self._chunks = chunks

    @classmethod
    def load(cls, store: BronzeStore, key: str = PULSE_MEASUREMENTS_MANIFEST_KEY) -> Manifest:
        if not store.exists(key):
            return cls(store, key, {})
        raw = store.get_json(key)
        if raw.get("version") != MANIFEST_VERSION:
            raise ValueError(f"Unsupported manifest version in {key}: {raw.get('version')!r}")
        return cls(store, key, {name: ChunkRecord(**item) for name, item in raw["chunks"].items()})

    def get(self, chunk: str) -> ChunkRecord | None:
        return self._chunks.get(chunk)

    def is_done(self, chunk: str) -> bool:
        """A chunk is done only if it succeeded and its object is really in the bucket."""
        record = self._chunks.get(chunk)
        return (
            record is not None
            and record.status == "ok"
            and record.key is not None
            and self._store.exists(record.key)
        )

    def record_ok(
        self, chunk: str, *, key: str, row_count: int, fetched_at: datetime, attempts: int
    ) -> None:
        self._chunks[chunk] = ChunkRecord(
            status="ok",
            fetched_at=_iso(fetched_at),
            attempts=attempts,
            key=key,
            row_count=row_count,
        )
        self._save()

    def record_failure(
        self, chunk: str, *, error: str, fetched_at: datetime, attempts: int
    ) -> None:
        self._chunks[chunk] = ChunkRecord(
            status="failed", fetched_at=_iso(fetched_at), attempts=attempts, error=error
        )
        self._save()

    def summary(self) -> dict[str, int]:
        ok = sum(record.status == "ok" for record in self._chunks.values())
        return {"ok": ok, "failed": len(self._chunks) - ok, "total": len(self._chunks)}

    def _save(self) -> None:
        payload = {
            "version": MANIFEST_VERSION,
            "chunks": {name: asdict(record) for name, record in sorted(self._chunks.items())},
        }
        self._store.put_json(self._key, payload, overwrite=True)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
