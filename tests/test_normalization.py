from datetime import UTC, datetime

import pytest

from clujair.contracts import QualityFlag
from clujair.normalization import (
    InvalidRecordError,
    parse_measurement,
    parse_number,
    parse_position,
    parse_sensor,
    parse_utc_timestamp,
    parse_weather,
)

INGESTED_AT = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def raw_measurement(**overrides: str) -> dict[str, str]:
    record = {
        "sensorId": "s1",
        "stamp": "2026-12-11T21:05:16+01:00",
        "type": "pm10",
        "position": "46.78,23.66",
        "value": "12",
    }
    return {**record, **overrides}


def test_timestamp_with_offset_is_converted_to_utc() -> None:
    assert parse_utc_timestamp("2026-12-11T21:05:16+01:00") == datetime(
        2026, 12, 11, 20, 5, 16, tzinfo=UTC
    )
    assert parse_utc_timestamp("2026-12-11T20:05:16Z").tzinfo == UTC


@pytest.mark.parametrize("value", ["2026-12-11T21:05:16", "garbage", None, 5])
def test_timestamp_without_offset_or_unparseable_is_rejected(value: object) -> None:
    with pytest.raises(InvalidRecordError) as error:
        parse_utc_timestamp(value)
    assert error.value.reason == "invalid_timestamp"


def test_timestamp_overflowing_utc_conversion_is_rejected() -> None:
    with pytest.raises(InvalidRecordError) as error:
        parse_utc_timestamp("0001-01-01T00:00:00+05:00")
    assert error.value.reason == "invalid_timestamp"


def test_position_accepts_comma_or_space_separator() -> None:
    assert parse_position("46.78,23.66") == (46.78, 23.66)
    assert parse_position("46.78 23.66") == (46.78, 23.66)


@pytest.mark.parametrize(
    "value", ["", "46.78", "a,b", "91,23", "46,181", "nan,1", "1,2,3", "4_6,2", None]
)
def test_position_rejects_malformed_or_out_of_range(value: object) -> None:
    with pytest.raises(InvalidRecordError) as error:
        parse_position(value)
    assert error.value.reason == "invalid_position"


@pytest.mark.parametrize(
    "value", ["n/a", "nan", "inf", "", "1_0", "0x10", None, True, [1], 10**400]
)
def test_number_rejects_non_finite_or_non_numeric(value: object) -> None:
    with pytest.raises(InvalidRecordError) as error:
        parse_number(value)
    assert error.value.reason == "invalid_value"


def test_number_parses_strings_and_numbers() -> None:
    assert parse_number("-1") == -1.0
    assert parse_number(3) == 3.0


def test_measurement_known_metric_gets_unit_and_utc_time() -> None:
    measurement = parse_measurement(raw_measurement(), ingested_at=INGESTED_AT)

    assert measurement.unit == "µg/m³"
    assert measurement.value == 12.0
    assert measurement.observed_at_utc == datetime(2026, 12, 11, 20, 5, 16, tzinfo=UTC)
    assert measurement.quality_flags == ()


def test_unknown_metric_is_preserved_with_null_unit_and_flag() -> None:
    measurement = parse_measurement(raw_measurement(type="co2"), ingested_at=INGESTED_AT)

    assert measurement.metric == "co2"
    assert measurement.unit is None
    assert measurement.quality_flags == (QualityFlag.UNKNOWN_METRIC,)


def test_out_of_range_value_is_flagged_not_dropped() -> None:
    measurement = parse_measurement(
        raw_measurement(type="humidity", value="120"), ingested_at=INGESTED_AT
    )

    assert measurement.value == 120.0
    assert measurement.quality_flags == (QualityFlag.OUT_OF_RANGE,)


def test_measurement_missing_field_is_rejected() -> None:
    record = raw_measurement()
    del record["type"]

    with pytest.raises(InvalidRecordError) as error:
        parse_measurement(record, ingested_at=INGESTED_AT)
    assert (error.value.reason, error.value.detail) == ("missing_field", "type")


