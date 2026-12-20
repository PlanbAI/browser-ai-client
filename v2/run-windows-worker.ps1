$ErrorActionPreference = 'Stop'
$configPath = Join-Path $PSScriptRoot '.env.windows-worker'
$logDir = Join-Path $env:LOCALAPPDATA 'Temp\opencode'
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$launcherLog = Join-Path $logDir 'windows-worker-launcher.log'
function Write-LauncherLog([string]$Message) {
    Add-Content -LiteralPath $launcherLog -Value "[$(Get-Date -Format o)] $Message"
}

Write-LauncherLog 'Worker launcher started.'
if (-not (Test-Path $configPath)) {
    throw "Missing $configPath. Copy .env.windows-worker.example and configure it locally."
}

Get-Content $configPath | ForEach-Object {
    $line = $_.Trim()
    if ($line -and -not $line.StartsWith('#')) {
        $parts = $line -split '=', 2
        if ($parts.Count -eq 2) {
            $name = $parts[0].Trim()
            $value = [Environment]::ExpandEnvironmentVariables($parts[1].Trim())
            [Environment]::SetEnvironmentVariable($name, $value, 'Process')
        }
    }
}

if (-not $env:WINDOWS_WORKER_TOKEN -or $env:WINDOWS_WORKER_TOKEN.Length -lt 32) {
    throw 'Set a separate WINDOWS_WORKER_TOKEN of at least 32 characters.'
}
while (@(Get-Process chrome -ErrorAction SilentlyContinue).Count -gt 0) {
    Write-LauncherLog 'Chrome is open; waiting before using its dedicated AI profile.'
    Write-Output 'Waiting for Chrome to close before reserving its profile for the AI worker.'
    Start-Sleep -Seconds 30
}
if (-not (Test-Path $env:WORKER_CA_FILE)) {
    throw "Gateway CA certificate not found: $env:WORKER_CA_FILE"
}

$workerLog = Join-Path $logDir 'windows-worker.err.log'
$workerOut = Join-Path $logDir 'windows-worker.out.log'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'

Push-Location $PSScriptRoot
try {
    Write-LauncherLog 'Starting the outbound WSS worker process.'
    $process = Start-Process `
        -FilePath $python `
        -ArgumentList @('-m', 'gateway.workstation_worker') `
        -WorkingDirectory $PSScriptRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $workerOut `
        -RedirectStandardError $workerLog `
        -PassThru `
        -Wait
    $workerExit = $process.ExitCode
    Write-LauncherLog "Worker process exited with code $workerExit."
    if ($workerExit -ne 0) { exit $workerExit }
} catch {
    Write-LauncherLog "Worker launcher failed: $($_.Exception.GetType().Name)"
    throw
}
finally {
    Pop-Location
}
