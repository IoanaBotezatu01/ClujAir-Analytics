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

## Checks

The default test suite is offline and does not call external APIs:

```powershell
python -m pytest
python -m ruff check .
python -m mypy
```

## API probes

Probes are explicit network operations and save full responses under the ignored `data/` directory:

```powershell
python scripts/probes/pulse_sensors.py
python scripts/probes/pulse_recent.py
python scripts/probes/open_meteo.py --start-date 2026-11-14 --end-date 2026-11-15
```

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
