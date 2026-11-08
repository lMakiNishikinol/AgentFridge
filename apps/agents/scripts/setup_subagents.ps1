param([string]$Python = "")
$ErrorActionPreference = 'Stop'

# 本脚本位于 smart_yolo/AgentFridge/apps/agents/scripts。
$Workspace = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..\..')).Path
if ([IO.Path]::GetPathRoot($Workspace) -eq 'C:\') {
    throw 'Workspace must not be on C drive.'
}
if (-not $Python) {
    $Python = Join-Path $Workspace '.local\conda-envs\b-agents\python.exe'
}
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw 'Python not found. Pass -Python with the existing F-drive environment.'
}
$ResolvedPython = (Resolve-Path -LiteralPath $Python).Path
if (-not $ResolvedPython.StartsWith($Workspace + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Python must be inside the workspace.'
}
$Local = Join-Path $Workspace '.local\subagents'
foreach ($Name in @('tmp', 'cache\pip', 'pycache')) {
    New-Item -ItemType Directory -Force (Join-Path $Local $Name) | Out-Null
}
$env:TEMP = Join-Path $Local 'tmp'
$env:TMP = $env:TEMP
$env:TMPDIR = $env:TEMP
$env:PIP_CACHE_DIR = Join-Path $Local 'cache\pip'
$env:PYTHONPYCACHEPREFIX = Join-Path $Local 'pycache'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
$Repo = Join-Path $Workspace 'AgentFridge'
& $ResolvedPython -B -m pip install --disable-pip-version-check -r (Join-Path $Repo 'apps\agents\requirements.lock.txt')
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
& $ResolvedPython -B -m pip install --no-build-isolation --no-deps --disable-pip-version-check -e (Join-Path $Repo 'packages\bridge-contracts') -e (Join-Path $Repo 'apps\agents')
if ($LASTEXITCODE -ne 0) { throw 'Project installation failed.' }
Write-Output 'Subagents installed. Run: python -B -m fridge_agents.cli --help'
