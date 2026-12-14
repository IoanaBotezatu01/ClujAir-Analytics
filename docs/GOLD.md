# Gold, historical API and batch dashboard (Steps 6–8)

```text
silver/latest.json ──► Spark Gold job ──► gold/runs/<run-id>/… + gold/latest.json
                                               │
                                   FastAPI (pyarrow, filtered reads)
                                               │
                                     Streamlit (HTTP only)
```

## Step 6: Gold job

Run it after a successful Silver run:

```powershell
.\.venv\Scripts\python.exe -m clujair gold            # Spark job in Docker
.\.venv\Scripts\python.exe -m clujair validate-gold   # read Gold back and print a report
```

`gold` builds the Spark image, starts MinIO and Spark, and submits
`scripts/batch/gold.py`. The job reads the Silver run that `silver/latest.json` points
to and takes no date options: Gold covers exactly the range of that Silver run.
It never calls the upstream APIs.

`validate-gold` reads only from MinIO and needs no Spark. It prints:

- each dataset's row count, from the manifest and as read back;
- the date range each metric covers;
- the last 7 days of city-level daily pm10;
- one day of the hourly weather join;
- the daily quality table.

It exits with 1 if a count does not match, a required dataset is empty, or no hour on
the sampled day found its weather record.

### Published output

```text
gold/latest.json                                   pointer, written last
gold/runs/<run-id>/manifest.json
gold/runs/<run-id>/sensor_hourly/date=YYYY-MM-DD/*.parquet
gold/runs/<run-id>/sensor_daily/date=YYYY-MM-DD/*.parquet
gold/runs/<run-id>/city_hourly/date=YYYY-MM-DD/*.parquet
gold/runs/<run-id>/city_daily/date=YYYY-MM-DD/*.parquet
gold/runs/<run-id>/weather_comparison/date=YYYY-MM-DD/*.parquet
gold/runs/<run-id>/quality/date=YYYY-MM-DD/*.parquet
gold/runs/<run-id>/latest_readings/*.parquet
gold/runs/<run-id>/sensors/*.parquet
gold/runs/<run-id>/availability/*.parquet
```

`date` is the UTC observation date. Each partition is one sorted file, so the API can
skip whole days. Timestamps are written as UTC microsecond timestamps.

| Dataset | One row per | Contents |
|---|---|---|
| `sensor_hourly` | sensor, metric, UTC hour | `reading_count`, `flagged_count`, `avg/min/max_value` |
| `sensor_daily` | sensor, metric, UTC day | as above, plus `hours_covered` |
| `city_hourly` | metric, UTC hour | counts, `avg/min/max_value`, `sensor_count`, `sensors_known`, `sensor_coverage_pct` |
| `city_daily` | metric, UTC day | as `city_hourly`, plus `hours_covered` |
| `weather_comparison` | metric, UTC hour | city-hourly statistics with the five weather variables and `weather_available` |
| `quality` | UTC day | the Silver daily quality columns, plus `weather_hours` |
| `latest_readings` | sensor, metric | newest Silver reading, including its `quality_flags` |
| `sensors` | sensor | newest catalogue snapshot, the sensor's metrics and first and last observation |
| `availability` | metric | unit, first and last observation, readings, flagged readings, sensors, days with data |

The manifest records the Silver run used, every dataset's row count, a `freshness`
block (the date ranges for measurements, weather and each metric) and `as_of`.
`as_of` is the newest measurement in the run. The pointer is written only after every
object has been uploaded, as in Silver, so a failed run leaves the previous Gold run
in place.

### Aggregation rules

- **Out-of-range readings** are counted in `flagged_count` but left out of averages,
  minima and maxima. They remain unchanged in Silver. Unknown metrics are aggregated
  like known ones, with a null unit.
- **City average** is the mean of the per-sensor means for the hour or day. Each
  reporting sensor counts equally, so a sensor that reports often does not dominate.
  `min_value` and `max_value` are the extremes across all usable readings.
- **Sensor coverage** is `sensor_count / sensors_known`. `sensors_known` is the number
  of sensors that reported the metric anywhere in the processed range.
- **Weather join**: the weather comes from one central Cluj point (city-level model
  context, not sensor-level weather). It is matched to the air-quality data on the
  UTC hour, as a left join: an hour without weather keeps its air-quality values and
  has `weather_available = false`. The series is descriptive only. The API states
  that correlation does not imply causation.

Running the job again on the same Silver run produces the same rows and counts. Only
the run ID, the timestamps and the object paths change.

## Step 7: Historical API

```powershell
docker compose --profile apps up -d --build --wait     # http://localhost:8000/docs
# or on the host:
$env:PYTHONPATH = "src"; .\.venv\Scripts\python.exe -m uvicorn clujair.api.app:app --reload
```

