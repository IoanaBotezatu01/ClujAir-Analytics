"""Deterministic data-quality report for cached Pulse.eco and Open-Meteo data."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from clujair.contracts import Measurement, WeatherObservation
from clujair.normalization import (
    SENSOR_TYPES,
    WEATHER_VARIABLES,
    InvalidRecordError,
    measurement_key,
    parse_measurement,
    parse_sensor,
    parse_weather,
)


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _sorted_counts(counter: Counter[str]) -> dict[str, int]:
    return dict(sorted(counter.items()))


def _time_range(times: Sequence[datetime]) -> dict[str, str] | None:
    if not times:
        return None
    return {"min": _iso(min(times)), "max": _iso(max(times))}


def _rejection(source: str, error: InvalidRecordError, record: object) -> dict[str, Any]:
    return {
        "source": source,
        "reason": error.reason,
        "detail": error.detail,
        "record": dict(record) if isinstance(record, Mapping) else {"value": record},
    }


def _sensor_section(
    raw: Sequence[Mapping[str, Any]], rejected: list[dict[str, Any]]
) -> tuple[dict[str, Any], set[str]]:
    ids: Counter[str] = Counter()
    types: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    for record in raw:
        try:
            sensor = parse_sensor(record)
        except InvalidRecordError as error:
            rejected.append(_rejection("sensors", error, record))
            continue
        ids[sensor.sensor_id] += 1
        types[sensor.sensor_type] += 1
        statuses[sensor.status] += 1
    section = {
        "total": len(raw),
        "accepted": sum(ids.values()),
        "rejected": len(raw) - sum(ids.values()),
        "duplicate_ids": sum(count - 1 for count in ids.values()),
        "by_type": _sorted_counts(types),
        "by_status": _sorted_counts(statuses),
        "unknown_types": sorted(set(types) - set(SENSOR_TYPES)),
    }
    return section, set(ids)


def _measurement_section(
    raw: Sequence[Mapping[str, Any]],
    known_sensors: set[str] | None,
    ingested_at: datetime,
    rejected: list[dict[str, Any]],
) -> dict[str, Any]:
    groups: dict[tuple[str, datetime, str], list[Measurement]] = defaultdict(list)
    accepted = 0
    for record in raw:
        try:
            measurement = parse_measurement(record, ingested_at=ingested_at)
        except InvalidRecordError as error:
            rejected.append(_rejection("measurements", error, record))
            continue
        accepted += 1
        groups[measurement_key(measurement)].append(measurement)

    # The lowest value wins so the report does not depend on input order.
    kept = [min(group, key=lambda m: m.value) for group in groups.values()]
    conflicting = sum(len({m.value for m in group}) > 1 for group in groups.values())
    duplicates = accepted - len(kept)
    flags: Counter[str] = Counter(flag.value for m in kept for flag in m.quality_flags)
    sensor_ids = {m.sensor_id for m in kept}
    return {
        "total": len(raw),
        "accepted": accepted,
        "rejected": len(raw) - accepted,
        "unique": len(kept),
        "duplicates": duplicates,
        "conflicting_duplicates": conflicting,
        "time_range": _time_range([m.observed_at_utc for m in kept]),
        "by_metric": _sorted_counts(Counter(m.metric for m in kept)),
        "unknown_metrics": sorted({m.metric for m in kept if m.unit is None}),
        "quality_flags": _sorted_counts(flags),
        "sensors_reporting": len(sensor_ids),
        "sensors_missing_from_catalogue": (
            None if known_sensors is None else sorted(sensor_ids - known_sensors)
        ),
    }


def _weather_section(
    payload: Mapping[str, Any], rejected: list[dict[str, Any]]
) -> dict[str, Any]:
    try:
        observations, bad_rows = parse_weather(payload)
    except InvalidRecordError as error:
        return {"error": error.reason, "detail": error.detail}
    for row, row_error in bad_rows:
        rejected.append(_rejection("weather", row_error, row))
    return _weather_summary(observations, len(bad_rows))


def _weather_summary(observations: list[WeatherObservation], rejected: int) -> dict[str, Any]:
    missing = {
        field: sum(getattr(o, field) is None for o in observations)
        for field in sorted(WEATHER_VARIABLES.values())
    }
    return {
        "total": len(observations) + rejected,
        "accepted": len(observations),
        "rejected": rejected,
        "duplicates": len(observations) - len({o.observed_at_utc for o in observations}),
        "time_range": _time_range([o.observed_at_utc for o in observations]),
        "missing_values": missing,
    }


def build_quality_report(
    *,
    sensors: Sequence[Mapping[str, Any]] | None,
    measurements: Sequence[Mapping[str, Any]],
    weather: Mapping[str, Any] | None,
    ingested_at: datetime,
) -> dict[str, Any]:
    """Validate raw inputs and summarise them. Identical inputs yield identical reports."""
    if (sensors is not None and not isinstance(sensors, list)) or not isinstance(
        measurements, list
    ):
        raise ValueError("Sensors and measurements must be JSON arrays.")
    rejected: list[dict[str, Any]] = []
    report: dict[str, Any] = {}
    known_sensors: set[str] | None = None
    if sensors is not None:
        report["sensors"], known_sensors = _sensor_section(sensors, rejected)
    report["measurements"] = _measurement_section(
        measurements, known_sensors, ingested_at, rejected
    )
    if weather is not None:
        report["weather"] = _weather_section(weather, rejected)
    report["rejected_records"] = sorted(
        rejected,
        key=lambda item: (
            item["source"],
            item["reason"],
            json.dumps(item["record"], sort_keys=True, default=str),
        ),
    )
    return report
