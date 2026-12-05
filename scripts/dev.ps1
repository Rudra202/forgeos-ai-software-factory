# Start ForgeOS locally: applies migrations, then opens forge-api (:8000) and forge-ui (:3000) windows.
#   ./scripts/dev.ps1
$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..')
Set-Location $root
$env:UV_PYTHON_DOWNLOADS = 'never'
$env:COREPACK_ENABLE_DOWNLOAD_PROMPT = '0'

if (-not (Test-Path '.env')) { throw 'No .env found. Run: .venv\Scripts\python.exe scripts\db_setup.py' }

& (Join-Path $PSScriptRoot 'migrate.ps1')

# --loop: psycopg async needs a selector event loop on Windows (see app/core/loop.py).
$api = 'python -m uv run uvicorn app.main:app --app-dir forge-api --reload --host 127.0.0.1 --port 8000 --loop app.core.loop:selector_loop_factory'
$ui = '$env:NEXT_TELEMETRY_DISABLED=''1''; corepack pnpm@12.26.0 --filter forge-ui dev'

Start-Process powershell -WorkingDirectory $root -ArgumentList @('-NoExit', '-Command', $api)
Start-Process powershell -WorkingDirectory $root -ArgumentList @('-NoExit', '-Command', $ui)
Write-Host 'API: http://127.0.0.1:8000/api/v1/health   UI: http://localhost:3000'
