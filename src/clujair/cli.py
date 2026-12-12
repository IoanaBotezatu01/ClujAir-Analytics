"""Command-line entry point for offline ClujAir tooling."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from clujair.config import load_settings
from clujair.quality import build_quality_report


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clujair", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    quality = commands.add_parser("quality", help="Validate cached data and print a JSON report.")
    quality.add_argument("--measurements", type=Path, help="Pulse.eco measurements JSON array.")
    quality.add_argument("--sensors", type=Path, help="Pulse.eco sensors JSON array.")
    quality.add_argument("--weather", type=Path, help="Open-Meteo hourly JSON object.")
    quality.add_argument("--output", type=Path, help="Write the report here instead of stdout.")
    return parser


def _run_quality(args: argparse.Namespace) -> int:
    data_dir = load_settings().data_dir
    measurements_path: Path = args.measurements or data_dir / "pulse_eco_data24h.json"
    sensors_path: Path | None = args.sensors
    weather_path: Path | None = args.weather
    # Defaults are optional inputs; explicitly passed paths must exist.
    if sensors_path is None and (data_dir / "pulse_eco_sensors.json").exists():
        sensors_path = data_dir / "pulse_eco_sensors.json"
    if weather_path is None and (data_dir / "open_meteo_weather.json").exists():
        weather_path = data_dir / "open_meteo_weather.json"

    try:
        report = build_quality_report(
            sensors=_load_json(sensors_path) if sensors_path else None,
            measurements=_load_json(measurements_path),
            weather=_load_json(weather_path) if weather_path else None,
            ingested_at=datetime.now(UTC),
        )
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8", newline="\n")
    else:
        sys.stdout.buffer.write(text.encode("utf-8"))
        sys.stdout.buffer.flush()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "quality":
        return _run_quality(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
