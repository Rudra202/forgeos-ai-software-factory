# Installs ForgeOS dependencies into the project only (.venv and node_modules).
# Does not change global npm, git or Python configuration.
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
    Write-Host 'NOTE: no .env found. Copy .env.example to .env and fill it in locally.'
}
Write-Host 'Setup complete.'
