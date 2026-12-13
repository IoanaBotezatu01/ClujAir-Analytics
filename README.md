# ClujAir Analytics

Course MVP for combining Pulse.eco air-quality observations with Open-Meteo weather context.
See [IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) for the complete architecture and
delivery plan.

## Local setup

The application targets Python 3.11 in containers. For local probes and tests, Python 3.11–3.14
is supported.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env  # skip this if .env already exists
```

Add the Pulse.eco username and password to the project-root `.env`. Never commit `.env`.

The package lives under `src/`. For the `python -m clujair ...` commands below, run them from the
repository root with `src` on the import path:

```powershell
$env:PYTHONPATH = "src"
```

Python on the host reaches MinIO through `MINIO_HOST_ENDPOINT` (default `http://localhost:9000`).
`MINIO_ENDPOINT` in `.env` is the Docker-internal address and is only used by containers.

## Checks

The default test suite is offline and does not call external APIs:

```powershell
python -m pytest
python -m ruff check .
python -m mypy
```

`tests/test_bronze_integration.py` talks to the local MinIO container. It skips itself when MinIO is
not running and removes the objects it creates.

## API probes

Probes are explicit network operations and save full responses under the ignored `data/` directory:

```powershell
python scripts/probes/pulse_sensors.py
python scripts/probes/pulse_recent.py
python scripts/probes/open_meteo.py --start-date 2026-11-14 --end-date 2026-11-15
python scripts/probes/pulse_dataraw.py
python scripts/probes/bronze_demo.py
```

`pulse_dataraw.py` asks `/dataRaw` for yesterday, once per metric, and saves each response to
`data/probes/`. `bronze_demo.py` stores one of those files in MinIO under `bronze/_demo/` to show the
write-once behaviour; delete that folder from the console whenever you like.

Pulse.eco probes read credentials and URLs from the root `.env`. Open-Meteo does not require
credentials.

## Data quality report

Validate the cached probe output offline and print a deterministic JSON report (counts, time
range, metrics, duplicates, rejected records). Without arguments it reads the files under `data/`:

```powershell
python -m clujair quality
python -m clujair quality --sensors tests/fixtures/pulse_sensors.json `
  --measurements tests/fixtures/pulse_measurements.json `
  --weather tests/fixtures/open_meteo.json --output report.json
```

## Docker infrastructure

Start Docker Desktop in Linux-container mode, then bootstrap MinIO, Kafka, Redis, and the Spark
standalone cluster:

```powershell
.\scripts\infra\bootstrap.ps1
.\scripts\infra\health.ps1
```

Run the complete infrastructure smoke test. It performs real MinIO, Kafka, and Redis round trips
and submits a distributed calculation to Spark:

```powershell
.\scripts\infra\smoke.ps1
```

The services and local URLs are:

- MinIO API: `http://localhost:9000`
- MinIO console: `http://localhost:9001`
- Kafka: `localhost:9092`
- Redis: `localhost:6379`
- Spark master UI: `http://localhost:8080`
- Spark worker UI: `http://localhost:8081`

FastAPI and Streamlit have health-only foundations at this stage. Start them separately with:

```powershell
docker compose --profile apps up -d --wait
```

Then use `http://localhost:8000/docs` and `http://localhost:8501`. Stop containers without
deleting persisted volumes with `docker compose --profile "*" down`.

Compose profiles:

- `infra`: MinIO, Kafka, Redis, and initialization jobs.
- `batch`: MinIO and Spark master/worker.
- `streaming`: MinIO, Kafka, Redis, and Spark.
- `apps`: MinIO, Redis, FastAPI, and Streamlit.
- `smoke`: short-lived infrastructure validation jobs.

MinIO is built locally from the pinned upstream source tag because its previously public official
container registry is no longer available. Override any image pin through `.env`; no Compose edit
is required.

## Historical backfill (Bronze layer)

The backfill copies complete UTC days of source data into MinIO, unchanged. Later steps (Spark,
the API, the dashboard) read this copy and never call the live APIs.

Start the infrastructure first (`.\scripts\infra\bootstrap.ps1`), then run:

```powershell
python -m clujair backfill --days 1    # quick check
python -m clujair backfill --days 30   # the full history
```

Options:

- `--days N`: how many complete UTC days before today to fetch (default 30). Today is never
  fetched because it is incomplete.
- `--pace SECONDS`: minimum gap between API requests (default 1.0).
- `--force`: refetch finished chunks and overwrite their Bronze objects.

A full 30-day run makes about 220 requests and takes several minutes.

### What is fetched

One *chunk* is one UTC day of one source:

| Chunk | Source | Bronze key |
|---|---|---|
| Sensor catalogue (one per run day) | Pulse.eco `/sensor` | `bronze/pulse/sensors/ingestion_date=YYYY-MM-DD/sensors.json` |
| Weather, 24 hourly rows | Open-Meteo archive, UTC, one fixed Cluj point | `bronze/open_meteo/observed_date=YYYY-MM-DD/weather.json` |
| One metric | Pulse.eco `/dataRaw`, one day, all sensors | `bronze/pulse/measurements/observed_date=YYYY-MM-DD/metric=<metric>.json` |

The metrics are `pm10`, `pm25`, `temperature`, `humidity`, `noise`, `pressure` and `noise_dba`.
`/dataRaw` accepts undocumented names such as `pressure` and answers an unknown name with an empty
list, so the list is fixed in `src/clujair/ingestion/sources.py`.

### Guarantees

- **Raw and write-once.** Objects hold the API response as received. An existing object is never
  replaced unless `--force` is given, and the bucket has no versioning, so a forced overwrite
  cannot be undone.
- **Resumable.** `bronze/_manifests/backfill.json` records every chunk (status, row count, attempts,
  time) and is saved after each one. A rerun skips finished chunks without calling the API, and a
  chunk only counts as finished if its object still exists.
- **Resilient.** Temporary failures (connection errors, timeouts, HTTP 429/5xx) are retried with
  exponential backoff; other errors fail the chunk immediately.
- **Failures are reported, not fatal.** The run continues, prints each failed chunk with its reason
  and exits with code 1. Rerun the same command to retry only the failed chunks.
- **No half-empty weather.** A weather day without exactly 24 hours of complete values is rejected
  instead of being locked in.

Inspect the result in the MinIO console (`http://localhost:9001`, bucket `clujair-data`, folder
`bronze`). Reset by deleting the objects or running `docker compose down -v`, which also removes
the persisted volumes.

## Silver transformation

After the Bronze backfill, run the Spark transformation to publish normalized Parquet,
quarantine records, and daily quality reports to MinIO:

```powershell
.\.venv\Scripts\python.exe -m clujair silver --days 30
```

This processes the last 30 complete UTC days from existing Bronze objects using Docker Spark.
For a fixed range, replace `--days 30` with `--start-date YYYY-MM-DD --end-date YYYY-MM-DD`.
Both dates are inclusive UTC dates and must refer to the desired Bronze data range.
See [SILVER.md](docs/SILVER.md) for processing details, output structure, and publication behavior.
