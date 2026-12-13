param(
    [Parameter(Mandatory = $true)][string]$StartDate,
    [Parameter(Mandatory = $true)][string]$EndDate,
    [int]$GapMinutes = 60
)
$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$projectPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
& $projectPython -m clujair silver --start-date $StartDate --end-date $EndDate --gap-minutes $GapMinutes
if ($LASTEXITCODE -ne 0) { throw "Silver transformation failed." }
