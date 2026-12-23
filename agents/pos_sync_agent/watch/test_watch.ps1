# Tests for watch_lib.ps1, with SQL Server and the agent replaced. Runs on Windows PowerShell or pwsh:
#
#   powershell -ExecutionPolicy Bypass -File pos_sync_agent\watch\test_watch.ps1

$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) 'watch_lib.ps1')

$script:failed = 0
function Check([string]$Name, [scriptblock]$Test) {
    try { & $Test; Write-Host "ok    $Name" }
    catch { $script:failed++; Write-Host "FAIL  $Name -- $($_.Exception.Message)" }
}
function Equal($Expected, $Actual) {
    if ("$Expected" -ne "$Actual") { throw "expected '$Expected', got '$Actual'" }
}
function Throws([scriptblock]$Block, [string]$Like) {
    try { & $Block } catch { if ("$_" -notlike "*$Like*") { throw "threw '$_', expected *$Like*" }; return }
    throw 'did not throw'
}

$root = Join-Path ([System.IO.Path]::GetTempPath()) ("watch_test_" + [guid]::NewGuid().ToString('N'))
$backups = Join-Path $root 'backups'
New-Item -ItemType Directory -Force -Path $backups | Out-Null

function New-Backup([string]$Name, [int]$MinutesAgo) {
    $p = Join-Path $backups $Name
    Set-Content -LiteralPath $p -Value 'x'
    (Get-Item $p).LastWriteTimeUtc = (Get-Date).ToUniversalTime().AddMinutes(-$MinutesAgo)
}

function Settings([string]$Database = 'true5_snapshot') {
    Get-WatchSettings @{ source = @{ database = $Database; server = 'srv' };
                         restore = @{ backup_dir = $backups; settle_seconds = '0'; data_dir = $root } } $root
}

# ---------------------------------------------------------------- doubles

$script:sql = New-Object System.Collections.ArrayList
$script:agentCodes = New-Object System.Collections.Queue
$script:fileList = @([pscustomobject]@{ LogicalName = "True5_Data"; Type = 'D'; Size = 1000 },
                     [pscustomobject]@{ LogicalName = "True5_Log"; Type = 'L'; Size = 500 })
$script:sqlError = $null

function Invoke-Sql([string]$Server, [string]$Sql, [string]$Database = 'master') {
    [void]$script:sql.Add($Sql)
    $t = New-Object System.Data.DataTable
    if ($Sql -like 'RESTORE FILELISTONLY*') {
        [void]$t.Columns.Add('LogicalName'); [void]$t.Columns.Add('Type'); [void]$t.Columns.Add('Size', [int64])
        foreach ($f in $script:fileList) { [void]$t.Rows.Add($f.LogicalName, $f.Type, $f.Size) }
    } elseif ($Sql -like '*sys.master_files*') {
        [void]$t.Columns.Add('b', [int64]); [void]$t.Rows.Add(0)
    } elseif ($Sql -like '*sys.databases*') {
        [void]$t.Columns.Add('n', [int]); [void]$t.Rows.Add(1)
    } elseif ($Sql -like 'RESTORE DATABASE*' -and $script:sqlError) {
        throw $script:sqlError
    }
    return , $t
}
function Invoke-AgentSync($Settings) {
    if ($script:agentCodes.Count) { return $script:agentCodes.Dequeue() }
    return 0
}
$quiet = { param($m) }

# ---------------------------------------------------------------- settings

Check 'the hand-restored true5 is never the target' {
    Throws { Settings 'true5' } 'never overwrites'
    Throws { Settings 'TRUE5' } 'never overwrites'
}
Check 'odd database names are refused' { Throws { Settings 'snap]; DROP' } 'letters, digits' }
Check 'backup_dir is required' {
    Throws { Get-WatchSettings @{ source = @{ database = 'true5_snapshot' }; restore = @{} } $root } 'backup_dir'
}

# ---------------------------------------------------------------- choosing the file

Check 'the newest .bak wins and other files are ignored' {
    New-Backup 'true5_backup_2026_10_11_080001_1.bak' 240
    New-Backup 'true5_backup_2026_10_11_120001_2.bak' 10
    New-Backup 'true5_backup_2026_10_12_000000_9.rar' 1
    Equal 'true5_backup_2026_10_11_120001_2.bak' (Get-NewestBackup $backups 'true5_backup_*.bak').Name
}

Check 'plan: restore a new file, sync an unsynced one, else nothing' {
    $s = [pscustomobject]@{ restored = 'a.bak'; synced = 'a.bak' }
    Equal 'restore' (Get-WatchPlan 'b.bak' $s)
    Equal 'none' (Get-WatchPlan 'a.bak' $s)
    $s.synced = ''
    Equal 'sync' (Get-WatchPlan 'a.bak' $s)
}

Check 'restore moves every file into the data folder and escapes quotes' {
    $file = [pscustomobject]@{ FullName = "E:\Back'up\x.bak" }
    $sql = Get-RestoreSql (Settings) $file $script:fileList 'D:\Data'
    if ($sql -notlike "*FROM DISK = N'E:\Back''up\x.bak'*") { throw $sql }
    if ($sql -notlike "*MOVE N'True5_Data' TO N'D:\Data*true5_snapshot_True5_Data.mdf'*") { throw $sql }
    if ($sql -notlike "*MOVE N'True5_Log' TO N'D:\Data*true5_snapshot_True5_Log.ldf'*") { throw $sql }
    if ($sql -notlike 'RESTORE DATABASE `[true5_snapshot`] *REPLACE*') { throw $sql }
}

# ---------------------------------------------------------------- the whole run

$state = Join-Path $root 'state.json'

