$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

$PgCtlScript = Join-Path $PSScriptRoot "postgres_ctl.ps1"
& $PgCtlScript status *> $null
if ($LASTEXITCODE -ne 0) {
    & $PgCtlScript start
}

python -m src.divar_auto_data.main --once
$PipelineExit = $LASTEXITCODE

python scripts/monitor_pipeline.py
$MonitorExit = $LASTEXITCODE

if ($PipelineExit -ne 0) {
    exit $PipelineExit
}
exit $MonitorExit
