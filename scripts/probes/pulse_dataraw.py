"""Probe Pulse.eco /dataRaw for one complete UTC day and several metric types."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import _project  # noqa: F401
import requests

from clujair.config import load_settings

METRICS = ("pm10", "pm25", "temperature", "humidity", "noise", "pressure", "noise_dba", "co2")


def main() -> None:
    settings = load_settings()
    username, password = settings.pulse_credentials()

    day = (datetime.now(UTC) - timedelta(days=1)).date()
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    end = start + timedelta(days=1)
    print(f"Window: {start.isoformat()} -> {end.isoformat()}")

    out_dir = settings.data_dir / "probes"
    out_dir.mkdir(parents=True, exist_ok=True)

    for metric in METRICS:
        response = requests.get(
            f"{settings.pulse_eco_base_url}/dataRaw",
            params={"type": metric, "from": start.isoformat(), "to": end.isoformat()},
            auth=(username, password),
            timeout=60,
        )
        print(f"\n[{metric}] HTTP {response.status_code}")
        if not response.ok:
            print(f"  body: {response.text[:200]!r}")
            continue

        rows = response.json()
        (out_dir / f"dataRaw_{day}_{metric}.json").write_text(
            json.dumps(rows, indent=2), encoding="utf-8"
        )
        stamps = sorted(row["stamp"] for row in rows)
        print(f"  rows: {len(rows)}  sensors: {len({row['sensorId'] for row in rows})}")
        if rows:
            print(f"  first stamp: {stamps[0]}  last stamp: {stamps[-1]}")
            print(f"  sample: {rows[0]}")


if __name__ == "__main__":
    main()
