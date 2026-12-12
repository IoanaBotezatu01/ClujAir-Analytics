import json
from pathlib import Path

FIXTURE_DIR = Path(__file__).parent / "fixtures"


def test_pulse_fixtures_include_extensible_values() -> None:
    sensors = json.loads((FIXTURE_DIR / "pulse_sensors.json").read_text(encoding="utf-8"))
    measurements = json.loads(
        (FIXTURE_DIR / "pulse_measurements.json").read_text(encoding="utf-8")
    )

    assert {sensor["type"] for sensor in sensors} >= {"3", "20005"}
    assert {measurement.get("type") for measurement in measurements} >= {
        "pm25",
        "pressure",
        "noise_dba",
    }


def test_weather_fixture_has_parallel_hourly_arrays() -> None:
    weather = json.loads((FIXTURE_DIR / "open_meteo.json").read_text(encoding="utf-8"))
    lengths = {len(values) for values in weather["hourly"].values()}

    assert lengths == {2}
