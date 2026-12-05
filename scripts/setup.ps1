# Installs ForgeOS dependencies into the project only (.venv and node_modules), then (if needed)
# runs the interactive database setup. Does not change global npm, git or Python configuration.
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

$env:UV_PYTHON_DOWNLOADS = 'never'
$env:COREPACK_ENABLE_DOWNLOAD_PROMPT = '0'

Write-Host '==> Python dependencies (uv)'
python -m uv sync
if ($LASTEXITCODE -ne 0) { throw 'uv sync failed' }

Write-Host '==> UI dependencies (pnpm)'
corepack pnpm@12.26.0 install
if ($LASTEXITCODE -ne 0) { throw 'pnpm install failed' }

if (-not (Test-Path '.env')) {
    Write-Host '==> Database setup (prompts for a PostgreSQL admin login; nothing is stored except the app role)'
    .venv\Scripts\python.exe scripts\db_setup.py
    if ($LASTEXITCODE -ne 0) { throw 'database setup failed' }
}

& (Join-Path $PSScriptRoot 'migrate.ps1')
Write-Host 'Setup complete. Start with ./scripts/dev.ps1'
