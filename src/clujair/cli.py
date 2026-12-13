"""Command-line entry point for ClujAir tooling."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from clujair.clients import OpenMeteoClient, PulseEcoClient
from clujair.config import ConfigurationError, load_settings
from clujair.ingestion.backfill import run_backfill, summarize
from clujair.ingestion.bronze import BronzeStore
from clujair.ingestion.manifest import Manifest
from clujair.ingestion.resilience import Pacer
from clujair.quality import build_quality_report


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _non_negative_float(value: str) -> float:
    number = float(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return number


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clujair", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    quality = commands.add_parser("quality", help="Validate cached data and print a JSON report.")
    quality.add_argument("--measurements", type=Path, help="Pulse.eco measurements JSON array.")
    quality.add_argument("--sensors", type=Path, help="Pulse.eco sensors JSON array.")
    quality.add_argument("--weather", type=Path, help="Open-Meteo hourly JSON object.")
    quality.add_argument("--output", type=Path, help="Write the report here instead of stdout.")

    backfill = commands.add_parser(
        "backfill", help="Fetch complete UTC days of Pulse.eco and Open-Meteo data into MinIO."
    )
    backfill.add_argument("--days", type=_positive_int, default=30, help="Days to fetch (30).")
    backfill.add_argument(
        "--force", action="store_true", help="Refetch finished chunks and overwrite Bronze."
    )
    backfill.add_argument(
        "--pace",
        type=_non_negative_float,
        default=1.0,
        help="Minimum seconds between API requests (1.0).",
    )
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


def _run_backfill(args: argparse.Namespace) -> int:
    settings = load_settings()
    try:
        username, password = settings.pulse_credentials()
    except ConfigurationError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    store = BronzeStore.from_settings(settings)
    try:
        manifest = Manifest.load(store)
    except (BotoCoreError, ClientError) as error:
        print(
            f"error: cannot use MinIO at {settings.minio_endpoint} "
            f"({type(error).__name__}). Is Docker running?",
            file=sys.stderr,
        )
        return 2

    results = run_backfill(
        days=args.days,
        today=datetime.now(UTC).date(),
        store=store,
        manifest=manifest,
        pulse=PulseEcoClient(
            base_url=settings.pulse_eco_base_url,
            username=username,
            password=password,
            timeout_seconds=60,
        ),
        weather=OpenMeteoClient(base_url=settings.open_meteo_base_url, timeout_seconds=60),
        pacer=Pacer(args.pace),
        force=args.force,
        log=partial(print, flush=True),
    )

    counts = summarize(results)
    print(
        f"\nDone: {counts['fetched']} fetched, {counts['skipped']} skipped, "
        f"{counts['failed']} failed."
    )
    failures = [result for result in results if result.outcome == "failed"]
    for result in failures:
        print(f"  FAILED {result.chunk}: {result.error}")
    if failures:
        print("Rerun the same command to retry only the failed chunks.")
    return 1 if failures else 0


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "quality":
        return _run_quality(args)
    if args.command == "backfill":
        return _run_backfill(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
