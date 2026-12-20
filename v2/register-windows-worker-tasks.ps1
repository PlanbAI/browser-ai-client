param(
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$config = Join-Path $root '.env.windows-worker'
$workerScript = Join-Path $root 'run-windows-worker.ps1'
if (-not (Test-Path $config)) {
    throw "Missing $config"
}

$names = @('Browser AI Worker Tunnel', 'Browser AI Windows Worker')
if (-not $Force) {
    foreach ($name in $names) {
        if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
            throw "Task '$name' already exists. Review it, or rerun with -Force to replace only these named tasks."
        }
    }
}

$ssh = (Get-Command ssh.exe -ErrorAction Stop).Source
$powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$tunnelArgs = '-N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -L 127.0.0.1:18001:127.0.0.1:18443 bot-hosting'
$workerArgs = '-NoProfile -ExecutionPolicy Bypass -File "' + $workerScript + '"'
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal `
    -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive `
    -RunLevel Limited

$tunnelAction = New-ScheduledTaskAction -Execute $ssh -Argument $tunnelArgs
$workerAction = New-ScheduledTaskAction `
    -Execute $powershell `
    -Argument $workerArgs `
    -WorkingDirectory $root

Register-ScheduledTask `
    -TaskName $names[0] `
    -Description 'Loopback-only SSH forward for the authenticated Windows AI browser worker.' `
    -Action $tunnelAction -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Register-ScheduledTask `
    -TaskName $names[1] `
    -Description 'Outbound WSS browser worker for the central AI gateway; waits for Chrome to close before reserving its profile.' `
    -Action $workerAction -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null

Get-ScheduledTask -TaskName $names | Select-Object TaskName, State
