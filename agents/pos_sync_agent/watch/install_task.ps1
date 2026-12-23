# Creates (or removes) the two scheduled tasks: the sync (watch.ps1, every 30 minutes and after a
# restart) and, when config.ini has a [tunnel] section, the tunnel to the database (tunnel.ps1).
#
#   powershell -ExecutionPolicy Bypass -File install_task.ps1          # as administrator
#   powershell -ExecutionPolicy Bypass -File install_task.ps1 -Remove
#
# The task runs as the Windows account you type in: it must be able to restore databases on the SQL
# Server instance (sysadmin, as the account that installed SQL Server is) and to run Python. It runs
# whether or not that account is logged on.

param([switch]$Remove, [int]$Minutes = 30)

$ErrorActionPreference = 'Stop'
$sync = 'Retail True5 Sync'
$tunnel = 'Retail True5 Tunnel'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$agentDir = Split-Path -Parent $here
. (Join-Path $here 'watch_lib.ps1')

if ($Remove) {
    foreach ($n in $sync, $tunnel) {
        if (Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $n -Confirm:$false
            Write-Host "removed: $n"
        }
    }
    exit 0
}

$withTunnel = (Read-Ini (Join-Path $agentDir 'config.ini')).ContainsKey('tunnel')
$cred = Get-Credential -UserName "$env:USERDOMAIN\$env:USERNAME" -Message "Windows account the tasks run as"
$user, $password = $cred.UserName, $cred.GetNetworkCredential().Password

function New-Action([string]$Script) {
    New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument ('-NoProfile -ExecutionPolicy Bypass -File "{0}"' -f (Join-Path $here $Script)) `
        -WorkingDirectory $agentDir
}
# Ten years rather than "indefinitely": older Windows versions refuse TimeSpan.MaxValue here.
function New-Every([int]$Min) {
    New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
        -RepetitionInterval (New-TimeSpan -Minutes $Min) -RepetitionDuration (New-TimeSpan -Days 3650)
}
$boot = New-ScheduledTaskTrigger -AtStartup

if ($withTunnel) {
    # Runs for as long as the machine is up. The repeating trigger only restarts it if it ever stops;
    # while it runs, IgnoreNew leaves it alone.
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $tunnel -Action (New-Action 'tunnel.ps1') -Trigger @((New-Every 15), $boot) `
        -Settings $settings -User $user -Password $password -RunLevel Highest -Force | Out-Null
    Write-Host "installed: $tunnel, at startup, restarted within 15 minutes if it ever stops"
}

$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 3) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $sync -Action (New-Action 'watch.ps1') -Trigger @((New-Every $Minutes), $boot) `
    -Settings $settings -User $user -Password $password -RunLevel Highest -Force | Out-Null
Write-Host "installed: $sync, every $Minutes minutes and at startup, as $user"
Write-Host "first run in about a minute; follow it in $(Join-Path $agentDir 'logs')"
