$ErrorActionPreference = "Stop"

& docker compose ps
if ($LASTEXITCODE -ne 0) {
    throw "Unable to read Compose service state."
}

& docker compose exec -T redis redis-cli ping
if ($LASTEXITCODE -ne 0) {
    throw "Redis health check failed."
}

& docker compose exec -T kafka `
    /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:29092 --list
if ($LASTEXITCODE -ne 0) {
    throw "Kafka health check failed."
}

$null = Invoke-WebRequest -UseBasicParsing http://localhost:9000/minio/health/live
$null = Invoke-WebRequest -UseBasicParsing http://localhost:8080

Write-Host "Infrastructure health checks passed."
