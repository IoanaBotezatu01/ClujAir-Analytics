# ClujAir Course MVP Implementation Plan

## Summary

Build the exact Deliverable 2 stack as a local Windows/Docker Compose system:

`Pulse.eco + Open-Meteo → Python ingestion → MinIO/Kafka → Spark → Redis → FastAPI → Streamlit`

The batch path will process 30 days of history. The streaming path will support both live Pulse.eco polling and deterministic replay. Every step ends with a runnable checkpoint; no step leaves the repository in a broken intermediate state.

Current baseline:

- Docker Desktop and Compose are installed, but the Docker engine must be started.
- Host Java is absent; Spark and Java will run only inside containers.
- Existing files in `tests/` are exploratory scripts rather than automated tests.
- Scripts incorrectly look for `config/.env`, while `.env` is currently at repository root.
- Cached Pulse.eco data contains undocumented `pressure`, `noise_dba`, and sensor type `20005`; schemas must permit new values.

## Prerequisites

1. Enable WSL2 and start Docker Desktop in Linux-container mode.
2. Allocate approximately 4 CPUs, 10 GB RAM, and 20 GB free disk to Docker.
3. Verify PowerShell, Git, Docker, and Compose:
   - `git --version`
   - `docker version`
   - `docker compose version`
   - `docker run --rm hello-world`
4. Use Python 3.11 in application containers. A host virtual environment is optional; host Java is not required.
5. Keep Pulse.eco credentials in root `.env`; commit only `.env.example`.
6. Confirm with the instructor that periodic polling plus timestamp-ordered replay satisfies the streaming requirement.
7. Pin Python dependencies and immutable container versions during bootstrap. Use Spark 3.5.x with Java 17 and Kafka 3.9.x in KRaft mode.

## Contracts and Layer Boundaries

### Canonical records

- `Sensor`: `sensor_id`, latitude, longitude, type, description, comments, status.
- `Measurement`: `sensor_id`, `observed_at_utc`, metric, numeric value, unit, coordinates, ingestion timestamp, quality flags.
- `WeatherObservation`: reference-point coordinates, timestamp UTC, temperature, humidity, precipitation, wind speed, and wind direction.
- `AirQualityEventV1`: schema version, deterministic event ID, source, mode (`live` or `replay`), sensor ID, observed/ingested timestamps, metric, value, unit, and coordinates.
- Treat metric and sensor-type identifiers as extensible strings. Known mappings provide units, but unknown values are preserved with a null unit and quality flag.
- Convert all source timestamps to UTC internally; display them in `Europe/Bucharest`.
- Deduplication key: `(sensor_id, observed_at_utc, metric)`.
- Structurally invalid records go to quarantine/dead-letter storage. Plausibility outliers remain available with flags instead of being silently deleted.

### Storage

Use one persistent MinIO data bucket with these prefixes:

- `bronze/pulse/sensors/ingestion_date=...`
- `bronze/pulse/measurements/observed_date=...`
- `bronze/open_meteo/observed_date=...`
- `silver/sensors/snapshot_date=...`
- `silver/measurements/event_date=.../metric=...`
- `silver/weather/event_date=...`
- `silver/quarantine/source=.../event_date=...`
- `gold/sensor_hourly/date=...`
- `gold/city_hourly/date=...`
- `gold/city_daily/date=...`
- `gold/weather_comparison/date=...`
- `gold/quality/date=...`

Bronze remains immutable source JSON/JSONL. Silver and Gold use Parquet.

### Kafka and Redis

- Kafka topics:
  - `air-quality.raw.v1`
  - `air-quality.dead-letter.v1`
- Kafka key: sensor ID; event ID remains stable across retries and replay.
- Redis stores only recent state:
  - latest value per sensor and metric;
  - 15-minute and one-hour rolling metrics;
  - source/pipeline freshness.
- Apply a 48-hour Redis TTL. Historical data remains authoritative in MinIO.
- Persist Spark checkpoints in a Docker volume so service restarts resume from committed Kafka offsets.

### FastAPI

All application endpoints live under `/api/v1`, return UTC ISO-8601 timestamps, and use `{data, meta}` responses:

- `GET /health/live`
- `GET /health/ready`
- `GET /api/v1/sensors`
- `GET /api/v1/metrics`
- `GET /api/v1/readings/latest`
- `GET /api/v1/timeseries`
- `GET /api/v1/weather-comparison`
- `GET /api/v1/quality`
- `GET /api/v1/freshness`

Filters include sensor, metric, time range, and `hour|day` granularity where applicable. Time-series responses are ascending, default to 500 records, and cap at 5,000. OpenAPI documentation remains available through FastAPI.

## Step-by-Step Implementation

### Step 1 — Repository and test foundation

**Owners:** Botezatu Ioana; QA support: Boboc Sebastian

