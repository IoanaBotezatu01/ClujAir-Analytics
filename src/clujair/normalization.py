"""Parsing and normalisation of raw Pulse.eco and Open-Meteo records into canonical contracts."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from clujair.contracts import Measurement, QualityFlag, Sensor, WeatherObservation

MISSING_FIELD = "missing_field"
INVALID_TIMESTAMP = "invalid_timestamp"
INVALID_POSITION = "invalid_position"
INVALID_VALUE = "invalid_value"
INVALID_PAYLOAD = "invalid_payload"

METRIC_UNITS: Mapping[str, str] = {
    "pm10": "µg/m³",
    "pm25": "µg/m³",
    "temperature": "°C",
    "humidity": "%",
    "pressure": "hPa",
    "noise": "dB",
    "noise_dba": "dB(A)",
}

# Plausibility bounds; values outside are flagged, never dropped.
METRIC_RANGES: Mapping[str, tuple[float, float]] = {
    "pm10": (0, 1000),
    "pm25": (0, 1000),
    "temperature": (-50, 60),
    "humidity": (0, 100),
    "pressure": (800, 1100),
    "noise": (0, 140),
    "noise_dba": (0, 140),
}

SENSOR_TYPES: Mapping[str, str] = {
    "0": "MOEPP measurement station",
    "1": "SkopjePulse LoRaWAN sensor v1",
    "2": "SkopjePulse WiFi sensor v1",
    "3": "pulse.eco WiFi sensor v2",
    "4": "pulse.eco LoRaWAN sensor v2",
    "20001": "pengy device v1",
    "20002": "URAD Monitor device",
    "20003": "AirThings platform device",
    "20004": "sensor.community crowdsourced device",
}

_POSITION_SPLIT = re.compile(r"[,\s]+")
_DECIMAL = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")

WEATHER_VARIABLES: Mapping[str, str] = {
    "temperature_2m": "temperature_c",
    "relative_humidity_2m": "relative_humidity_pct",
    "precipitation": "precipitation_mm",
    "wind_speed_10m": "wind_speed_kmh",
    "wind_direction_10m": "wind_direction_deg",
}


class InvalidRecordError(ValueError):
    """A raw record failed structural validation; ``reason`` is a stable code."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


def parse_utc_timestamp(value: object) -> datetime:
    """Parse an ISO-8601 timestamp that carries an offset and return it in UTC."""
    if not isinstance(value, str):
        raise InvalidRecordError(INVALID_TIMESTAMP, repr(value))
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise InvalidRecordError(INVALID_TIMESTAMP, f"missing UTC offset: {value}")
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError):
        raise InvalidRecordError(INVALID_TIMESTAMP, value) from None


def parse_position(value: object) -> tuple[float, float]:
    """Parse a ``"lat,lon"`` (or whitespace-separated) string into numeric coordinates."""
    if not isinstance(value, str):
        raise InvalidRecordError(INVALID_POSITION, repr(value))
    parts = _POSITION_SPLIT.split(value.strip())
    if len(parts) != 2 or not all(_DECIMAL.fullmatch(part) for part in parts):
        raise InvalidRecordError(INVALID_POSITION, value)
    latitude, longitude = float(parts[0]), float(parts[1])
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise InvalidRecordError(INVALID_POSITION, value)
    return latitude, longitude


def parse_number(value: object) -> float:
    """Parse a finite number from a string or numeric value."""
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise InvalidRecordError(INVALID_VALUE, repr(value))
    if isinstance(value, str) and not _DECIMAL.fullmatch(value.strip()):
        raise InvalidRecordError(INVALID_VALUE, value)
    try:
        number = float(value)
    except (ValueError, OverflowError):
        raise InvalidRecordError(INVALID_VALUE, str(value)[:40]) from None
    if not math.isfinite(number):
        raise InvalidRecordError(INVALID_VALUE, str(value))
    return number


def _require_mapping(raw: object) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise InvalidRecordError(INVALID_PAYLOAD, f"expected object, got {type(raw).__name__}")
    return raw


def _required_text(raw: Mapping[str, Any], field: str) -> str:
    value = raw.get(field)
    if value is None or str(value).strip() == "":
        raise InvalidRecordError(MISSING_FIELD, field)
    return str(value).strip()


