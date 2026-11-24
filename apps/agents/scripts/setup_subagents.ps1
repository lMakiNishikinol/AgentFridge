param([string]$Python = "")
$ErrorActionPreference = 'Stop'

# 本脚本位于 <仓库>/apps/agents/scripts。
$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path

# 默认使用本仓库自带的 venv；不要在这里写死某个人的环境路径。
if (-not $Python) {
    $Python = Join-Path $Repo 'apps\agents\.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Python not found: $Python. Create it first (uv venv --python 3.12 apps/agents/.venv) or pass -Python <path>."
}
$ResolvedPython = (Resolve-Path -LiteralPath $Python).Path

# 临时目录、pip 缓存和字节码都落在仓库内，避免写系统盘。
$Agents = Join-Path $Repo 'apps\agents'
$Local = Join-Path $Agents '.local\subagents'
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

& $ResolvedPython -B -m pip install --disable-pip-version-check -r (Join-Path $Agents 'requirements.lock.txt')
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
& $ResolvedPython -B -m pip install --no-build-isolation --no-deps --disable-pip-version-check -e (Join-Path $Repo 'packages\bridge-contracts') -e $Agents
if ($LASTEXITCODE -ne 0) { throw 'Project installation failed.' }
Write-Output 'Subagents installed. Run: python -B -m fridge_agents.cli --help'
