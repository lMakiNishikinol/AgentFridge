param(
    [ValidateSet('Install', 'Start', 'Stop', 'Status')]
    [string]$Action = 'Status',
    [ValidateRange(1024, 65535)]
    [int]$Port = 3307
)
$ErrorActionPreference = 'Stop'
$taskBackendRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$taskStateRoot = Join-Path $taskBackendRoot '.local'
$taskArchive = Join-Path $taskStateRoot 'mysql-8.4.13-winx64.zip'
$taskMysqlRoot = Join-Path $taskStateRoot 'mysql-8.4.13-winx64'
$taskMysqlExe = Join-Path $taskMysqlRoot 'bin\mysqld.exe'
$taskDataRoot = Join-Path $taskStateRoot 'mysql-data'
$taskPidPath = Join-Path $taskStateRoot 'mysql.pid'
$taskInitPath = Join-Path $taskStateRoot 'mysql-init.sql'
$taskMarkerPath = Join-Path $taskStateRoot 'mysql-provisioned'

# Every managed path must remain inside this backend. No system services or PATH changes.
foreach ($taskPath in @($taskStateRoot, $taskArchive, $taskMysqlRoot, $taskDataRoot, $taskInitPath)) {
    if (-not [IO.Path]::GetFullPath($taskPath).StartsWith($taskBackendRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Managed MySQL path escaped the backend workspace.'
    }
}

function Get-WorkspaceMySQL {
    if (Test-Path -LiteralPath $taskPidPath) {
        $taskServerPid = [int]([IO.File]::ReadAllText($taskPidPath).Trim())
        $taskServer = Get-Process -Id $taskServerPid -ErrorAction SilentlyContinue
        if ($taskServer -and $taskServer.Path -eq $taskMysqlExe) { return $taskServer }
    }
    return $null
}

Push-Location -LiteralPath $taskBackendRoot
try {
    if ($Action -eq 'Status') {
        $taskServer = Get-WorkspaceMySQL
        if ($taskServer) { Write-Output "Workspace MySQL is running (PID $($taskServer.Id))." }
        else { Write-Output 'Workspace MySQL is stopped.' }
        return
    }
    if ($Action -eq 'Install') {
        New-Item -ItemType Directory -Path $taskStateRoot -Force | Out-Null
        $taskArchiveReady = (Test-Path -LiteralPath $taskArchive) -and ((Get-Item -LiteralPath $taskArchive).Length -eq 281154912)
        if (-not $taskArchiveReady) {
            & curl.exe --fail --location --continue-at - --max-time 240 'https://cdn.mysql.com/Downloads/MySQL-8.4/mysql-8.4.13-winx64.zip' --output $taskArchive
            if ($LASTEXITCODE -ne 0) { throw 'Download incomplete; rerun Install to resume.' }
        }
        # Official published integrity checksum, checked over authenticated HTTPS download.
        if ((Get-FileHash -LiteralPath $taskArchive -Algorithm MD5).Hash -ne '7B94489D5524DEA9B27097068BEA25A8') {
            throw 'MySQL archive checksum mismatch. Do not run this archive.'
        }
        if (-not (Test-Path -LiteralPath $taskMysqlExe)) {
            Expand-Archive -LiteralPath $taskArchive -DestinationPath $taskStateRoot
        }
        Write-Output 'MySQL 8.4.13 ZIP verified and extracted under .local.'
        return
    }
    if ($Action -eq 'Stop') {
        if (Get-WorkspaceMySQL) {
            & uv run python -m scripts.provision_mysql stop
            if ($LASTEXITCODE -ne 0) { throw 'MySQL shutdown failed.' }
            Write-Output 'Workspace MySQL shutdown requested.'
        } else { Write-Output 'Workspace MySQL is already stopped.' }
        return
    }
    if (Get-WorkspaceMySQL) { Write-Output 'Workspace MySQL is already running.'; return }
    if (-not (Test-Path -LiteralPath $taskMysqlExe)) { throw 'Run -Action Install first.' }
    if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
        throw "Port $Port is occupied; no existing process was changed."
    }
    if (-not (Test-Path -LiteralPath (Join-Path $taskDataRoot 'mysql'))) {
        & $taskMysqlExe --no-defaults --initialize-insecure "--basedir=$taskMysqlRoot" "--datadir=$taskDataRoot" --console
        if ($LASTEXITCODE -ne 0) { throw 'MySQL data initialization failed.' }
    }
    $taskArguments = @(
        '--no-defaults', "--basedir=`"$taskMysqlRoot`"", "--datadir=`"$taskDataRoot`"",
        '--bind-address=127.0.0.1', "--port=$Port", '--mysqlx=OFF',
        "--log-error=`"$(Join-Path $taskStateRoot 'mysql-error.log')`"", "--pid-file=`"$taskPidPath`"",
        '--character-set-server=utf8mb4', '--collation-server=utf8mb4_0900_ai_ci'
    )
    if (-not (Test-Path -LiteralPath $taskMarkerPath)) {
        & uv run python -m scripts.provision_mysql write-init
        if ($LASTEXITCODE -ne 0) { throw 'Cannot prepare local initialization.' }
        $taskArguments += "--init-file=`"$taskInitPath`""
    }
    Start-Process -FilePath $taskMysqlExe -ArgumentList $taskArguments -WindowStyle Hidden | Out-Null
    & uv run python -m scripts.provision_mysql wait
    if ($LASTEXITCODE -ne 0) { throw 'MySQL startup failed.' }
    [IO.File]::WriteAllText($taskMarkerPath, 'initialized')
    if (Test-Path -LiteralPath $taskInitPath) { Remove-Item -LiteralPath $taskInitPath }
    Write-Output "Workspace MySQL ready on 127.0.0.1:$Port."
} finally { Pop-Location }
