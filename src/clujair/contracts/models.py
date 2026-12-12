"""Canonical records shared by ingestion, processing and the API."""

from __future__ import annotations

from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class QualityFlag(StrEnum):
    """Non-fatal data-quality findings attached to an accepted record."""

    UNKNOWN_METRIC = "unknown_metric"
    OUT_OF_RANGE = "out_of_range"


class _Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Sensor(_Contract):
    """A Pulse.eco sensor. Type and status stay strings so new upstream values pass through."""

    sensor_id: str = Field(min_length=1)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    sensor_type: str
    description: str
    comments: str
    status: str


class Measurement(_Contract):
    """One Pulse.eco reading; the dedup key is (sensor_id, observed_at_utc, metric)."""

    sensor_id: str = Field(min_length=1)
    observed_at_utc: AwareDatetime
    metric: str = Field(min_length=1)
    value: float = Field(allow_inf_nan=False)
    unit: str | None
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    ingested_at_utc: AwareDatetime
    quality_flags: tuple[QualityFlag, ...] = ()


class WeatherObservation(_Contract):
    """Hourly city-level weather for one reference point."""

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    observed_at_utc: AwareDatetime
    temperature_c: float | None
    relative_humidity_pct: float | None
    precipitation_mm: float | None
    wind_speed_kmh: float | None
    wind_direction_deg: float | None
