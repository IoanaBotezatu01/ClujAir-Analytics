# Silver processing (Step 5)

Run from the project root after a successful Bronze backfill:

```powershell
.\.venv\Scripts\python.exe -m clujair silver --days 30
```

Like `backfill --days 30`, this selects the last 30 complete UTC days. To reproduce
a fixed range, use `--start-date 2026-11-13 --end-date 2026-12-12` instead of `--days`.
Both dates are inclusive UTC observation dates. Use dates that actually exist in
your Bronze manifest. The CLI builds the Spark image, starts MinIO and Spark,
waits for health checks, and submits the job. A nonzero exit means publication failed.
It does not call either upstream API. Optional `--gap-minutes 60` controls gap reporting.

## Input and execution

The driver reads `bronze/_manifests/backfill.json` and selects successful measurement
and weather chunks in the date range. It includes available sensor snapshots
independently of that range, retaining each snapshot date. Missing referenced
objects fail the job. Failed Bronze chunks are excluded; their absence should be
resolved with backfill before claiming a complete historical dataset.

Object metadata supplies acquisition time, falling back to manifest `fetched_at`.
The driver stages JSON on a shared Docker volume. Executors read file partitions directly and
uses the existing canonical parsers for normalization. Explicit Spark schemas avoid
inference differences between empty, null, and numeric inputs. Spark runs in UTC.

The Spark image contains the project and pinned parser dependencies on both driver
and workers. The shared `silver-staging` volume lets workers write the same Parquet
paths the driver uploads. No S3A JARs are required: boto3 handles MinIO transfers.

## Published output

```text
silver/latest.json
silver/runs/<run-id>/manifest.json
silver/runs/<run-id>/measurements/observed_date=YYYY-MM-DD/*.parquet
silver/runs/<run-id>/sensors/observed_date=YYYY-MM-DD/*.parquet
silver/runs/<run-id>/weather/observed_date=YYYY-MM-DD/*.parquet
silver/runs/<run-id>/quarantine/<dataset>/observed_date=YYYY-MM-DD/*.parquet
silver/runs/<run-id>/quality/observed_date=YYYY-MM-DD/*.parquet
```

For sensors, `observed_date` means catalogue snapshot date. Weather columns use
canonical names: `temperature_c`, `relative_humidity_pct`, `precipitation_mm`,
`wind_speed_kmh`, and `wind_direction_deg`.

Accepted rows retain `source_key`, `source_position`, `ingested_at_utc`, and a stable
business-payload hash. Observation and ingestion timestamps are Parquet timestamps.
Unknown metrics and implausible numeric values stay accepted with quality flags,
following Step 2 rules. Structurally invalid records go to quarantine with raw JSON,
source provenance, error code, and error detail. Malformed whole JSON objects fail
input staging; malformed individual records are quarantined.

Measurements deduplicate on sensor, UTC timestamp, and metric. Weather deduplicates
on coordinates and timestamp. Sensors deduplicate within each dated snapshot.
The newest ingestion wins, then source key, source position, and payload hash break
ties deterministically. Higher source positions win within the same source file.

## Daily quality

Measurement quality is grouped by UTC date across metrics. It includes input counts,
accepted rows before deduplication, final Silver rows, quarantine counts, first
structural error counts, unknown-metric and out-of-range counts, exact and conflicting
duplicates removed, active sensors, covered hours, first/last observation, maximum
gap, and gaps above the configured threshold. Coverage is distinct hours containing
valid measurements divided by 24. Gaps are measured within each sensor/metric/day;
they do not include day-boundary gaps or infer an expected sampling cadence.

An exact duplicate repeats a business payload for the same key; additional distinct
payloads for the key count as conflicting duplicates. A row is quarantined for its
first structural error, so error counts are not an exhaustive field-by-field audit.

## Publication and reruns

Every invocation writes an isolated run prefix. After all Parquet objects upload,
the job writes its manifest, then updates `silver/latest.json` in one object write.
Consumers must resolve this pointer and read that run's datasets. A failed run leaves
the previous pointer intact; partially uploaded run objects can remain for diagnosis.

The pointer describes only the explicitly requested range. A one-day run replaces
the pointer to a previous 30-day run; it does not merge their ranges. Submit the full
desired range when publishing the dataset for downstream consumers. Previous runs
are retained. Repeated inputs yield the same business rows and counts, although
run IDs, completion time, physical Parquet files, and object paths differ.

## Scope and limits

The driver decodes one Bronze object at a time and stages the selected input in local
Docker storage. Spark reads that staging file in partitions without collecting the
whole input into driver memory or embedding it in task messages.
Larger backfills should use distributed S3A
reads and writes. Concurrent publishers use last-writer-wins pointer publication;
run one Silver job at a time. Bronze is read only and remains unchanged.

Inspect `silver/latest.json`, then its run prefix in the MinIO console. Its counts
show dataset and quarantine totals, and its inputs list records exact source keys.
The implementation has not yet been executed against Docker or verified with tests.
