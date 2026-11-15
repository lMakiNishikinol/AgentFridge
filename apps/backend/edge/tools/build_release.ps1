# Build a Termux/Linux installable archive for fridge-edge (tar.gz + sha256sum file).
# ASCII-only on purpose: Windows PowerShell 5.1 reads BOM-less .ps1 as ANSI.
# Usage: powershell -File tools/build_release.ps1 -Version 0.1.0 -OutDir <dir>
param(
    [ValidatePattern('^[0-9][A-Za-z0-9._+-]*$')]
    [string]$Version = "0.1.0",
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
if ([string]::IsNullOrWhiteSpace($OutDir)) { $OutDir = Join-Path $root "dist" }
$OutDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutDir)

$name = "fridge-edge-$Version"
$stageRoot = Join-Path $root ".build"
$stage = Join-Path $stageRoot $name
$archive = Join-Path $OutDir "$name.tar.gz"
$checksum = "$archive.sha256"
$items = @("install.sh", "README.md", "pyproject.toml", "config.example.toml", "edge", "tests", "docs")

if (-not (Get-Command tar -ErrorAction SilentlyContinue)) { throw "tar is required (bsdtar ships with Windows 10+)" }

if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
New-Item -ItemType Directory -Path $stage -Force | Out-Null
New-Item -ItemType Directory -Path $OutDir -Force | Out-Null

foreach ($item in $items) {
    $source = Join-Path $root $item
    if (-not (Test-Path $source)) { throw "missing build input: $item" }
    Copy-Item -Recurse -Force $source (Join-Path $stage $item)
}

Get-ChildItem -Path $stage -Recurse -Directory -Filter "__pycache__" |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force }
Get-ChildItem -Path $stage -Recurse -Include "*.pyc", "*.pyo" -File |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }

if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive -Force }
tar -czf $archive -C $stageRoot $name
if ($LASTEXITCODE -ne 0) { throw "tar failed with exit code $LASTEXITCODE" }

$hash = (Get-FileHash -Algorithm SHA256 $archive).Hash.ToLowerInvariant()
$line = "$hash  $name.tar.gz"
[System.IO.File]::WriteAllText($checksum, $line + "`n", (New-Object System.Text.UTF8Encoding($false)))

$sizeKb = [math]::Round((Get-Item $archive).Length / 1KB, 1)
Write-Host ("archive : {0} ({1} KiB)" -f $archive, $sizeKb)
Write-Host ("sha256  : {0}" -f $hash)
Write-Host ("verify  : sha256sum -c {0}.tar.gz.sha256" -f $name)
Write-Host "next    : upload the .tar.gz + .sha256, then on the phone:"
Write-Host "          curl -fLO <url> && sha256sum -c <file>.sha256 && tar -xzf <file> && sh $name/install.sh"
