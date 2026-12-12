"""Fetch and inspect the most recent Pulse.eco measurements."""

from __future__ import annotations

import json
from collections import Counter

import _project  # noqa: F401

from clujair.clients import PulseEcoClient
from clujair.config import load_settings


def main() -> None:
    settings = load_settings()
    username, password = settings.pulse_credentials()
    client = PulseEcoClient(
        base_url=settings.pulse_eco_base_url,
        username=username,
        password=password,
    )

    measurements = client.get_recent_measurements()
    output_path = settings.data_dir / "pulse_eco_data24h.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(measurements, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    measurement_types = Counter(
        item.get("type", "unknown") for item in measurements
    )
    print("PULSE.ECO DATA VALIDATION")
    print(f"Total measurements: {len(measurements)}")
    for measurement_type, count in sorted(measurement_types.items()):
        print(f"{measurement_type}: {count}")
    print(f"Saved to: {output_path}")


if __name__ == "__main__":
    main()