def test_sensor_keeps_undocumented_type_and_defaults_text_fields() -> None:
    sensor = parse_sensor(
        {"sensorId": "s1", "position": "46.7,23.5", "type": "20005", "status": "ACTIVE"}
    )

    assert (sensor.sensor_type, sensor.description, sensor.comments) == ("20005", "", "")
    assert (sensor.latitude, sensor.longitude) == (46.7, 23.5)


def weather_payload(times: list[str], timezone: str = "Europe/Bucharest") -> dict[str, object]:
    count = len(times)
    return {
        "latitude": 46.78,
        "longitude": 23.7,
        "timezone": timezone,
        "hourly": {
            "time": times,
            "temperature_2m": [1.0] * count,
            "relative_humidity_2m": [50] * count,
            "precipitation": [0.0] * count,
            "wind_speed_10m": [5.0] * count,
            "wind_direction_10m": [90] * count,
        },
    }


def test_weather_local_time_converted_to_utc_in_winter() -> None:
    observations, rejected = parse_weather(weather_payload(["2026-11-14T00:00"]))

    assert rejected == []
    assert observations[0].observed_at_utc == datetime(2026, 11, 13, 22, 0, tzinfo=UTC)
    assert observations[0].temperature_c == 1.0


def test_weather_spring_forward_gap() -> None:
    observations, _ = parse_weather(weather_payload(["2026-03-29T02:00", "2026-03-29T04:00"]))

    assert [o.observed_at_utc.hour for o in observations] == [0, 1]


def test_weather_repeated_autumn_hour_resolves_to_distinct_utc_times() -> None:
    times = ["2026-10-25T02:00", "2026-10-25T03:00", "2026-10-25T03:00", "2026-10-25T04:00"]
    observations, rejected = parse_weather(weather_payload(times))

    assert rejected == []
    assert [o.observed_at_utc.hour for o in observations] == [23, 0, 1, 2]


def test_weather_null_values_are_kept_and_bad_rows_are_rejected() -> None:
    payload = weather_payload(["2026-11-14T00:00", "bad", "2026-11-14T02:00"])
    hourly = payload["hourly"]
    assert isinstance(hourly, dict)
    hourly["temperature_2m"][0] = None

    observations, rejected = parse_weather(payload)

    assert len(observations) == 2
    assert observations[0].temperature_c is None
    assert [error.reason for _, error in rejected] == ["invalid_timestamp"]


def test_weather_structurally_invalid_payload_raises() -> None:
    payload = weather_payload(["2026-11-14T00:00"])
    hourly = payload["hourly"]
    assert isinstance(hourly, dict)
    hourly["precipitation"] = []

    with pytest.raises(InvalidRecordError) as error:
        parse_weather(payload)
    assert error.value.reason == "invalid_payload"


@pytest.mark.parametrize("record", [None, "text", 5, ["a"]])
def test_non_object_records_are_rejected(record: object) -> None:
    with pytest.raises(InvalidRecordError) as sensor_error:
        parse_sensor(record)  # type: ignore[arg-type]
    with pytest.raises(InvalidRecordError) as measurement_error:
        parse_measurement(record, ingested_at=INGESTED_AT)  # type: ignore[arg-type]
    assert sensor_error.value.reason == measurement_error.value.reason == "invalid_payload"


def test_naive_ingestion_time_is_rejected() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        parse_measurement(raw_measurement(), ingested_at=datetime(2026, 12, 12, 12, 0))


@pytest.mark.parametrize("timezone", ["Not/AZone", "../x"])
def test_weather_unknown_timezone_is_invalid_payload(timezone: str) -> None:
    with pytest.raises(InvalidRecordError) as error:
        parse_weather(weather_payload(["2026-11-14T00:00"], timezone=timezone))
    assert error.value.reason == "invalid_payload"


@pytest.mark.parametrize("payload", [None, [], "x"])
def test_weather_non_object_payload_is_invalid(payload: object) -> None:
    with pytest.raises(InvalidRecordError):
        parse_weather(payload)  # type: ignore[arg-type]
