# Full local validation: boundaries, migrations drift check, Python tests (uses forgeos_test),
# UI unit tests, typecheck and production build. Stops on the first failure.
#   ./scripts/test.ps1
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
$env:UV_PYTHON_DOWNLOADS = 'never'
$env:COREPACK_ENABLE_DOWNLOAD_PROMPT = '0'
$env:NEXT_TELEMETRY_DISABLED = '1'

function Invoke-Step($name, [scriptblock]$block) {
    Write-Host "==> $name" -ForegroundColor Cyan
    # Native tools write progress to stderr; judge success by exit code only (Windows PowerShell 5.1).
    $ErrorActionPreference = 'Continue'
    & $block
    if ($LASTEXITCODE -ne 0) { throw "$name failed" }
}

Invoke-Step 'Module boundaries' { python -m uv run python scripts/check_boundaries.py }
Invoke-Step 'Python tests' { python -m uv run pytest -q }
Invoke-Step 'Migration drift (models vs migrations)' { python -m uv run alembic -c forge-api/alembic.ini check }
Invoke-Step 'UI unit tests' { corepack pnpm@12.26.0 --filter forge-ui test }
Invoke-Step 'UI typecheck' { corepack pnpm@12.26.0 --filter forge-ui typecheck }
Invoke-Step 'UI production build' { corepack pnpm@12.26.0 --filter forge-ui build }
Write-Host 'All checks passed.' -ForegroundColor Green
