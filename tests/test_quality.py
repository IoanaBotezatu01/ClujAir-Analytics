import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from clujair.cli import main
from clujair.quality import build_quality_report

FIXTURE_DIR = Path(__file__).parent / "fixtures"
INGESTED_AT = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def load(name: str) -> Any:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def fixture_report() -> dict[str, Any]:
    return build_quality_report(
        sensors=load("pulse_sensors.json"),
        measurements=load("pulse_measurements.json"),
        weather=load("open_meteo.json"),
        ingested_at=INGESTED_AT,
    )


def test_report_counts_duplicates_flags_and_rejections() -> None:
    measurements = fixture_report()["measurements"]

    assert measurements["total"] == 15
    assert measurements["accepted"] == 10
    assert measurements["rejected"] == 5
    assert measurements["duplicates"] == 2
    assert measurements["conflicting_duplicates"] == 1
    assert measurements["unique"] == 8
    assert measurements["unknown_metrics"] == ["co2"]
    assert measurements["quality_flags"] == {"out_of_range": 1, "unknown_metric": 1}
    assert measurements["sensors_missing_from_catalogue"] == ["sensor-ghost"]


def test_report_lists_rejections_with_reasons() -> None:
    reasons = [(r["source"], r["reason"]) for r in fixture_report()["rejected_records"]]

    assert reasons == [
        ("measurements", "invalid_position"),
        ("measurements", "invalid_timestamp"),
        ("measurements", "invalid_timestamp"),
        ("measurements", "invalid_value"),
        ("measurements", "missing_field"),
        ("sensors", "invalid_position"),
        ("sensors", "missing_field"),
    ]


def test_report_sensor_and_weather_sections() -> None:
    report = fixture_report()

    assert report["sensors"]["unknown_types"] == ["20005"]
    assert report["sensors"]["accepted"] == 3
    assert report["weather"]["accepted"] == 2
    assert report["weather"]["time_range"] == {
        "min": "2026-11-13T22:00:00Z",
        "max": "2026-11-13T23:00:00Z",
    }


def test_report_is_deterministic_and_independent_of_input_order() -> None:
    reversed_report = build_quality_report(
        sensors=list(reversed(load("pulse_sensors.json"))),
        measurements=list(reversed(load("pulse_measurements.json"))),
        weather=load("open_meteo.json"),
        ingested_at=datetime(2030, 1, 1, tzinfo=UTC),
    )

    assert json.dumps(fixture_report(), sort_keys=True) == json.dumps(
        reversed_report, sort_keys=True
    )


def test_conflicting_duplicates_do_not_depend_on_input_order() -> None:
    base = {
        "sensorId": "s1",
        "stamp": "2026-12-11T20:00:00Z",
        "type": "pm10",
        "position": "46.7,23.5",
    }
    records = [{**base, "value": "5"}, {**base, "value": "5000"}]

    forward = build_quality_report(
        sensors=None, measurements=records, weather=None, ingested_at=INGESTED_AT
    )
    backward = build_quality_report(
        sensors=None, measurements=records[::-1], weather=None, ingested_at=INGESTED_AT
    )

    assert forward == backward
    assert forward["measurements"]["conflicting_duplicates"] == 1
    assert forward["measurements"]["duplicates"] == 1


def test_non_object_records_are_reported_as_rejections() -> None:
    report = build_quality_report(
        sensors=[None], measurements=["x", 3], weather=None, ingested_at=INGESTED_AT
    )

    assert report["measurements"]["rejected"] == 2
    assert {r["reason"] for r in report["rejected_records"]} == {"invalid_payload"}


@pytest.mark.parametrize("sensors, measurements", [({}, []), ([], {}), (None, "x")])
def test_wrong_top_level_shape_raises(sensors: Any, measurements: Any) -> None:
    with pytest.raises(ValueError, match="JSON arrays"):
        build_quality_report(
            sensors=sensors, measurements=measurements, weather=None, ingested_at=INGESTED_AT
        )


def test_weather_duplicate_hours_are_reported() -> None:
    payload = load("open_meteo.json")
    payload["timezone"] = "UTC"
    for column in payload["hourly"].values():
        column[1] = column[0]

    report = build_quality_report(
        sensors=None, measurements=[], weather=payload, ingested_at=INGESTED_AT
    )

    assert report["weather"]["duplicates"] == 1


def test_report_without_optional_inputs_omits_sections() -> None:
    report = build_quality_report(
        sensors=None, measurements=[], weather=None, ingested_at=INGESTED_AT
    )

    assert set(report) == {"measurements", "rejected_records"}
    assert report["measurements"]["time_range"] is None


def test_invalid_weather_payload_is_reported_not_raised() -> None:
    report = build_quality_report(
        sensors=None, measurements=[], weather={"hourly": {}}, ingested_at=INGESTED_AT
    )

    assert report["weather"]["error"] == "invalid_payload"


def test_cli_output_matches_golden_report(tmp_path: Path) -> None:
    output = tmp_path / "report.json"

    code = main(
        [
            "quality",
            "--sensors",
            str(FIXTURE_DIR / "pulse_sensors.json"),
            "--measurements",
            str(FIXTURE_DIR / "pulse_measurements.json"),
            "--weather",
            str(FIXTURE_DIR / "open_meteo.json"),
            "--output",
            str(output),
        ]
    )

    assert code == 0
    assert output.read_bytes() == (FIXTURE_DIR / "quality_report.json").read_bytes()


def test_cli_reports_missing_input_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["quality", "--measurements", str(tmp_path / "missing.json")])

    assert code == 2
    assert "error:" in capsys.readouterr().err
