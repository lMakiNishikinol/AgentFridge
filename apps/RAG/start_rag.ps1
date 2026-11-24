$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $legacyData = Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'RAG/data'
    $currentData = Join-Path $PSScriptRoot 'data'
    if ((Test-Path -LiteralPath $legacyData) -and -not (Test-Path -LiteralPath $currentData)) {
        throw 'Existing RAG/data found; copy and verify it at apps/RAG/data before starting.'
    }
    python init_env.py
    if ($LASTEXITCODE -ne 0) { throw 'Environment initialization failed.' }
    uv sync --locked --python 3.12
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    docker compose up -d --wait --wait-timeout 240
    if ($LASTEXITCODE -ne 0) { throw 'Milvus containers did not become healthy.' }
    uv run --locked --env-file .env python -m recipe_rag init
    if ($LASTEXITCODE -ne 0) { throw 'Recipe collection initialization failed.' }
    uv run --locked --env-file .env python -m recipe_rag serve
    if ($LASTEXITCODE -ne 0) { throw 'Recipe retrieval API failed.' }
}
finally {
    Pop-Location
}