The API reads `gold/latest.json` and caches it for 30 seconds, so a new Gold run
appears without a restart. Each dataset is opened as a hive-partitioned
`pyarrow.dataset`. A query pushes its `date=` partition range and its row filters
(metric, sensor, hour) down to pyarrow, so a one-week request reads only one week's
files. To serve a Gold tree from a local folder instead of MinIO, set
`CLUJAIR_GOLD_DIR` to a folder laid out like the bucket (`<dir>/gold/latest.json`).

| Endpoint | Notes |
|---|---|
| `GET /health/live` | process is up |
| `GET /health/ready` | 200 once `gold/latest.json` is readable, 503 otherwise |
| `GET /api/v1/sensors?metric=` | catalogue with metrics and observation range |
| `GET /api/v1/metrics` | units and data availability |
| `GET /api/v1/readings/latest?sensor_id=&metric=` | live store first, otherwise Gold (`source: batch`) |
| `GET /api/v1/timeseries?metric=&sensor_id=&start=&end=&granularity=hour\|day&limit=` | city-wide when `sensor_id` is omitted |
| `GET /api/v1/weather-comparison?metric=&start=&end=&limit=` | hourly series and Pearson r for each weather variable |
| `GET /api/v1/quality?start=&end=` | daily quality and totals |
| `GET /api/v1/freshness` | `as_of`, its age, run IDs, data ranges, dataset counts |

The response format:

- Every data response is `{data, meta}`. `meta.source` is `batch`, `live` or `replay`.
  `meta.as_of` is the newest observation in that source. `meta.provenance` names the
  layer, the dataset and the Gold and Silver run IDs. The rest of `meta` is the
  resolved filters, `count`, `limit` and `truncated`.
- Times are UTC ISO-8601. A query time without a time zone is read as UTC.
- Series are in ascending order. `limit` defaults to 500 and is capped at 5,000.
  Without `start`, hourly series and the weather comparison cover the last 7 days of
  data, and daily series cover the whole range.
- Status codes: 422 for an invalid query (`start` after `end`, an unknown
  granularity, a limit out of range), 404 for an unknown metric or sensor, and 503
  while Gold is unavailable.
- Pearson r is computed over the whole requested range, not only the returned page.
  It is null with fewer than 3 hour pairs or when a variable does not vary.
- Every request writes one JSON log line with its request ID, method, path, query,
  status and duration. The request ID is returned in the `x-request-id` header.

The latest-reading endpoint takes an optional live store (the `LiveReadings` protocol
in `clujair.api.app`). Step 11 plugs Redis in there. Until it does, or while it
returns nothing, the endpoint answers from Gold `latest_readings` with
`source: batch` and a note that says so.

## Step 8: Batch dashboard

```powershell
docker compose --profile apps up -d --build --wait     # http://localhost:8501
# or on the host, with the API running:
$env:PYTHONPATH = "src"; .\.venv\Scripts\python.exe -m streamlit run src/clujair/dashboard.py
```

The dashboard calls only the FastAPI service (`CLUJAIR_API_URL`, default
`http://localhost:8000`), and responses are cached for 60 seconds. Times are shown in
Europe/Bucharest. It has four tabs:

1. **Overview**: a banner with the batch `as_of` time and the Gold run ID, sensor and
   metric counts, a table and map of the latest readings, and a note about sensors
   that stopped reporting.
2. **Historical trends**: pick a metric, city-wide or one sensor, hourly or daily, and
   a date range. Shows the average line with a min–max band and a data table.
3. **Weather comparison**: the metric and a weather variable on two aligned time
   charts (no dual axis), a scatter plot, and a Pearson table for all five variables,
   with the note that this is not causal.
4. **Data quality & freshness**: the data's age, the Gold and Silver runs, totals for
   invalid records, duplicates, out-of-range readings and gaps, small multiples of
   issues per day, daily coverage, and availability per metric.

It needs only MinIO, the API and the dashboard. Kafka, Spark streaming and the upstream
APIs can all be down.

## Tests

`tests/gold_fixture.py` writes a small, deterministic Gold run with pyarrow, laid out
like the bucket. `tests/test_api.py` checks every endpoint against it: the response
format, filters, validation errors, the Gold fallback, the OpenAPI document and
`/docs`. `tests/test_dashboard.py` runs the real Streamlit script through Streamlit's
`AppTest`, against the API serving the same fixture.

`tests/test_gold_spark.py` checks the Spark aggregation rules on synthetic Silver
frames: equal sensor weighting, the out-of-range exclusion, coverage, the hourly
weather left join, snapshot selection, partitioned writes and the freshness summary.
The host has no Java, so this test skips there. Its docstring shows how to run it
inside the Spark image.
