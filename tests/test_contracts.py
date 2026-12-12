from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from clujair.contracts import Measurement, Sensor


def test_models_are_frozen_and_reject_unknown_fields() -> None:
    sensor = Sensor(
        sensor_id="s1",
        latitude=46.7,
        longitude=23.5,
        sensor_type="3",
        description="",
        comments="",
        status="ACTIVE",
    )

    with pytest.raises(ValidationError):
        sensor.status = "INACTIVE"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        Sensor.model_validate({**sensor.model_dump(), "extra": 1})


def test_measurement_requires_timezone_aware_finite_values() -> None:
    base = {
        "sensor_id": "s1",
        "metric": "pm10",
        "unit": None,
        "latitude": 46.7,
        "longitude": 23.5,
        "ingested_at_utc": datetime(2026, 1, 1, tzinfo=UTC),
    }

    with pytest.raises(ValidationError):
        Measurement(**base, observed_at_utc=datetime(2026, 1, 1), value=1.0)
    with pytest.raises(ValidationError):
        Measurement(**base, observed_at_utc=datetime(2026, 1, 1, tzinfo=UTC), value=float("nan"))
