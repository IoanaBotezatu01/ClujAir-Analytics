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
python -m pip install -r requirements.txt
python -m pip install mypy==1.19.1 pytest==9.0.2 ruff==0.14.10 httpx==0.28.1
Copy-Item .env.example .env  # skip this if .env already exists
```

Install the two groups separately. `requirements.txt` pins hashes, which switches pip into
hash-checking mode. In that mode `pip install -r requirements-dev.txt` rejects the
unhashed development tools it lists.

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

FastAPI and Streamlit serve the Gold batch data (see below). Start them separately with:

```powershell
docker compose --profile apps up -d --build --wait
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

## Gold analytics, API and dashboard (Steps 6–8)

The Gold job turns the published Silver run into analytics-ready Parquet in MinIO. The
FastAPI service reads that Parquet, and the Streamlit dashboard reads only from the API:

```text
silver/latest.json ─► Spark Gold job ─► gold/runs/<run-id>/ + gold/latest.json
                                              │
                                   FastAPI (port 8000) ─► Streamlit (port 8501)
```

[GOLD.md](docs/GOLD.md) documents the datasets, the aggregation rules and every endpoint.
This section explains how to test the steps and how to present them.

All commands run from the repository root in PowerShell, with the virtual environment
active and `$env:PYTHONPATH = "src"` set (see [Local setup](#local-setup)).

### 1. Automated tests

```powershell
python -m pytest tests/test_api.py tests/test_dashboard.py -v
```

The tests use `tests/gold_fixture.py`, which writes a small, deterministic Gold run (two
days, two sensors, `pm10` and `temperature`) into a temporary folder. It has the same
layout as the bucket.

- **`test_api.py`** (25 tests) calls every endpoint and checks:
  - the `{data, meta}` envelope, including `source`, `as_of` and `provenance`;
  - filters, ascending order, `limit` and `truncated`;
  - that naive query times are read as UTC;
  - 422 for invalid queries, 404 for an unknown metric or sensor, and 503 when no Gold
    run exists;
  - the fallback from Redis to Gold for latest readings;
  - correlations with the weather;
  - the quality totals and the freshness summary;
  - that `/openapi.json` and `/docs` are served.
- **`test_dashboard.py`** runs the real Streamlit script through Streamlit's `AppTest`,
  with the dashboard calling the API that serves the fixture. It checks that all four tabs
  render without errors (five charts and the sensor map), that changing the controls
  re-queries the API, that a missing Gold run is shown as an error message, and that times
  are displayed in Europe/Bucharest.

The Spark aggregation rules are tested in `tests/test_gold_spark.py`. That test skips on
the host because Spark needs Java, so run it inside the project's Spark image. This needs
Docker but not MinIO. Build the image once:

```powershell
docker compose --profile batch build spark-master
```

Then run the test:

```powershell
docker run --rm -u root -v "${PWD}/src:/opt/clujair/src:ro" `
  -v "${PWD}/tests:/opt/clujair/tests:ro" -w /tmp --entrypoint sh clujair-spark:3.5.10 -c `
  'export PYTHONPATH=/opt/clujair/src:/opt/spark/python:$(ls /opt/spark/python/lib/py4j-*.zip);
   uv pip install -q --python /opt/clujair/venv/bin/python pytest==9.0.2 &&
   python -m pytest -q -p no:cacheprovider /opt/clujair/tests/test_gold_spark.py'
```

Expected: `6 passed`. The six tests cover:

- out-of-range readings counted but excluded from averages;
- city averages that weight every sensor equally (`(15 + 40) / 2`, not `(10 + 20 + 40) / 3`);
- sensor coverage;
- the weather join by UTC hour, which keeps hours that have no weather;
- the newest sensor snapshot winning;
- writing one file per `date=` partition, and the freshness summary.

Run the whole offline suite and the static checks with `python -m pytest`,
`python -m ruff check .` and `python -m mypy`.

### 2. Full pipeline with real data (functional checkpoint)

This needs Docker Desktop and Pulse.eco credentials in `.env`. Run the steps in order;
each one reads what the previous one published.

```powershell
.\scripts\infra\bootstrap.ps1                 # MinIO, Kafka, Redis, Spark
python -m clujair backfill --days 30          # Bronze (several minutes)
python -m clujair silver --days 30            # Silver (Spark)
python -m clujair gold                        # Gold (Spark)
python -m clujair validate-gold               # read Gold back and check it
```

`gold` prints the new manifest as JSON. Check that:

- `status` is `ok`;
- `silver.run_id` matches `silver/latest.json`;
- every dataset under `datasets` has a nonzero `rows` value;
- `as_of` is the newest observation.

`validate-gold` reads Gold back from MinIO, the same way the API does. It prints five
blocks and ends with `Gold validation passed.` (exit code 0):

1. **Record counts:** each dataset's row count from the manifest next to the count read
   back. Every line should say `ok`.
2. **Availability per metric:** first and last observation, number of readings, sensors,
   days with data, and flagged readings.
3. **Sample historical trend:** city-level daily `pm10` for the last 7 days, with average,
   min, max, sensor count and coverage.
4. **Sample weather join:** the first hours of the last day, with `pm10` next to
   temperature, humidity, precipitation and wind, plus how many hours found weather.
5. **Quality statistics:** one row per day with input and Silver rows, quarantined
   records, duplicates, out-of-range readings, coverage, the largest gap and weather hours.

If a count does not match, a required dataset is empty, or no hour found its weather, it
prints `PROBLEMS:` and exits with 1.

To show that the job is repeatable, run `python -m clujair gold` a second time and then
`validate-gold`. The run ID changes, but the row counts stay the same.

In the MinIO console (`http://localhost:9001`, bucket `clujair-data`), open
`gold/latest.json` and the `gold/runs/<run-id>/` folder. Each dataset has one Parquet file
per `date=YYYY-MM-DD` folder.

### 3. Start the API and dashboard

```powershell
docker compose --profile apps up -d --build --wait
docker compose --profile apps ps                  # minio, redis, api, dashboard: healthy
```

- API documentation: `http://localhost:8000/docs`
- Dashboard: `http://localhost:8501`
- API logs, one JSON line per request: `docker compose logs -f api`

To run them on the host instead, for example while developing, use two terminals.
MinIO must be running.

```powershell
# terminal 1
python -m uvicorn clujair.api.app:app --reload --port 8000
# terminal 2
python -m streamlit run src/clujair/dashboard.py
```

### 4. Offline demo without Docker (fixture data)

If MinIO or real data is not available, the API can serve a Gold run from a local folder.
Write the test fixture there:

```powershell
$env:PYTHONPATH = "src;tests"
python -c "from pathlib import Path; from gold_fixture import write_gold_fixture; write_gold_fixture(Path('data/demo-gold'))"
```

Then start the API on that folder, and the dashboard in a second terminal:

```powershell
# terminal 1
$env:PYTHONPATH = "src"; $env:CLUJAIR_GOLD_DIR = "data/demo-gold"
python -m uvicorn clujair.api.app:app --port 8000
# terminal 2
$env:PYTHONPATH = "src"
python -m streamlit run src/clujair/dashboard.py
```

The fixture covers only 1–2 December 2026, with two sensors. It is enough to show every
endpoint and every tab, but not real trends. `data/` is git-ignored. Remove
`CLUJAIR_GOLD_DIR` (`Remove-Item Env:CLUJAIR_GOLD_DIR`) to go back to MinIO.

### 5. Presenting the API (Step 7)

Open `http://localhost:8000/docs`. The endpoints are grouped as **health**, **catalogue**,
**readings**, **history** and **quality**. Every query parameter is documented, and the
response schemas include examples. **Try it out** runs a request from the browser.

A suggested sequence in PowerShell:

```powershell
# 1. Readiness: which Gold run is published and how current it is
Invoke-RestMethod http://localhost:8000/health/ready

# 2. Which metrics exist, and the time range of each
(Invoke-RestMethod http://localhost:8000/api/v1/metrics).data | Format-Table

# 3. A city-wide hourly series. meta shows where the data came from.
$r = Invoke-RestMethod "http://localhost:8000/api/v1/timeseries?metric=pm10&limit=5"
$r.data | Format-Table timestamp, avg_value, min_value, max_value, sensor_count, sensor_coverage_pct
$r.meta | ConvertTo-Json -Depth 4

# 4. One sensor, daily values, for an explicit UTC range
$sensor = (Invoke-RestMethod "http://localhost:8000/api/v1/sensors?metric=pm10").data[0].sensor_id
Invoke-RestMethod "http://localhost:8000/api/v1/timeseries?metric=pm10&sensor_id=$sensor&granularity=day"

# 5. Latest readings come from Gold while Redis is not connected (meta.source = batch)
(Invoke-RestMethod "http://localhost:8000/api/v1/readings/latest?metric=pm10").meta

# 6. Weather comparison: Pearson r for each weather variable, plus a note that it is not causal
(Invoke-RestMethod "http://localhost:8000/api/v1/weather-comparison?metric=pm10").data.correlations

# 7. Quality totals and freshness
(Invoke-RestMethod http://localhost:8000/api/v1/quality).data.totals
(Invoke-RestMethod http://localhost:8000/api/v1/freshness).data
```

What to point out:

- **Provenance:** every response has `meta.source` (`batch`), `meta.as_of` (the newest
  observation in the Gold run) and `meta.provenance` (the Gold dataset and the Gold and
  Silver run IDs). A client can always tell whether data came from batch storage or, after
  Step 11, from Redis.
- **Filtered reads:** a request for one week reads only that week's `date=` folders from
  MinIO, not all 30 days.
- **Paging:** series are in ascending order, `limit` defaults to 500 and is capped at
  5,000, and `meta.truncated` reports when more rows matched.
- **Validation:** `curl.exe` prints the status code of each request. Invalid queries
  are rejected with a clear message instead of returning empty data. The second command
  is rejected because `start` is after `end`.

  ```powershell
  curl.exe -s -o NUL -w "%{http_code}`n" "http://localhost:8000/api/v1/timeseries?metric=pm10&granularity=week"  # 422
  curl.exe -s -o NUL -w "%{http_code}`n" "http://localhost:8000/api/v1/timeseries?metric=pm10&start=2026-12-02T00:00:00Z&end=2026-12-01T00:00:00Z"  # 422
  curl.exe -s -o NUL -w "%{http_code}`n" "http://localhost:8000/api/v1/timeseries?metric=pm10&limit=6000"  # 422
  curl.exe -s -o NUL -w "%{http_code}`n" "http://localhost:8000/api/v1/timeseries?metric=ozone"  # 404
  ```

- **Structured logging:** `docker compose logs api` shows one JSON line per request, with
  `request_id`, `path`, `query`, `status` and `duration_ms`. The same request ID is
  returned in the `x-request-id` response header.

### 6. Presenting the dashboard (Step 8)

Open `http://localhost:8501`. The blue banner at the top shows the batch **as of** time
in Europe/Bucharest (with UTC in brackets), the Gold run ID and the covered date range.
Every value on the page comes from the API.

1. **Overview**
   - Sensor, metric, latest-reading and days-with-data counts.
   - The source of the latest readings (`batch`).
   - Choose a metric to see its latest reading per sensor, as a table (with quality flags)
     and on a map.
   - A note lists sensors that stopped reporting well before the newest reading.
2. **Historical trends**
   - Choose a metric, *City-wide* or a single sensor, hourly or daily values, and a date
     range.
   - The line is the average and the shaded band runs from minimum to maximum. Hover for
     exact values, number of readings and city sensor coverage.
   - Daily values over the full 30 days show the longer trend; hourly values over a few
     days show the daily cycle. The **Data table** expander shows the numbers behind the
     chart.
3. **Weather comparison**
   - Two charts with the same time axis, one above the other: the air-quality metric (blue)
     and the chosen weather variable (orange).
   - Below them, a scatter plot of the metric against the weather variable, and a table of
     Pearson r for all five weather variables.
   - Point out the note under the charts: the weather comes from one city-level point, and
     the correlations describe the data without implying cause.
4. **Data quality & freshness**
   - The age of the newest reading, when the Gold run finished, how far the weather data
     goes, and the Gold and Silver run IDs.
   - Totals for input records, invalid (quarantined) records, duplicates removed,
     out-of-range flags and gaps over the threshold.
   - Small charts of each issue per day, daily coverage, and a table of available data per
     metric.

**Refresh data** in the sidebar clears the dashboard's 60-second cache after a new Gold
run is published.

### 7. Showing that the batch views do not depend on streaming

The checkpoint says the dashboard must keep working when Kafka, the streaming jobs and
the external APIs are down. To show it:

1. Start only the apps profile: `docker compose --profile "*" down`, then
   `docker compose --profile apps up -d --wait`. `docker compose ps` lists only MinIO,
   Redis, the API and the dashboard, with no Kafka or Spark. Disconnect from the internet
   as well if you want to rule out the external APIs.
2. Every tab still works, because everything comes from Gold in MinIO.
3. Stop the data store with `docker compose stop minio`.
   - `/health/ready` returns 503 with the reason.
   - Within about 30 seconds, while the API's cached manifest expires, data endpoints
     also return 503. After a refresh, the dashboard shows "The batch data is not
     available".
   - Restart it with `docker compose start minio` and the dashboard recovers.

### Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `/health/ready` returns 503 with `Cannot read gold/latest.json` | No Gold run is published yet. Run `python -m clujair gold` after Silver. |
| `python -m clujair gold` fails reading `silver/latest.json` | Run Silver first, or check that MinIO is up (`.\scripts\infra\health.ps1`). |
| The dashboard says "Cannot reach the API" | Start the API, or set `$env:CLUJAIR_API_URL` when the API is not on `http://localhost:8000`. |
| A new Gold run does not appear | The API re-reads `gold/latest.json` every 30 seconds and the dashboard caches responses for 60 seconds. Click **Refresh data**. |
| `ModuleNotFoundError: clujair` | Set `$env:PYTHONPATH = "src"` in the current terminal. |
| `test_gold_spark.py` is skipped | This is expected on the host. Run it in the Spark image as shown in step 1. |
