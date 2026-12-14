"""Historical ClujAir API served from the published Gold Parquet run.

Every ``/api/v1`` endpoint answers ``{data, meta}``. ``meta.source`` is ``batch`` for
Gold reads; ``meta.as_of`` is the latest observation that Gold run covers. The latest
reading endpoint consults an optional live store first (Redis, wired in Step 11) and
falls back to the most recent Gold value while that store is absent or empty.
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal, Protocol, get_args

import pyarrow.dataset as ds
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from clujair.api import schemas
from clujair.api.gold_store import GoldManifest, GoldStore, GoldUnavailableError
from clujair.api.logs import configure_logging
from clujair.config import load_settings

log = logging.getLogger("clujair.api")

DEFAULT_LIMIT = 500
MAX_LIMIT = 5000
DEFAULT_HOURLY_WINDOW = timedelta(days=7)
QUALITY_COUNT_FIELDS = (
    "input_rows",
    "accepted_before_dedup",
    "silver_rows",
    "quarantined_rows",
    "missing_field_count",
    "invalid_value_count",
    "invalid_timestamp_count",
    "invalid_position_count",
    "unknown_metric_count",
    "out_of_range_count",
    "exact_duplicates_removed",
    "conflicting_duplicates_removed",
    "gaps_above_threshold",
    "weather_hours",
)
NOT_CAUSAL = (
    "Weather is city-level context from one reference point. Correlations are descriptive "
    "associations and do not imply that weather causes the observed values."
)


class LiveReadings(Protocol):
    """Recent state (Redis). Returning an empty list means: fall back to Gold."""

    source: Literal["live", "replay"]

    def latest(
        self, sensor_id: str | None, metric: str | None
    ) -> tuple[list[schemas.LatestReading], datetime | None]: ...


def create_app(
    store: GoldStore | None = None, live: LiveReadings | None = None
) -> FastAPI:
    """Build the app. Tests inject a fixture store; production reads settings lazily."""
    configure_logging()
    app = FastAPI(
        title="ClujAir Analytics API",
        version="1.0.0",
        description=(
            "Historical air-quality and weather analytics for Cluj-Napoca, served from the "
            "Gold layer. Timestamps are UTC ISO-8601. Readings are descriptive data, not an "
            "official assessment or health advice."
        ),
    )
    app.state.store = store
    app.state.live = live

    @app.middleware("http")
    async def access_log(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["x-request-id"] = request_id
            return response
        finally:
            log.info(
                "request",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "query": request.url.query or None,
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )

    @app.exception_handler(GoldUnavailableError)
    async def gold_unavailable(_: Request, error: GoldUnavailableError) -> JSONResponse:
        log.warning("gold_unavailable", extra={"error": str(error)})
        return JSONResponse(
            status_code=503,
            content={"detail": "Gold data is not available yet.", "reason": str(error)},
        )

    _register_routes(app)
    return app


def get_store(request: Request) -> GoldStore:
    store: GoldStore | None = request.app.state.store
    if store is None:
        store = GoldStore.from_settings(load_settings())
        request.app.state.store = store
    return store


StoreDep = Annotated[GoldStore, Depends(get_store)]
MetricQuery = Annotated[str, Query(min_length=1, max_length=64, examples=["pm10"])]
SensorQuery = Annotated[
    str | None, Query(min_length=1, max_length=64, description="Pulse.eco sensor ID.")
]
StartQuery = Annotated[
    datetime | None,
    Query(description="Inclusive UTC start. Naive values are read as UTC.",
          examples=["2026-12-01T00:00:00Z"]),
]
EndQuery = Annotated[
    datetime | None,
    Query(description="Inclusive UTC end. Naive values are read as UTC.",
          examples=["2026-12-07T23:00:00Z"]),
]
LimitQuery = Annotated[int, Query(ge=1, le=MAX_LIMIT, description="Maximum rows (≤ 5000).")]


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _meta(
    manifest: GoldManifest,
    dataset: str,
    count: int,
    *,
    limit: int | None = None,
    truncated: bool = False,
    filters: dict[str, Any] | None = None,
    notes: Sequence[str] = (),
) -> schemas.Meta:
    return schemas.Meta(
        source="batch",
        as_of=manifest.as_of,
        generated_at=datetime.now(UTC),
        provenance=schemas.Provenance(
            layer="gold",
            dataset=dataset,
            gold_run_id=manifest.run_id,
            silver_run_id=manifest.silver_run_id,
            gold_completed_at=manifest.completed_at,
        ),
        count=count,
        limit=limit,
        truncated=truncated,
        filters={key: value for key, value in (filters or {}).items() if value is not None},
        notes=list(notes),
    )


def _known_metrics(store: GoldStore) -> dict[str, dict[str, Any]]:
    return {row["metric"]: row for row in store.rows("availability")}


def _require_metric(store: GoldStore, metric: str) -> None:
    known = _known_metrics(store)
    if metric not in known:
        raise HTTPException(
            404, f"Unknown metric {metric!r}. Available: {', '.join(sorted(known)) or 'none'}."
        )


def _require_sensor(store: GoldStore, sensor_id: str) -> None:
    if not store.read("sensors", where=ds.field("sensor_id") == sensor_id).num_rows:
        raise HTTPException(404, f"Unknown sensor {sensor_id!r}.")


def _time_range(
    manifest: GoldManifest, start: datetime | None, end: datetime | None, default: timedelta | None
) -> tuple[datetime, datetime]:
    """Resolve the inclusive UTC range; defaults end at the data's as_of."""
    data_start = datetime.combine(manifest.start_date, datetime.min.time(), UTC)
    data_end = manifest.as_of or datetime.combine(manifest.end_date, datetime.max.time(), UTC)
    resolved_end = _utc(end) or data_end
    if start is not None:
        resolved_start = _utc(start)
    elif default is not None:
        resolved_start = max(data_start, resolved_end - default)
    else:
        resolved_start = data_start
    assert resolved_start is not None
    if resolved_start > resolved_end:
        raise HTTPException(422, "start must be on or before end.")
    return resolved_start, resolved_end


