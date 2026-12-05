# Apply Alembic migrations to the development database (FORGE_DATABASE_URL in .env).
#   ./scripts/migrate.ps1            -> upgrade head
#   ./scripts/migrate.ps1 current    -> any other alembic subcommand
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
$env:UV_PYTHON_DOWNLOADS = 'never'
# Alembic logs to stderr; judge success by exit code only (Windows PowerShell 5.1).
$ErrorActionPreference = 'Continue'
$cmd = @(if ($args.Count -gt 0) { $args } else { 'upgrade', 'head' })
python -m uv run alembic -c forge-api/alembic.ini @cmd
if ($LASTEXITCODE -ne 0) { throw "alembic $cmd failed" }
