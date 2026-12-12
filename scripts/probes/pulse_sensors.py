"""Fetch and inspect the Pulse.eco sensor catalogue."""

from __future__ import annotations

import json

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

    sensors = client.get_sensors()
    output_path = settings.data_dir / "pulse_eco_sensors.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(sensors, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    active = sum(sensor.get("status") == "ACTIVE" for sensor in sensors)
    print(f"Total sensors: {len(sensors)}")
    print(f"Active sensors: {active}")
    print(f"Other statuses: {len(sensors) - active}")
    print(f"Saved to: {output_path}")


if __name__ == "__main__":
    main()
