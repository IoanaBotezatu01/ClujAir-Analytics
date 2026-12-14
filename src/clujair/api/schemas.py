"""Pydantic response contracts for the versioned API.

Every data endpoint returns ``{"data": ..., "meta": ...}``. ``meta`` says where the
answer came from (``source`` and ``provenance``) and how current it is (``as_of``).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")
Source = Literal["batch", "live", "replay"]
WeatherVariable = Literal[
    "temperature_c",
    "relative_humidity_pct",
    "precipitation_mm",
    "wind_speed_kmh",
    "wind_direction_deg",
]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


class Provenance(_Model):
    layer: Literal["gold", "redis"] = Field(description="Storage layer that answered.")
    dataset: str = Field(description="Gold dataset (or Redis keyspace) that was read.")
    gold_run_id: str | None = None
    silver_run_id: str | None = None
    gold_completed_at: datetime | None = Field(
        default=None, description="When the Gold batch run finished (UTC)."
    )

    model_config = ConfigDict(
        frozen=True,
        json_schema_extra={
            "examples": [
                {
                    "layer": "gold",
                    "dataset": "city_hourly",
                    "gold_run_id": "20261213T101500Z-1a2b3c4d",
                    "silver_run_id": "20261213T100000Z-9f8e7d6c",
                    "gold_completed_at": "2026-12-13T10:16:02Z",
                }
            ]
        },
    )


class Meta(_Model):
    source: Source = Field(description="batch = Gold Parquet in MinIO; live/replay = Redis.")
    as_of: datetime | None = Field(
        description="Latest observation time covered by the data source (UTC)."
    )
    generated_at: datetime = Field(description="When this response was produced (UTC).")
    provenance: Provenance
    count: int = Field(ge=0, description="Number of items in data.")
    limit: int | None = None
    truncated: bool = Field(default=False, description="More rows matched than limit.")
    filters: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class Envelope(_Model, Generic[T]):
    data: T
    meta: Meta


class Sensor(_Model):
    sensor_id: str = Field(examples=["1001"])
    latitude: float | None = Field(examples=[46.7712])
    longitude: float | None = Field(examples=[23.6236])
    sensor_type: str | None = Field(examples=["3"])
    description: str | None = Field(examples=["Piața Unirii"])
    comments: str | None = None
    status: str | None = Field(examples=["ACTIVE"])
    snapshot_date: date | None = Field(description="Catalogue snapshot the row comes from.")
    metrics: list[str] = Field(examples=[["pm10", "pm25"]])
    first_observation: datetime | None
    last_observation: datetime | None
    reading_count: int


class Metric(_Model):
    metric: str = Field(examples=["pm10"])
    unit: str | None = Field(examples=["µg/m³"])
    first_observation: datetime
    last_observation: datetime
    reading_count: int
    flagged_count: int = Field(description="Readings flagged out_of_range (kept in Silver).")
    sensor_count: int
    days_with_data: int


class LatestReading(_Model):
    sensor_id: str = Field(examples=["1001"])
    metric: str = Field(examples=["pm10"])
    unit: str | None = Field(examples=["µg/m³"])
    observed_at_utc: datetime
    value: float = Field(examples=[18.0])
    latitude: float | None
    longitude: float | None
    quality_flags: list[str] = Field(default_factory=list)


class TimeseriesPoint(_Model):
    timestamp: datetime = Field(description="Start of the UTC hour or day.")
    metric: str
    sensor_id: str | None = Field(description="Null for city-level aggregates.")
    unit: str | None
    avg_value: float | None = Field(
        description="Mean of usable readings; city level weights every sensor equally."
    )
    min_value: float | None
    max_value: float | None
    reading_count: int
    flagged_count: int
    sensor_count: int | None = Field(default=None, description="City level only.")
    sensor_coverage_pct: float | None = Field(default=None, description="City level only.")
    hours_covered: int | None = Field(default=None, description="Daily granularity only.")

    model_config = ConfigDict(
        frozen=True,
        json_schema_extra={
            "examples": [
                {
                    "timestamp": "2026-12-01T08:00:00Z",
                    "metric": "pm10",
                    "sensor_id": None,
                    "unit": "µg/m³",
                    "avg_value": 21.4,
                    "min_value": 6.0,
                    "max_value": 48.0,
                    "reading_count": 212,
                    "flagged_count": 0,
                    "sensor_count": 17,
                    "sensor_coverage_pct": 85.0,
                    "hours_covered": None,
                }
            ]
        },
    )


class WeatherPoint(_Model):
    hour_utc: datetime
    metric: str
    unit: str | None
    avg_value: float | None = Field(description="City-level hourly mean of the metric.")
    sensor_count: int
    reading_count: int
    weather_available: bool
    temperature_c: float | None
    relative_humidity_pct: float | None
    precipitation_mm: float | None
    wind_speed_kmh: float | None
    wind_direction_deg: float | None


class Correlation(_Model):
    variable: WeatherVariable
    pairs: int = Field(description="Hours where both the metric and the variable exist.")
    pearson_r: float | None = Field(
        description="Pearson correlation; null with fewer than 3 pairs or no variance."
    )
    metric_mean: float | None
    variable_mean: float | None


class WeatherComparison(_Model):
    series: list[WeatherPoint]
    correlations: list[Correlation] = Field(
        description="Computed over the whole requested range, not only the returned page."
    )


class QualityDay(_Model):
    date: date
    input_rows: int
    accepted_before_dedup: int
    silver_rows: int
    quarantined_rows: int
    missing_field_count: int
    invalid_value_count: int
    invalid_timestamp_count: int
    invalid_position_count: int
    unknown_metric_count: int
    out_of_range_count: int
    exact_duplicates_removed: int
    conflicting_duplicates_removed: int
    active_sensors: int
    covered_hours: int
    hourly_coverage_pct: float
    first_observation: datetime | None
    last_observation: datetime | None
    maximum_gap_minutes: float | None
    gaps_above_threshold: int
    gap_threshold_minutes: int
    weather_hours: int = Field(description="Hours of weather data (24 expected per day).")


class QualityReport(_Model):
    days: list[QualityDay]
    totals: dict[str, int] = Field(description="Sum of each count column over the days.")


class DataRange(_Model):
    first_observation: datetime | None
    last_observation: datetime | None


class Freshness(_Model):
    source: Source
    as_of: datetime | None
    age_seconds: float | None = Field(description="generated_at minus as_of.")
    gold_run_id: str
    gold_completed_at: datetime
    silver_run_id: str | None
    silver_completed_at: datetime | None
    start_date: date
    end_date: date
    measurements: DataRange
    weather: DataRange
    metrics: list[Metric]
    datasets: dict[str, int] = Field(description="Row count of every Gold dataset.")
