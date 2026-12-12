"""Inspect the shape and missing fields of a cached Pulse.eco response."""

from __future__ import annotations

import json

import _project  # noqa: F401

from clujair.config import load_settings


def main() -> None:
    settings = load_settings()
    data_path = settings.data_dir / "pulse_eco_data24h.json"
    measurements = json.loads(data_path.read_text(encoding="utf-8"))

    print(f"TOTAL RECORDS: {len(measurements)}")
    if not measurements:
        print("No measurements available.")
        return

    fields = sorted({field for item in measurements for field in item})
    print(f"AVAILABLE FIELDS: {fields}")
    print("MISSING VALUES:")
    for field in fields:
        missing = sum(item.get(field) in (None, "") for item in measurements)
        print(f"{field}: {missing}")


if __name__ == "__main__":
    main()
