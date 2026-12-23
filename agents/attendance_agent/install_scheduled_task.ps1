<#
.SYNOPSIS
    Register the Retail Chain attendance agent as a Windows scheduled task that keeps it running.

.DESCRIPTION
    The task starts launcher.py, which keeps `agent.py --loop` running and starts it again
    whenever it ends; the agent reads the terminals every quarter hour by itself. The task only has
    to start the launcher, and it does so:

      1. at startup, so a PC that boots without anybody signing in still collects;
      2. at logon;
      3. when the PC wakes from sleep;
      4. every 15 minutes as a backstop, repeating with no end date. While the launcher runs these
         starts are ignored (MultipleInstances IgnoreNew); if it ever died, the next one restarts it.

    Why it changed (owner, 2026-11-19): the old task repeated "every 15 minutes" from a daily
    trigger at midnight, and Windows starts none of those repeats on a day whose midnight the PC
    spent switched off or asleep. Branches that close their PC at night delivered once at logon,
    or not at all, until somebody went to the branch.

    It runs as SYSTEM: no logon needed, nobody signing out stops it. It also stops the PC from
    sleeping on mains power (-AllowSleep keeps the PC's own setting), because a sleeping PC reads
    no terminal.

    Run it in an elevated PowerShell (install_agent.cmd does that for you).

.EXAMPLE
    .\install_scheduled_task.ps1
    .\install_scheduled_task.ps1 -AllowSleep
    .\install_scheduled_task.ps1 -AsCurrentUser      # the old way: only while somebody is signed in

.NOTES
    Re-running replaces the existing task of the same name.
#>
[CmdletBinding()]
param(
    [int]    $IntervalMinutes = 15,
    [string] $TaskName        = "Retail Attendance Agent",
    [string] $PythonExe       = "",
    [switch] $AsCurrentUser,
    [switch] $AllowSleep
)

$ErrorActionPreference = 'Stop'

$here = Split-Path -Parent $MyInvocation.MyCommand.Definition
$launcher = Join-Path $here 'launcher.py'
foreach ($needed in @('agent.py', 'launcher.py')) {
    if (-not (Test-Path (Join-Path $here $needed))) { throw "$needed not found in $here" }
}
if (-not (Test-Path (Join-Path $here 'config.ini'))) {
    throw "No config.ini beside the agent. Copy config.example.ini to config.ini and fill it in first."
}

$elevated = ([Security.Principal.WindowsPrincipal] `
    [Security.Principal.WindowsIdentity]::GetCurrent()
).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $elevated) {
    throw "Run this in PowerShell opened with 'Run as administrator' (or double-click install_agent.cmd)."
}

if (-not $PythonExe) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $cmd) { throw "Python not found on PATH. Pass -PythonExe with the full path." }
    $PythonExe = $cmd.Source
}
if (-not (Test-Path $PythonExe)) { throw "Python not found at $PythonExe" }
# pythonw: no console window flashing on the branch PC. Everything goes to logs\ either way.
$pythonw = Join-Path (Split-Path -Parent $PythonExe) 'pythonw.exe'
$runner  = if (Test-Path $pythonw) { $pythonw } else { $PythonExe }

Write-Host "Python   : $runner"
Write-Host "Launcher : $launcher"
Write-Host "Runs as  : $(if ($AsCurrentUser) { 'the signed-in user' } else { 'SYSTEM (no logon needed)' })"

$action = New-ScheduledTaskAction -Execute $runner -Argument ('"{0}"' -f $launcher) -WorkingDirectory $here

# --- triggers ------------------------------------------------------------------------------
$atStartup = New-ScheduledTaskTrigger -AtStartup
# A minute for the network stack to get its address and a route to the terminal.
$atStartup.Delay = 'PT1M'
$atLogOn = New-ScheduledTaskTrigger -AtLogOn

# Waking from sleep is Power-Troubleshooter event 1 in the System log.
$eventClass = Get-CimClass -ClassName MSFT_TaskEventTrigger -Namespace Root/Microsoft/Windows/TaskScheduler
$onWake = New-CimInstance -CimClass $eventClass -ClientOnly
$onWake.Enabled = $true
$onWake.Subscription = @"
<QueryList><Query Id="0" Path="System"><Select Path="System">*[System[Provider[@Name='Microsoft-Windows-Power-Troubleshooter'] and EventID=1]]</Select></Query></QueryList>
"@

# The backstop: from now on, every N minutes, with no end. No -RepetitionDuration means
# "indefinitely" on Windows 10 and later; older builds that refuse it get ten years instead.
try {
    $backstop = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
        -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes)
} catch {
    $backstop = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
        -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) `
        -RepetitionDuration (New-TimeSpan -Days 3650)
}

# --- settings: never stopped for running long, restarted when it fails ----------------------
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)

$principal = if ($AsCurrentUser) {
    New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive
} else {
    New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
}

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Write-Host "Replacing existing task '$TaskName'."
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}

Register-ScheduledTask -TaskName $TaskName -Action $action `
    -Trigger @($atStartup, $atLogOn, $onWake, $backstop) -Settings $settings -Principal $principal `
    -Description "Keeps the Retail Chain attendance agent running: reads the branch ZKTeco terminal every $IntervalMinutes minutes and posts the punches to Odoo." `
    -ErrorAction Stop | Out-Null

# Registration reporting success is not the same as the task existing: ask for it back.
$registered = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $registered) {
    throw "Register-ScheduledTask reported no error, but '$TaskName' does not exist afterwards."
}
$count = @($registered.Triggers).Count
if ($count -lt 4) { throw "Expected four triggers (startup, logon, wake, backstop) but found $count." }

# --- the PC stays awake on mains power ------------------------------------------------------
if (-not $AllowSleep) {
    powercfg /change standby-timeout-ac 0 | Out-Null
    powercfg /change hibernate-timeout-ac 0 | Out-Null
    Write-Host "Sleep on mains power: off (the agent cannot read the terminal while the PC sleeps)."
}

Start-ScheduledTask -TaskName $TaskName
Write-Host ""
Write-Host "Registered and started '$TaskName' ($count triggers). Checking it in 40 seconds..." -ForegroundColor Green
Start-Sleep -Seconds 40
foreach ($name in @('launcher.log', 'agent.log')) {
    $file = Join-Path $here "logs\$name"
    Write-Host "--- $name"
    if (Test-Path $file) { Get-Content $file -Tail 8 } else { Write-Host "(not written yet)" -ForegroundColor Yellow }
}
Write-Host ""
Write-Host "The agent.log lines above should end with '=== run end' and the terminal's records."