def parse_sensor(raw: Mapping[str, Any]) -> Sensor:
    """Convert a raw ``/sensor`` record into a ``Sensor``."""
    raw = _require_mapping(raw)
    latitude, longitude = parse_position(_required_text(raw, "position"))
    return Sensor(
        sensor_id=_required_text(raw, "sensorId"),
        latitude=latitude,
        longitude=longitude,
        sensor_type=_required_text(raw, "type"),
        description=str(raw.get("description") or ""),
        comments=str(raw.get("comments") or ""),
        status=_required_text(raw, "status"),
    )


def parse_measurement(raw: Mapping[str, Any], *, ingested_at: datetime) -> Measurement:
    """Convert a raw ``/data24h`` or ``/dataRaw`` record into a ``Measurement``."""
    if ingested_at.tzinfo is None:
        raise ValueError("ingested_at must be timezone-aware")
    raw = _require_mapping(raw)
    sensor_id = _required_text(raw, "sensorId")
    metric = _required_text(raw, "type")
    stamp = _required_text(raw, "stamp")
    position = _required_text(raw, "position")
    raw_value = _required_text(raw, "value")

    observed_at = parse_utc_timestamp(stamp)
    latitude, longitude = parse_position(position)
    value = parse_number(raw_value)

    flags: list[QualityFlag] = []
    bounds = METRIC_RANGES.get(metric)
    if bounds is None:
        flags.append(QualityFlag.UNKNOWN_METRIC)
    elif not bounds[0] <= value <= bounds[1]:
        flags.append(QualityFlag.OUT_OF_RANGE)

    return Measurement(
        sensor_id=sensor_id,
        observed_at_utc=observed_at,
        metric=metric,
        value=value,
        unit=METRIC_UNITS.get(metric),
        latitude=latitude,
        longitude=longitude,
        ingested_at_utc=ingested_at.astimezone(UTC),
        quality_flags=tuple(flags),
    )


def measurement_key(measurement: Measurement) -> tuple[str, datetime, str]:
    """Deduplication key shared across layers."""
    return measurement.sensor_id, measurement.observed_at_utc, measurement.metric


def _parse_local_time(value: object) -> datetime:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            parsed = None
        if parsed is not None and parsed.tzinfo is None:
            return parsed
    raise InvalidRecordError(INVALID_TIMESTAMP, repr(value))


def local_to_utc(local: datetime, tz: ZoneInfo, *, after: datetime | None = None) -> datetime:
    """Convert a naive local time to UTC.

    For the repeated hour at the end of DST, a time that would not advance past ``after``
    is resolved to the second occurrence (``fold=1``).
    """
    utc = local.replace(tzinfo=tz, fold=0).astimezone(UTC)
    if after is not None and utc <= after:
        utc = local.replace(tzinfo=tz, fold=1).astimezone(UTC)
    return utc


def parse_weather(
    payload: Mapping[str, Any],
) -> tuple[list[WeatherObservation], list[tuple[Mapping[str, Any], InvalidRecordError]]]:
    """Convert an Open-Meteo hourly payload into observations plus per-hour rejections."""
    payload = _require_mapping(payload)
    hourly = payload.get("hourly")
    if not isinstance(hourly, Mapping) or not isinstance(hourly.get("time"), list):
        raise InvalidRecordError(INVALID_PAYLOAD, "hourly.time must be an array")
    times: list[Any] = hourly["time"]
    columns: dict[str, list[Any]] = {}
    for source in WEATHER_VARIABLES:
        column = hourly.get(source)
        if not isinstance(column, list) or len(column) != len(times):
            raise InvalidRecordError(INVALID_PAYLOAD, f"hourly.{source} must match hourly.time")
        columns[source] = column

    try:
        latitude, longitude = parse_position(f"{payload['latitude']},{payload['longitude']}")
        tz = ZoneInfo(str(payload.get("timezone", "UTC")))
    except (LookupError, ValueError):
        raise InvalidRecordError(INVALID_PAYLOAD, "latitude, longitude or timezone") from None

    observations: list[WeatherObservation] = []
    rejected: list[tuple[Mapping[str, Any], InvalidRecordError]] = []
    previous: datetime | None = None
    for index, stamp in enumerate(times):
        row = {"time": stamp, **{name: column[index] for name, column in columns.items()}}
        try:
            observed_at = local_to_utc(_parse_local_time(stamp), tz, after=previous)
            values = {
                WEATHER_VARIABLES[name]: (
                    None if column[index] is None else parse_number(column[index])
                )
                for name, column in columns.items()
            }
            observations.append(
                WeatherObservation(
                    latitude=latitude,
                    longitude=longitude,
                    observed_at_utc=observed_at,
                    **values,
                )
            )
            previous = observed_at
        except InvalidRecordError as error:
            rejected.append((row, error))
    return observations, rejected
