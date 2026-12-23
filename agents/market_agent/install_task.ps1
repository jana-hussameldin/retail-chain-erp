# Creates (or removes) the nightly task that runs `agent.py collect`, at [task] at in config.ini.
#
#   powershell -ExecutionPolicy Bypass -File install_task.ps1          # as administrator
#   powershell -ExecutionPolicy Bypass -File install_task.ps1 -Remove
#
# A task of its own beside pos_sync_agent's: it needs no SQL Server rights, runs once a night rather
# than every 30 minutes, and a site that fails must never hold up a True5 sync. When retail_sales
# is reached through the tunnel, pos_sync_agent's tunnel task keeps it open for this one too.

param([switch]$Remove)

$ErrorActionPreference = 'Stop'
$name = 'Retail Market Prices'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
# Read-Ini only: the same reading of config.ini as the True5 tasks.
. (Join-Path (Split-Path -Parent $here) 'pos_sync_agent\watch\watch_lib.ps1')

if ($Remove) {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "removed: $name"
    }
    exit 0
}

$ini = Read-Ini (Join-Path $here 'config.ini')
$task = if ($ini.ContainsKey('task')) { $ini['task'] } else { @{} }
$python = if ($task['python']) { $task['python'] } else { 'python' }
$at = if ($task['at']) { $task['at'] } else { '02:40' }

$cred = Get-Credential -UserName "$env:USERDOMAIN\$env:USERNAME" -Message "Windows account the task runs as"
$action = New-ScheduledTaskAction -Execute $python -Argument 'agent.py collect' -WorkingDirectory $here
$nightly = New-ScheduledTaskTrigger -Daily -At $at
# StartWhenAvailable: a machine that was off at the hour runs it once it is back.
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 8) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -Action $action -Trigger $nightly -Settings $settings `
    -User $cred.UserName -Password $cred.GetNetworkCredential().Password -Force | Out-Null
Write-Host "installed: $name, every night at $at, as $($cred.UserName)"
Write-Host "follow it in $(Join-Path $here 'logs')"
