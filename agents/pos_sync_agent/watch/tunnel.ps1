# Keeps the SSH tunnel to the database on the Odoo server open, reconnecting when it drops.
#
# Started at boot by the scheduled task install_task.ps1 creates, and runs until the machine stops.
# The tunnel's key may forward to the database port and nothing else (deploy/README.md, "True5 tunnel").

param([string]$Config)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$agentDir = Split-Path -Parent $here
. (Join-Path $here 'watch_lib.ps1')

if (-not $Config) { $Config = Join-Path $agentDir 'config.ini' }
$logDir = Join-Path $agentDir 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'tunnel.log'
$log = {
    param($m)
    if ((Test-Path $logFile) -and (Get-Item $logFile).Length -gt 5MB) { Move-Item -Force $logFile "$logFile.1" }
    Add-Content -LiteralPath $logFile -Value ('{0}  {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) -Encoding UTF8
}

$mutex = New-Object System.Threading.Mutex($false, 'Global\RetailTrue5Tunnel')
if (-not $mutex.WaitOne(0)) { exit 0 }
try {
    $t = Get-TunnelSettings (Read-Ini $Config)
    $sshArgs = Get-TunnelArgs $t
    $failures = 0
    while ($true) {
        & $log ("connecting {0}@{1}, local 127.0.0.1:{2}" -f $t.User, $t.Host, $t.LocalPort)
        $started = Get-Date
        & ssh.exe @sshArgs 2>&1 | ForEach-Object { & $log "ssh: $_" }
        $code = $LASTEXITCODE
        # A tunnel that stayed up a while and then dropped is a new start, not a growing failure.
        if (((Get-Date) - $started).TotalMinutes -ge 5) { $failures = 1 } else { $failures++ }
        $wait = Get-TunnelBackoff $failures
        & $log "ssh exited $code; reconnecting in $wait s"
        Start-Sleep -Seconds $wait
    }
} catch {
    & $log "ERROR $($_.Exception.Message)"
    exit 1
} finally {
    $mutex.ReleaseMutex()
}