Check 'first run restores, syncs and remembers' {
    $script:sql.Clear()
    Equal 0 (Invoke-Watch (Settings) $state $quiet)
    $s = Read-WatchState $state
    Equal 'true5_backup_2026_10_11_120001_2.bak' $s.restored
    Equal 'true5_backup_2026_10_11_120001_2.bak' $s.synced
    if (-not ($script:sql | Where-Object { $_ -like 'RESTORE DATABASE*' })) { throw 'no restore' }
    if (-not ($script:sql | Where-Object { $_ -like '*READ_ONLY*' })) { throw 'snapshot not set read-only' }
}

Check 'the same file again does nothing' {
    $script:sql.Clear()
    Equal 0 (Invoke-Watch (Settings) $state $quiet)
    Equal 0 $script:sql.Count
}

Check 'a failed sync is retried without restoring again' {
    New-Backup 'true5_backup_2026_10_11_160001_3.bak' 5
    $script:agentCodes.Enqueue(1)
    Equal 1 (Invoke-Watch (Settings) $state $quiet)
    Equal '' (Read-WatchState $state).synced
    $script:sql.Clear()
    Equal 0 (Invoke-Watch (Settings) $state $quiet)
    Equal 0 $script:sql.Count
    Equal 'true5_backup_2026_10_11_160001_3.bak' (Read-WatchState $state).synced
}

Check 'a file that grows while we wait is not settled' {
    $f = Get-Item (Join-Path $backups 'true5_backup_2026_10_11_080001_1.bak')
    Equal $false (Test-FileSettled $f 0 { param($s) Add-Content -LiteralPath $f.FullName -Value 'more' })
    Equal $true (Test-FileSettled $f 0 { param($s) })
}

# Held open by its writer: Windows refuses the exclusive open, which is what this checks. (On Linux
# file sharing is advisory and this passes either way; the size check above is the portable half.)
Check 'a file still being written is left for the next run' {
    New-Backup 'true5_backup_2026_10_11_200001_4.bak' 0
    $locked = [System.IO.File]::Open((Join-Path $backups 'true5_backup_2026_10_11_200001_4.bak'), 'Open', 'ReadWrite', 'None')
    try {
        $script:sql.Clear()
        Equal 0 (Invoke-Watch (Settings) $state $quiet)
        Equal 0 $script:sql.Count
        Equal 'true5_backup_2026_10_11_160001_3.bak' (Read-WatchState $state).restored
    } finally { $locked.Close() }
}

Check 'not enough disk space stops before touching the snapshot' {
    $script:fileList = @([pscustomobject]@{ LogicalName = 'True5_Data'; Type = 'D'; Size = [int64]1e18 })
    $script:sql.Clear()
    Throws { Invoke-Watch (Settings) $state $quiet } 'not enough space'
    if ($script:sql | Where-Object { $_ -like 'ALTER DATABASE*' -or $_ -like 'RESTORE DATABASE*' }) { throw 'snapshot touched' }
    $script:fileList = @([pscustomobject]@{ LogicalName = 'True5_Data'; Type = 'D'; Size = 1000 })
}

Check 'access denied says which permission to grant, and the snapshot is reopened' {
    $script:sqlError = 'Operating system error 5(Access is denied.)'
    $script:sql.Clear()
    Throws { Invoke-Watch (Settings) $state $quiet } 'icacls'
    if (-not ($script:sql | Where-Object { $_ -eq 'ALTER DATABASE [true5_snapshot] SET MULTI_USER' })) { throw 'left in single-user' }
    Equal 'true5_backup_2026_10_11_160001_3.bak' (Read-WatchState $state).restored
    $script:sqlError = $null
}

Check 'nothing in the backup folder is changed or removed' {
    Equal 5 (Get-ChildItem $backups).Count
}

# ---------------------------------------------------------------- the tunnel

Check 'tunnel settings need a host and default the rest' {
    Throws { Get-TunnelSettings @{ tunnel = @{} } } 'host'
    $t = Get-TunnelSettings @{ tunnel = @{ host = '79.143.181.192' } }
    Equal 'true5tunnel 15432 5433' ("{0} {1} {2}" -f $t.User, $t.LocalPort, $t.RemotePort)
}

Check 'tunnel forwards only the database port, on localhost, and never prompts' {
    $a = (Get-TunnelArgs (Get-TunnelSettings @{ tunnel = @{ host = 'h'; key = 'C:\k' } })) -join ' '
    foreach ($want in '-N', '-L 127.0.0.1:15432:127.0.0.1:5433', 'BatchMode=yes', 'StrictHostKeyChecking=yes',
                      'ExitOnForwardFailure=yes', '-i C:\k', 'true5tunnel@h') {
        if ($a -notlike "*$want*") { throw "missing $want in: $a" }
    }
}

Check 'tunnel reconnects quickly, then backs off to five minutes' {
    Equal '30 60 120 240 300 300' ((1..6 | ForEach-Object { Get-TunnelBackoff $_ }) -join ' ')
}

Check 'no sync while the tunnel is down; it is retried, not lost' {
    New-Backup 'true5_backup_2026_10_12_000001_5.bak' -1
    $s = Settings
    $s.TunnelPort = 1          # nothing listens on port 1
    Equal 1 (Invoke-Watch $s $state $quiet)
    $st = Read-WatchState $state
    Equal 'true5_backup_2026_10_12_000001_5.bak' $st.restored
    Equal '' $st.synced
    $s.TunnelPort = 0
    Equal 0 (Invoke-Watch $s $state $quiet)
    Equal 'true5_backup_2026_10_12_000001_5.bak' (Read-WatchState $state).synced
}

Remove-Item -Recurse -Force $root
if ($script:failed) { Write-Host "$script:failed failed"; exit 1 }
Write-Host 'all passed'