def _page(rows: list[dict[str, Any]], limit: int) -> tuple[list[dict[str, Any]], bool]:
    return rows[:limit], len(rows) > limit


def _pearson(pairs: list[tuple[float, float]]) -> float | None:
    if len(pairs) < 3:
        return None
    mean_x = sum(x for x, _ in pairs) / len(pairs)
    mean_y = sum(y for _, y in pairs) / len(pairs)
    sxx = sum((x - mean_x) ** 2 for x, _ in pairs)
    syy = sum((y - mean_y) ** 2 for _, y in pairs)
    if sxx == 0 or syy == 0:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in pairs)
    return round(sxy / math.sqrt(sxx * syy), 4)


def _register_routes(app: FastAPI) -> None:  # noqa: C901 - one place lists every route
    @app.get("/health/live", tags=["health"])
    def liveness() -> dict[str, str]:
        """Report that the API process is running."""
        return {"status": "ok"}

    @app.get(
        "/health/ready",
        tags=["health"],
        responses={503: {"description": "Gold is not published or MinIO is unreachable."}},
    )
    def readiness(store: StoreDep) -> JSONResponse:
        """Ready once the published Gold pointer can be read from storage."""
        try:
            manifest = store.manifest(refresh=True)
        except GoldUnavailableError as error:
            return JSONResponse(
                status_code=503,
                content={"status": "not_ready", "store": store.description, "reason": str(error)},
            )
        return JSONResponse(
            {
                "status": "ready",
                "store": store.description,
                "gold_run_id": manifest.run_id,
                "as_of": manifest.as_of.isoformat() if manifest.as_of else None,
            }
        )

    @app.get("/api/v1/sensors", tags=["catalogue"])
    def sensors(
        store: StoreDep,
        metric: Annotated[str | None, Query(description="Only sensors reporting it.")] = None,
    ) -> schemas.Envelope[list[schemas.Sensor]]:
        """Sensor catalogue (latest snapshot) with each sensor's observed metrics and range."""
        manifest = store.manifest()
        rows = store.rows("sensors", sort=[("sensor_id", "ascending")])
        if metric is not None:
            rows = [row for row in rows if metric in (row.get("metrics") or [])]
        data = [schemas.Sensor.model_validate(row) for row in rows]
        return schemas.Envelope(
            data=data, meta=_meta(manifest, "sensors", len(data), filters={"metric": metric})
        )

    @app.get("/api/v1/metrics", tags=["catalogue"])
    def metrics(store: StoreDep) -> schemas.Envelope[list[schemas.Metric]]:
        """Metrics present in Gold with units and data-availability ranges."""
        manifest = store.manifest()
        data = [
            schemas.Metric.model_validate(row)
            for row in store.rows("availability", sort=[("metric", "ascending")])
        ]
        return schemas.Envelope(data=data, meta=_meta(manifest, "availability", len(data)))

    @app.get("/api/v1/readings/latest", tags=["readings"])
    def latest_readings(
        request: Request, store: StoreDep, sensor_id: SensorQuery = None,
        metric: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    ) -> schemas.Envelope[list[schemas.LatestReading]]:
        """Latest value per sensor and metric: live state first, otherwise the Gold batch."""
        live: LiveReadings | None = request.app.state.live
        filters = {"sensor_id": sensor_id, "metric": metric}
        if live is not None:
            readings, as_of = live.latest(sensor_id, metric)
            if readings:
                meta = schemas.Meta(
                    source=live.source,
                    as_of=as_of,
                    generated_at=datetime.now(UTC),
                    provenance=schemas.Provenance(layer="redis", dataset="latest"),
                    count=len(readings),
                    filters={k: v for k, v in filters.items() if v is not None},
                )
                return schemas.Envelope(data=readings, meta=meta)
        manifest = store.manifest()
        where = None
        if sensor_id is not None:
            where = ds.field("sensor_id") == sensor_id
        if metric is not None:
            condition = ds.field("metric") == metric
            where = condition if where is None else where & condition
        rows = store.rows(
            "latest_readings",
            where=where,
            sort=[("metric", "ascending"), ("sensor_id", "ascending")],
        )
        data = [schemas.LatestReading.model_validate(row) for row in rows]
        notes = ["Batch fallback: live state is unavailable; values are the last Gold readings."]
        return schemas.Envelope(
            data=data,
            meta=_meta(manifest, "latest_readings", len(data), filters=filters, notes=notes),
        )

    @app.get("/api/v1/timeseries", tags=["history"])
    def timeseries(
        store: StoreDep,
        metric: MetricQuery,
        sensor_id: SensorQuery = None,
        start: StartQuery = None,
        end: EndQuery = None,
        granularity: Annotated[Literal["hour", "day"], Query()] = "hour",
        limit: LimitQuery = DEFAULT_LIMIT,
    ) -> schemas.Envelope[list[schemas.TimeseriesPoint]]:
        """Ascending hourly or daily series for one metric, city-wide or for one sensor.

        Without ``start`` the hourly series covers the last 7 days of data and the daily
        series covers the whole Gold range.
        """
        manifest = store.manifest()
        _require_metric(store, metric)
        if sensor_id is not None:
            _require_sensor(store, sensor_id)
        default = DEFAULT_HOURLY_WINDOW if granularity == "hour" else None
        first, last = _time_range(manifest, start, end, default)
        level = "sensor" if sensor_id else "city"
        dataset = f"{level}_{'hourly' if granularity == 'hour' else 'daily'}"
        where = ds.field("metric") == metric
        if sensor_id is not None:
            where = where & (ds.field("sensor_id") == sensor_id)
        if granularity == "hour":
            hour_start = first.replace(minute=0, second=0, microsecond=0)
            where = where & (ds.field("hour_utc") >= hour_start) & (ds.field("hour_utc") <= last)
            order = [("hour_utc", "ascending")]
        else:
            order = [("date", "ascending")]
        rows = store.rows(dataset, dates=(first.date(), last.date()), where=where, sort=order)
        page, truncated = _page(rows, limit)
        data = []
        for row in page:
            timestamp = (
                row["hour_utc"]
                if granularity == "hour"
                else datetime.combine(date.fromisoformat(row["date"]), datetime.min.time(), UTC)
            )
            data.append(
                schemas.TimeseriesPoint.model_validate(
                    {**row, "timestamp": timestamp, "sensor_id": row.get("sensor_id")}
                )
            )
        filters = {
            "metric": metric,
            "sensor_id": sensor_id,
            "granularity": granularity,
            "start": first.isoformat(),
            "end": last.isoformat(),
        }
        return schemas.Envelope(
            data=data,
            meta=_meta(
                manifest, dataset, len(data), limit=limit, truncated=truncated, filters=filters
            ),
        )

    @app.get("/api/v1/weather-comparison", tags=["history"])
    def weather_comparison(
        store: StoreDep,
        metric: MetricQuery,
        start: StartQuery = None,
        end: EndQuery = None,
        limit: LimitQuery = DEFAULT_LIMIT,
    ) -> schemas.Envelope[schemas.WeatherComparison]:
        """Hourly city-level metric aligned with weather on the UTC hour, plus Pearson r.

        Without ``start`` the range covers the last 7 days of data.
        """
        manifest = store.manifest()
        _require_metric(store, metric)
        first, last = _time_range(manifest, start, end, DEFAULT_HOURLY_WINDOW)
        hour_start = first.replace(minute=0, second=0, microsecond=0)
        where = (
            (ds.field("metric") == metric)
            & (ds.field("hour_utc") >= hour_start)
            & (ds.field("hour_utc") <= last)
        )
        rows = store.rows(
            "weather_comparison",
            dates=(first.date(), last.date()),
            where=where,
            sort=[("hour_utc", "ascending")],
        )
        correlations = []
        for variable in get_args(schemas.WeatherVariable):
            pairs = [
                (row["avg_value"], row[variable])
                for row in rows
                if row.get("avg_value") is not None and row.get(variable) is not None
            ]
            correlations.append(
                schemas.Correlation(
                    variable=variable,
                    pairs=len(pairs),
                    pearson_r=_pearson(pairs),
                    metric_mean=sum(x for x, _ in pairs) / len(pairs) if pairs else None,
                    variable_mean=sum(y for _, y in pairs) / len(pairs) if pairs else None,
                )
            )
        page, truncated = _page(rows, limit)
        series = [schemas.WeatherPoint.model_validate(row) for row in page]
        filters = {"metric": metric, "start": first.isoformat(), "end": last.isoformat()}
        return schemas.Envelope(
            data=schemas.WeatherComparison(series=series, correlations=correlations),
            meta=_meta(
                manifest,
                "weather_comparison",
                len(series),
                limit=limit,
                truncated=truncated,
                filters=filters,
                notes=[NOT_CAUSAL],
            ),
        )

    @app.get("/api/v1/quality", tags=["quality"])
    def quality(
        store: StoreDep,
        start: Annotated[date | None, Query(description="Inclusive UTC date.")] = None,
        end: Annotated[date | None, Query(description="Inclusive UTC date.")] = None,
    ) -> schemas.Envelope[schemas.QualityReport]:
        """Daily data-quality statistics: gaps, duplicates, invalid records, coverage."""
        manifest = store.manifest()
        if start is not None and end is not None and start > end:
            raise HTTPException(422, "start must be on or before end.")
        rows = store.rows("quality", dates=(start, end), sort=[("date", "ascending")])
        days = [
            schemas.QualityDay.model_validate(
                {
                    **{name: row.get(name) or 0 for name in QUALITY_COUNT_FIELDS},
                    **{k: v for k, v in row.items() if k not in QUALITY_COUNT_FIELDS},
                    "active_sensors": row.get("active_sensors") or 0,
                    "covered_hours": row.get("covered_hours") or 0,
                    "hourly_coverage_pct": row.get("hourly_coverage_pct") or 0.0,
                    "gap_threshold_minutes": row.get("gap_threshold_minutes") or 0,
                }
            )
            for row in rows
        ]
        totals = {name: sum(getattr(day, name) for day in days) for name in QUALITY_COUNT_FIELDS}
        return schemas.Envelope(
            data=schemas.QualityReport(days=days, totals=totals),
            meta=_meta(
                manifest,
                "quality",
                len(days),
                filters={
                    "start": start.isoformat() if start else None,
                    "end": end.isoformat() if end else None,
                },
            ),
        )

    @app.get("/api/v1/freshness", tags=["quality"])
    def freshness(store: StoreDep) -> schemas.Envelope[schemas.Freshness]:
        """How current the batch data is and which ranges each dataset covers."""
        manifest = store.manifest()
        summary = manifest.raw.get("freshness", {})
        now = datetime.now(UTC)
        metric_rows = store.rows("availability", sort=[("metric", "ascending")])
        data = schemas.Freshness(
            source="batch",
            as_of=manifest.as_of,
            age_seconds=(now - manifest.as_of).total_seconds() if manifest.as_of else None,
            gold_run_id=manifest.run_id,
            gold_completed_at=manifest.completed_at,
            silver_run_id=manifest.silver_run_id,
            silver_completed_at=manifest.silver_completed_at,
            start_date=manifest.start_date,
            end_date=manifest.end_date,
            measurements=schemas.DataRange.model_validate(summary.get("measurements", {})),
            weather=schemas.DataRange.model_validate(summary.get("weather", {})),
            metrics=[schemas.Metric.model_validate(row) for row in metric_rows],
            datasets=manifest.datasets,
        )
        return schemas.Envelope(data=data, meta=_meta(manifest, "manifest", 1))


app = create_app()
