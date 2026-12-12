"""Fetch and inspect a small Open-Meteo historical weather range."""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta

import _project  # noqa: F401

from clujair.clients import OpenMeteoClient
from clujair.config import load_settings

CLUJ_LATITUDE = 46.7712
CLUJ_LONGITUDE = 23.6236


def parse_args() -> argparse.Namespace:
    yesterday = date.today() - timedelta(days=1)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", type=date.fromisoformat, default=yesterday)
    parser.add_argument("--end-date", type=date.fromisoformat, default=yesterday)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    settings = load_settings()
    client = OpenMeteoClient(base_url=settings.open_meteo_base_url)
    weather = client.get_hourly_weather(
        latitude=CLUJ_LATITUDE,
        longitude=CLUJ_LONGITUDE,
        start_date=args.start_date,
        end_date=args.end_date,
    )

    output_path = settings.data_dir / "open_meteo_weather.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(weather, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    hourly = weather.get("hourly", {})
    times = hourly.get("time", []) if isinstance(hourly, dict) else []
    print("OPEN-METEO API VALIDATION")
    print(f"Location: {weather.get('latitude')}, {weather.get('longitude')}")
    print(f"Timezone: {weather.get('timezone')}")
    print(f"Total hourly records: {len(times)}")
    print(f"Saved to: {output_path}")


if __name__ == "__main__":
    main()
