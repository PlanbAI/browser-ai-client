$ErrorActionPreference = 'Stop'
$configPath = Join-Path $PSScriptRoot '.env.windows-worker'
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
if (Get-Process chrome -ErrorAction SilentlyContinue) {
    throw 'Close all Google Chrome windows before starting the AI worker; the worker needs exclusive profile access.'
}
if (-not (Test-Path $env:WORKER_CA_FILE)) {
    throw "Gateway CA certificate not found: $env:WORKER_CA_FILE"
}

Push-Location $PSScriptRoot
try {
    & '.\.venv\Scripts\python.exe' -m gateway.workstation_worker
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    Pop-Location
}
