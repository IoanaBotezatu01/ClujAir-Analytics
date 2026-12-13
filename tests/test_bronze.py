from datetime import date

import pytest
from botocore.exceptions import ClientError
from fakes import client_error, make_store

from clujair.ingestion.bronze import pulse_measurements_key, pulse_sensors_key


def test_measurement_key_is_deterministic_and_partitioned_by_day_and_metric() -> None:
    key = pulse_measurements_key(date(2026, 12, 12), "pm10")

    assert key == "bronze/pulse/measurements/observed_date=2026-12-12/metric=pm10.json"
    assert key == pulse_measurements_key(date(2026, 12, 12), "pm10")


@pytest.mark.parametrize("metric", ["", "../x", "pm 10", "PM10", "a/b"])
def test_measurement_key_rejects_unsafe_metric_names(metric: str) -> None:
    with pytest.raises(ValueError, match="Invalid metric"):
        pulse_measurements_key(date(2026, 12, 12), metric)


def test_sensors_key() -> None:
    assert (
        pulse_sensors_key(date(2026, 12, 13))
        == "bronze/pulse/sensors/ingestion_date=2026-12-13/sensors.json"
    )


def test_put_json_stores_the_payload_unchanged() -> None:
    store, fake = make_store()
    rows = [{"sensorId": "s1", "type": "pm10", "value": "3", "note": "µg/m³"}]

    assert store.put_json("a/b.json", rows, metadata={"row_count": "1"}) is True

    assert store.get_json("a/b.json") == rows
    assert fake.objects["a/b.json"]["content_type"] == "application/json"
    assert fake.objects["a/b.json"]["metadata"] == {"row_count": "1"}


def test_existing_object_is_never_overwritten_by_default() -> None:
    store, fake = make_store()
    store.put_json("k.json", [1])

    assert store.put_json("k.json", [2]) is False

    assert store.get_json("k.json") == [1]
    assert fake.put_calls == 1


def test_overwrite_replaces_the_object() -> None:
    store, _ = make_store()
    store.put_json("k.json", [1])

    assert store.put_json("k.json", [2], overwrite=True) is True

    assert store.get_json("k.json") == [2]


def test_exists_distinguishes_missing_from_real_errors() -> None:
    store, fake = make_store()
    assert store.exists("nope.json") is False

    store.put_json("yes.json", {})
    assert store.exists("yes.json") is True

    fake.head_error = client_error("403", "HeadObject")
    with pytest.raises(ClientError):
        store.exists("yes.json")


def test_list_keys_follows_pagination() -> None:
    store, _ = make_store()
    for name in "abcde":
        store.put_json(f"p/{name}.json", {})
    store.put_json("other/x.json", {})

    assert store.list_keys("p/") == [f"p/{name}.json" for name in "abcde"]
    assert store.list_keys("missing/") == []
