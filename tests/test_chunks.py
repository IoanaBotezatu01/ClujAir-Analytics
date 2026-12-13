from datetime import UTC, date, datetime
from typing import Any

import pytest
from fakes import FakeS3, http_error, make_store

from clujair.ingestion.bronze import BronzeStore
from clujair.ingestion.chunks import ingest_chunk
from clujair.ingestion.manifest import Manifest
from clujair.ingestion.resilience import Pacer

CHUNK = "2026-12-12/pm10"
KEY = "bronze/pulse/measurements/observed_date=2026-12-12/metric=pm10.json"
ROWS = [{"sensorId": "s1", "type": "pm10", "value": "3"}]
NOW = datetime(2026, 12, 13, 9, 30, tzinfo=UTC)


class Source:
    """A fetch function that fails with the queued errors, then returns ``rows``."""

    def __init__(self, *errors: Exception, rows: Any = ROWS) -> None:
        self.errors = list(errors)
        self.rows = rows
        self.calls = 0

    def __call__(self) -> Any:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return self.rows


def setup() -> tuple[BronzeStore, FakeS3, Manifest, Pacer]:
    store, fake = make_store()
    return store, fake, Manifest.load(store), Pacer(0)


def run(
    source: Source, store: BronzeStore, manifest: Manifest, pacer: Pacer, **kwargs: Any
) -> Any:
    return ingest_chunk(
        chunk=CHUNK,
        key=KEY,
        fetch=source,
        count_rows=len,
        store=store,
        manifest=manifest,
        pacer=pacer,
        now=lambda: NOW,
        sleep=lambda seconds: None,
        **kwargs,
    )


def test_fetches_stores_and_records_a_new_chunk() -> None:
    store, fake, manifest, pacer = setup()

    result = run(Source(), store, manifest, pacer)

    assert (result.outcome, result.row_count) == ("fetched", 1)
    assert store.get_json(KEY) == ROWS
    assert fake.objects[KEY]["metadata"] == {
        "row_count": "1",
        "fetched_at": "2026-12-13T09:30:00Z",
    }
    assert Manifest.load(store).is_done(CHUNK) is True


def test_finished_chunk_is_skipped_without_calling_the_api() -> None:
    store, _, manifest, pacer = setup()
    run(Source(), store, manifest, pacer)
    second = Source()

    result = run(second, store, manifest, pacer)

    assert result.outcome == "skipped"
    assert second.calls == 0


def test_force_refetches_and_overwrites_the_object() -> None:
    store, _, manifest, pacer = setup()
    run(Source(), store, manifest, pacer)

    result = run(Source(rows=[{"v": 2}, {"v": 3}]), store, manifest, pacer, force=True)

    assert (result.outcome, result.row_count) == ("fetched", 2)
    assert store.get_json(KEY) == [{"v": 2}, {"v": 3}]


def test_retries_temporary_errors_and_records_the_attempt_count() -> None:
    store, _, manifest, pacer = setup()
    source = Source(http_error(503), http_error(502))

    result = run(source, store, manifest, pacer)

    assert result.outcome == "fetched"
    record = manifest.get(CHUNK)
    assert record is not None
    assert record.attempts == 3


def test_exhausted_retries_are_recorded_as_failed_and_nothing_is_stored() -> None:
    store, _, manifest, pacer = setup()
    source = Source(*[http_error(503) for _ in range(4)])

    result = run(source, store, manifest, pacer)

    assert result.outcome == "failed"
    assert "gave up after 4 attempts" in (result.error or "")
    assert store.exists(KEY) is False
    record = manifest.get(CHUNK)
    assert record is not None
    assert (record.status, record.attempts) == ("failed", 4)


def test_a_failed_chunk_is_retried_on_the_next_run() -> None:
    store, _, manifest, pacer = setup()
    run(Source(*[http_error(503) for _ in range(4)]), store, manifest, pacer)

    result = run(Source(), store, Manifest.load(store), pacer)

    assert result.outcome == "fetched"
    assert Manifest.load(store).is_done(CHUNK) is True


def test_client_errors_fail_immediately_without_retrying() -> None:
    store, _, manifest, pacer = setup()
    source = Source(http_error(401))

    result = run(source, store, manifest, pacer)

    assert result.outcome == "failed"
    assert "request rejected" in (result.error or "")
    assert source.calls == 1


def test_an_invalid_response_is_not_stored() -> None:
    store, _, manifest, pacer = setup()

    result = run(Source(), store, manifest, pacer, validate=lambda payload: "has nulls")

    assert result.outcome == "failed"
    assert result.error == "invalid response: has nulls"
    assert store.exists(KEY) is False


def test_an_orphaned_object_is_adopted_without_being_rewritten() -> None:
    store, fake, manifest, pacer = setup()
    store.put_json(KEY, [{"original": True}])  # written, but the run died before the manifest

    result = run(Source(), store, manifest, pacer)

    assert result.outcome == "fetched"
    assert store.get_json(KEY) == [{"original": True}]
    assert fake.put_calls == 2  # the object once, plus the manifest save
    assert Manifest.load(store).is_done(CHUNK) is True


def test_an_empty_response_is_a_valid_result() -> None:
    store, _, manifest, pacer = setup()

    result = run(Source(rows=[]), store, manifest, pacer)

    assert (result.outcome, result.row_count) == ("fetched", 0)


@pytest.mark.parametrize("day", [date(2026, 12, 12)])
def test_chunk_ids_match_the_key_day(day: date) -> None:
    assert CHUNK.startswith(day.isoformat())
    assert day.isoformat() in KEY
