"""Print basic quality statistics for a cached Pulse.eco response."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime

import _project  # noqa: F401

from clujair.config import load_settings


def main() -> None:
    settings = load_settings()
    data_path = settings.data_dir / "pulse_eco_data24h.json"
    measurements = json.loads(data_path.read_text(encoding="utf-8"))

    keys = [
        (item.get("sensorId"), item.get("stamp"), item.get("type"))
        for item in measurements
    ]
    timestamps: list[datetime] = []
    invalid_values: Counter[str] = Counter()

    for item in measurements:
        try:
            timestamps.append(datetime.fromisoformat(item["stamp"]))
        except (KeyError, TypeError, ValueError):
            pass
        try:
            float(item["value"])
        except (KeyError, TypeError, ValueError):
            invalid_values[str(item.get("type", "unknown"))] += 1

    print("PULSE.ECO DATA QUALITY REPORT")
    print(f"Total records: {len(measurements)}")
    print(f"Duplicate measurements: {len(keys) - len(set(keys))}")
    print(f"Valid timestamps: {len(timestamps)}")
    print(f"Invalid timestamps: {len(measurements) - len(timestamps)}")
    print(f"Unique sensors: {len({item.get('sensorId') for item in measurements})}")
    print(f"Invalid numerical values: {dict(invalid_values)}")
    if timestamps:
        print(f"Oldest measurement: {min(timestamps).isoformat()}")
        print(f"Newest measurement: {max(timestamps).isoformat()}")


if __name__ == "__main__":
    main()
