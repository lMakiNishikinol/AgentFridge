param([ValidateSet('Install', 'Start', 'Stop', 'Status')][string]$Action = 'Status')
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath (Join-Path $PSScriptRoot '..')
try {
    & uv run --locked python -m scripts.postgres_local $Action
    if ($LASTEXITCODE -ne 0) { throw 'Workspace PostgreSQL action failed.' }
} finally { Pop-Location }