- Establish `src/clujair/` packages for configuration, contracts, ingestion, processing, streaming, API, and shared utilities.
- Move the current executable files out of `tests/` into `scripts/probes/`.
- Replace script-level HTTP logic with reusable Pulse.eco and Open-Meteo clients.
- Standardize on root `.env`, add `.env.example`, and validate configuration at startup.
- Add `pytest`, linting, type checking, dependency locking, and separate `unit` and `integration` markers.
- Commit small deterministic fixtures derived from cached responses; keep full data ignored.

**Functional checkpoint:** Offline tests pass, and explicit probe commands can fetch sensors, recent Pulse.eco data, and Open-Meteo data without writing into the test directory.

### Step 2 — Canonical contracts and quality inspection

**Owners:** Botezatu Ioana and Botezatu Bianca; QA: Boboc Sebastian

- Implement the canonical models and UTC normalization.
- Parse coordinates into numeric latitude/longitude.
- Add known metric-unit mappings while accepting undocumented metrics.
- Implement structural validation, duplicate reporting, numerical parsing, and quality flags.
- Turn the existing inspection and quality scripts into reusable CLI commands and automated tests.

**Functional checkpoint:** A CLI validates the cached Pulse.eco and weather fixtures and emits a deterministic JSON quality report with counts, time range, metrics, sensors, duplicates, and rejected records.

### Step 3 — Docker infrastructure foundation

**Owners:** Cernat Madalin; MinIO structure: Botezatu Bianca

- Add Dockerfiles and Compose services for Kafka in KRaft mode, MinIO, Redis, Spark master/worker, FastAPI, and Streamlit.
- Add health checks, named volumes, a shared network, and initialization jobs for the MinIO bucket and Kafka topics.
- Use Compose profiles for `infra`, `batch`, `streaming`, and `apps` so the laptop need not run every workload continuously.
- Add PowerShell bootstrap and health-check commands.

**Functional checkpoint:** One command starts infrastructure; a smoke test writes and reads an object in MinIO, produces and consumes one Kafka event, checks Redis, and submits a trivial Spark job.

### Step 4 — Historical ingestion and Bronze storage

**Owners:** Pulse.eco ingestion: Botezatu Ioana; storage: Botezatu Bianca

- Implement a 30-day backfill CLI.
- Split Pulse.eco `/dataRaw` requests into one-day chunks, safely below the documented one-week limit.
- Apply bounded retries, exponential backoff, timeouts, fair-use pacing, and clear partial-failure reporting.
- Fetch sensor metadata once per run.
- Fetch Open-Meteo hourly data for `46.7712, 23.6236`, using UTC and the selected five weather variables.
- Write immutable source responses and a run manifest to Bronze.
- Make the manifest resumable: successful chunks are skipped unless `--force` is supplied.

**Functional checkpoint:** Run a one-day backfill, inspect its Bronze objects and manifest, then rerun it and verify no duplicate objects are produced. Expand the same command to the full 30 days.

### Step 5 — Silver transformation and data quality

**Owner:** Botezatu Bianca

- Create Spark batch jobs that read Bronze and produce normalized Parquet datasets.
- Normalize fields, timestamps, coordinates, metric names, and numeric values.
- Deduplicate measurements by canonical key.
- Preserve the latest ingested copy in Silver while recording duplicate counts.
- Separate structurally invalid records into quarantine.
- Generate daily quality statistics: missing fields, invalid values, unknown metrics, duplicate counts, active sensors, coverage, and time gaps.

**Functional checkpoint:** A Spark submission produces partitioned Silver data and a quality report. Re-running the same input produces the same records and counts.

### Step 6 — Gold integration and analytics

**Owners:** Botezatu Bianca; analytical validation: Cernat Gabriel

- Aggregate sensor measurements hourly and daily.
- Produce city-level aggregates containing count, average, minimum, maximum, and sensor coverage.
- Join air-quality observations to the city-level weather record by UTC hour.
- Produce analytics-ready weather-comparison series without causal claims.
- Create freshness summaries and data-availability ranges for downstream consumers.

**Functional checkpoint:** A repeatable Spark job produces all Gold datasets, and a validation command prints sample historical trends, weather joins, quality statistics, and record counts.

### Step 7 — Historical FastAPI service

**Owner:** Boboc Sebastian

- Implement the versioned API using Gold Parquet from MinIO.
- Use filtered Parquet reads rather than loading the full 30-day dataset for every request.
- Serve the most recent Gold value as the latest-reading fallback while Redis is empty.
- Add Pydantic response models, query validation, readiness checks, structured logging, and OpenAPI examples.
- Return provenance and `as_of` metadata so consumers know whether a response came from batch storage or Redis.

**Functional checkpoint:** API contract tests pass, `/docs` is usable, and all historical endpoints return fixture-backed and MinIO-backed results.

### Step 8 — Four-view batch dashboard

**Owners:** Boboc Sebastian and Cernat Gabriel

Build Streamlit exclusively against FastAPI:

