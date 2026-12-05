# Starts forge-api (:8000) and forge-ui (:3000) in separate PowerShell windows.
$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..')

Start-Process powershell -WorkingDirectory $root -ArgumentList @(
    '-NoExit', '-Command',
    'python -m uv run uvicorn app.main:app --app-dir forge-api --reload --host 127.0.0.1 --port 8000'
)
Start-Process powershell -WorkingDirectory $root -ArgumentList @(
    '-NoExit', '-Command',
    '$env:NEXT_TELEMETRY_DISABLED=''1''; corepack pnpm@12.26.0 --filter forge-ui dev'
)
Write-Host 'API: http://127.0.0.1:8000/api/v1/health   UI: http://localhost:3000'
