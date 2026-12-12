$ErrorActionPreference = "Stop"

function Invoke-Compose {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
    & docker compose @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose failed: $($Arguments -join ' ')"
    }
}

Invoke-Compose --profile infra --profile batch up -d --wait `
    minio kafka redis spark-master spark-worker
Invoke-Compose run --rm minio-init
Invoke-Compose run --rm kafka-init

Write-Host "ClujAir infrastructure is ready."
Write-Host "MinIO API:     http://localhost:9000"
Write-Host "MinIO console: http://localhost:9001"
Write-Host "Kafka:         localhost:9092"
Write-Host "Redis:         localhost:6379"
Write-Host "Spark master:  http://localhost:8080"
Write-Host "Spark worker:  http://localhost:8081"
