$ErrorActionPreference = "Stop"

& "$PSScriptRoot\bootstrap.ps1"
if ($LASTEXITCODE -ne 0) {
    throw "Infrastructure bootstrap failed."
}

& docker compose --profile smoke --profile infra --profile batch run --rm infra-smoke
if ($LASTEXITCODE -ne 0) {
    throw "MinIO/Kafka/Redis smoke checks failed."
}

& docker compose --profile smoke --profile infra --profile batch run --rm spark-smoke
if ($LASTEXITCODE -ne 0) {
    throw "Spark smoke check failed."
}

Write-Host "All ClujAir infrastructure smoke checks passed."