1. Overview/latest readings, clearly labeled with the batch `as_of` timestamp.
2. Historical trends by metric, sensor, and time range.
3. Weather comparison with aligned time series and descriptive scatter/correlation summaries.
4. Data quality and freshness, including gaps, duplicates, invalid records, and last update time.

**Functional checkpoint:** The complete dashboard works from the 30-day batch dataset even when Kafka, streaming jobs, and the live APIs are unavailable.

### Step 9 — Live and replay Kafka producer

**Owner:** Cernat Madalin

- Implement one producer with two modes sharing `AirQualityEventV1`.
- Live mode polls Pulse.eco every five minutes with a ten-minute overlap and a persisted watermark.
- Replay mode reads Bronze measurements in timestamp order at a configurable speed; default to `60×`.
- Use deterministic event IDs so overlap and retries do not create logically new events.
- Publish malformed-but-readable source records to the dead-letter topic with a reason.

**Functional checkpoint:** A console consumer displays valid ordered replay events. Live mode publishes newly observed measurements, and restarting either mode preserves stable IDs.

### Step 10 — Spark Structured Streaming and Redis

**Owner:** Cernat Madalin

- Consume `air-quality.raw.v1` using the canonical schema.
- Reject unsupported schema versions to the dead-letter path.
- Deduplicate by event ID with a 24-hour event-time watermark.
- Archive consumed events to Bronze/stream storage in MinIO.
- Calculate 15-minute and one-hour rolling metrics.
- Update Redis through idempotent `foreachBatch` writes.
- Track source freshness, Kafka processing time, and last successful micro-batch.
- Restore progress from Spark checkpoints after restart.

**Functional checkpoint:** Replaying a deterministic fixture populates Redis and MinIO, rolling values match expected results, and restarting the job does not double-count processed events.

### Step 11 — Real-time API and dashboard integration

**Owners:** Boboc Sebastian and Cernat Madalin

- Make latest-reading and freshness endpoints prefer Redis, with Gold fallback.
- Include `live`, `replay`, or `batch` provenance in response metadata.
- Update the dashboard overview and freshness view automatically while preserving historical views from Gold.
- Display stale-data warnings without presenting health advice.

**Functional checkpoint:** A replayed event moves through Kafka, Spark, Redis, FastAPI, and Streamlit. Stopping streaming leaves the historical dashboard operational and visibly marks recent data as stale.

### Step 12 — End-to-end QA, demo, and documentation

**Coordinator:** Cernat Gabriel; participation: entire team

- Add a one-command deterministic demo that starts required profiles, loads fixtures, runs batch processing, starts replay, and opens the application URLs.
- Test malformed events, duplicates, unknown metrics, unavailable APIs, expired credentials, MinIO/Kafka/Redis restarts, DST/timezone conversion, empty periods, and partial backfills.
- Add CI for formatting, types, unit tests, API contract tests, and fixture-based Spark transformations.
- Keep full Compose integration tests as an explicit local job because of their resource requirements.
- Document setup, architecture, schemas, API examples, operation commands, reset/recovery procedures, limitations, attribution, and AI assistance.
- Keep live API access optional for the final demo by retaining cached Bronze fixtures.

**Functional checkpoint:** A clean machine following the README can run the deterministic batch-and-replay demo without external APIs, then optionally enable live polling through credentials.

## Test and Acceptance Plan

- **Unit:** configuration, authentication, request chunking, retry logic, timestamp and coordinate parsing, event ID stability, quality flags, deduplication, and API validation.
- **Contract:** recorded Pulse.eco/Open-Meteo payloads, undocumented metrics/types, Pydantic API responses, and Kafka schema-version handling.
- **Integration:** MinIO read/write, Kafka publish/consume, Spark Bronze-to-Gold transformations, Redis writes/TTL, and FastAPI queries.
- **End-to-end batch:** 30-day backfill produces nonempty Bronze, Silver, and Gold data; reruns are idempotent.
- **End-to-end streaming:** deterministic replay updates Redis and the dashboard exactly once per logical event.
- **Resilience:** cached batch views survive external API outages; Gold fallback survives Kafka/streaming downtime; checkpoints survive streaming restarts.
- **Acceptance:** all four dashboard views work, OpenAPI documents the REST interface, freshness/provenance is visible, and one PowerShell demo command exercises the complete architecture.

## Assumptions and Defaults

- The exact Deliverable 2 technologies are mandatory; support libraries may be added without replacing a selected service.
- The named owners remain as documented, with shared responsibility for integration and review.
- This is a local, unauthenticated course/demo API—not an internet-facing production service.
- Historical scope is the latest 30 complete days requested at execution time.
- Open-Meteo is city-level model context from one central Cluj point, not sensor-level weather.
- MinIO persists until an explicit reset; Redis keeps 48 hours of recent state; Kafka uses short local-demo retention.
- The platform provides descriptive analysis only and must not present readings as official assessment or health advice.
