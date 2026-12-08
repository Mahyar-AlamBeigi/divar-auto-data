param(
    [ValidateSet("start", "stop", "status")]
    [string]$Action = "status"
)

$PgRoot = Join-Path $env:USERPROFILE "postgresql\pgsql"
$PgBin = Join-Path $PgRoot "bin"
$PgData = Join-Path $env:USERPROFILE "postgresql\data"
$PgLog = Join-Path $env:USERPROFILE "postgresql\postgres.log"
$PgCtl = Join-Path $PgBin "pg_ctl.exe"

if (-not (Test-Path $PgCtl)) {
    Write-Error "pg_ctl.exe not found at $PgCtl"
    exit 1
}

switch ($Action) {
    "start" {
        & $PgCtl -D $PgData -l $PgLog start
    }
    "stop" {
        & $PgCtl -D $PgData stop
    }
    "status" {
        & $PgCtl -D $PgData status
    }
}
