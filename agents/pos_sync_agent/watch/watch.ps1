# Restores the newest True5 backup into the snapshot and runs the agent on it, when there is a new one.
#
# Run every 30 minutes by the scheduled task install_task.ps1 creates. A run with nothing new does
# nothing; a backup still being copied is left for the next run; a failed sync is retried on the
# next run without restoring again. Nothing in the backup folder is ever changed or deleted.
#
#   powershell -ExecutionPolicy Bypass -File watch.ps1            # what the task runs
#   powershell -ExecutionPolicy Bypass -File watch.ps1 -Config C:\other\config.ini

param([string]$Config)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$agentDir = Split-Path -Parent $here
. (Join-Path $here 'watch_lib.ps1')

if (-not $Config) { $Config = Join-Path $agentDir 'config.ini' }
$logDir = Join-Path $agentDir 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'watch.log'
if ((Test-Path $logFile) -and (Get-Item $logFile).Length -gt 5MB) {
    Move-Item -Force $logFile "$logFile.1"
}
$log = {
    param($m)
    $line = '{0}  {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m
    Add-Content -LiteralPath $logFile -Value $line -Encoding UTF8
    Write-Host $line
}

# One run at a time: a restore can take longer than the 30 minutes between runs.
$mutex = New-Object System.Threading.Mutex($false, 'Global\RetailTrue5Watch')
if (-not $mutex.WaitOne(0)) { exit 0 }
try {
    $settings = Get-WatchSettings (Read-Ini $Config) $agentDir
    $code = Invoke-Watch $settings (Join-Path $agentDir 'watch_state.json') $log
} catch {
    & $log "ERROR $($_.Exception.Message)"
    $code = 1
} finally {
    $mutex.ReleaseMutex()
}
exit $code
