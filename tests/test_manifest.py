from datetime import UTC, date, datetime

import pytest
from fakes import make_store

from clujair.ingestion.manifest import Manifest, chunk_id

NOW = datetime(2026, 12, 13, 9, 30, tzinfo=UTC)
CHUNK = chunk_id(date(2026, 12, 12), "pm10")
DATA_KEY = "bronze/pulse/measurements/observed_date=2026-12-12/metric=pm10.json"


def test_chunk_id_combines_day_and_metric() -> None:
    assert CHUNK == "2026-12-12/pm10"


def test_missing_manifest_starts_empty() -> None:
    store, _ = make_store()

    manifest = Manifest.load(store)

    assert manifest.summary() == {"ok": 0, "failed": 0, "total": 0}
    assert manifest.get(CHUNK) is None
    assert manifest.is_done(CHUNK) is False


def test_records_are_saved_immediately_and_survive_a_reload() -> None:
    store, _ = make_store()
    manifest = Manifest.load(store)

    manifest.record_ok(CHUNK, key=DATA_KEY, row_count=3427, fetched_at=NOW, attempts=1)

    reloaded = Manifest.load(store)
    record = reloaded.get(CHUNK)
    assert record is not None
    assert (record.status, record.row_count, record.key) == ("ok", 3427, DATA_KEY)
    assert record.fetched_at == "2026-12-13T09:30:00Z"


def test_done_requires_success_and_an_existing_object() -> None:
    store, _ = make_store()
    manifest = Manifest.load(store)

    manifest.record_ok(CHUNK, key=DATA_KEY, row_count=1, fetched_at=NOW, attempts=1)
    assert manifest.is_done(CHUNK) is False  # the manifest says ok but the object is missing

    store.put_json(DATA_KEY, [])
    assert manifest.is_done(CHUNK) is True


def test_a_failed_chunk_is_not_done_and_is_replaced_by_a_later_success() -> None:
    store, _ = make_store()
    manifest = Manifest.load(store)

    manifest.record_failure(CHUNK, error="503 after 4 attempts", fetched_at=NOW, attempts=4)
    assert manifest.is_done(CHUNK) is False
    assert manifest.summary() == {"ok": 0, "failed": 1, "total": 1}

    store.put_json(DATA_KEY, [])
    manifest.record_ok(CHUNK, key=DATA_KEY, row_count=0, fetched_at=NOW, attempts=2)

    assert manifest.summary() == {"ok": 1, "failed": 0, "total": 1}
    assert manifest.is_done(CHUNK) is True


def test_an_empty_result_is_a_valid_completed_chunk() -> None:
    store, _ = make_store()
    store.put_json(DATA_KEY, [])
    manifest = Manifest.load(store)

    manifest.record_ok(CHUNK, key=DATA_KEY, row_count=0, fetched_at=NOW, attempts=1)

    assert Manifest.load(store).is_done(CHUNK) is True


def test_unknown_manifest_version_is_rejected() -> None:
    store, _ = make_store()
    store.put_json("m.json", {"version": 99, "chunks": {}})

    with pytest.raises(ValueError, match="Unsupported manifest version"):
        Manifest.load(store, "m.json")
