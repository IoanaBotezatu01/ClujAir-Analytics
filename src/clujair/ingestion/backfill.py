"""Backfill: fetch N complete UTC days of Pulse.eco and Open-Meteo data into Bronze."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from functools import partial
from typing import Any

from clujair.clients import OpenMeteoClient, PulseEcoClient
from clujair.ingestion.bronze import (
    BronzeStore,
    open_meteo_key,
    pulse_measurements_key,
    pulse_sensors_key,
)
from clujair.ingestion.chunks import ChunkResult, ingest_chunk
from clujair.ingestion.manifest import Manifest, chunk_id
from clujair.ingestion.resilience import Pacer
from clujair.ingestion.sources import (
    PULSE_METRICS,
    fetch_weather_day,
    weather_problem,
    weather_row_count,
)
from clujair.ingestion.windows import day_windows, last_complete_days


@dataclass(frozen=True, slots=True)
class _Job:
    chunk: str
    key: str
    fetch: Callable[[], Any]
    count_rows: Callable[[Any], int]
    validate: Callable[[Any], str | None] | None = None


def _jobs(
    days: int, today: date, pulse: PulseEcoClient, weather: OpenMeteoClient
) -> list[_Job]:
    first, last = last_complete_days(days, today=today)
    windows = day_windows(first, last)

    jobs = [
        _Job(chunk_id(today, "sensors"), pulse_sensors_key(today), pulse.get_sensors, len)
    ]
    jobs += [
        _Job(
            chunk_id(window.day, "weather"),
            open_meteo_key(window.day),
            partial(fetch_weather_day, weather, window.day),
            weather_row_count,
            weather_problem,
        )
        for window in windows
    ]
    # Day by day, so an interrupted run leaves whole days behind.
    jobs += [
        _Job(
            chunk_id(window.day, metric),
            pulse_measurements_key(window.day, metric),
            partial(
                pulse.get_raw_measurements, metric=metric, start=window.start, end=window.end
            ),
            len,
        )
        for window in windows
        for metric in PULSE_METRICS
    ]
    return jobs


def format_result(index: int, total: int, result: ChunkResult) -> str:
    width = len(str(total))
    detail = {
        "fetched": f"rows={result.row_count}",
        "skipped": "already in bronze",
        "failed": result.error or "",
    }[result.outcome]
    return f"[{index:>{width}}/{total}] {result.outcome:<7} {result.chunk}  {detail}"


def summarize(results: list[ChunkResult]) -> dict[str, int]:
    return {
        outcome: sum(result.outcome == outcome for result in results)
        for outcome in ("fetched", "skipped", "failed")
    }


def run_backfill(
    *,
    days: int,
    today: date,
    store: BronzeStore,
    manifest: Manifest,
    pulse: PulseEcoClient,
    weather: OpenMeteoClient,
    pacer: Pacer,
    force: bool = False,
    log: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
) -> list[ChunkResult]:
    """Run every chunk and return one result each; failures never stop the run."""
    jobs = _jobs(days, today, pulse, weather)
    results: list[ChunkResult] = []
    for index, job in enumerate(jobs, start=1):
        result = ingest_chunk(
            chunk=job.chunk,
            key=job.key,
            fetch=job.fetch,
            count_rows=job.count_rows,
            store=store,
            manifest=manifest,
            pacer=pacer,
            force=force,
            validate=job.validate,
            sleep=sleep,
        )
        results.append(result)
        log(format_result(index, len(jobs), result))
    return results
