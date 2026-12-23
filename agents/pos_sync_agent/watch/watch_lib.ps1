# Functions behind watch.ps1: find the newest True5 backup, restore it over the snapshot, run the agent.
#
# Kept apart from watch.ps1 so test_watch.ps1 can load them with SQL Server and the agent replaced.

$ErrorActionPreference = 'Stop'

# The restored copy may never be called this: on the developer machines `true5` is the copy that
# was restored by hand and is worked with in SSMS, and a scheduled task must not overwrite it.
$script:ProtectedNames = @('true5')

function Read-Ini([string]$Path) {
    $ini = @{}
    $section = ''
    foreach ($line in [System.IO.File]::ReadAllLines($Path)) {
        $t = $line.Trim()
        if ($t -eq '' -or $t.StartsWith(';') -or $t.StartsWith('#')) { continue }
        if ($t -match '^\[(.+)\]$') { $section = $Matches[1].Trim(); $ini[$section] = @{}; continue }
        if ($section -and $t -match '^([^=]+)=(.*)$') { $ini[$section][$Matches[1].Trim()] = $Matches[2].Trim() }
    }
    return $ini
}

function Get-WatchSettings($Ini, [string]$AgentDir) {
    foreach ($s in 'source', 'restore') {
        if (-not $Ini.ContainsKey($s)) { throw "config.ini has no [$s] section" }
    }
    $src, $rst = $Ini['source'], $Ini['restore']
    $get = { param($h, $k, $d) if ($h.ContainsKey($k) -and $h[$k] -ne '') { $h[$k] } else { $d } }
    $settings = [pscustomobject]@{
        Server      = & $get $src 'server' 'localhost\SQLEXPRESS'
        Snapshot    = & $get $src 'database' ''
        BackupDir   = & $get $rst 'backup_dir' ''
        Pattern     = & $get $rst 'pattern' 'true5_backup_*.bak'
        DataDir     = & $get $rst 'data_dir' ''
        Python      = & $get $rst 'python' 'python'
        StaleHours  = [double](& $get $rst 'stale_hours' '6')
        SettleSecs  = [int](& $get $rst 'settle_seconds' '60')
        AgentDir    = $AgentDir
        # The tunnel's local end, when the database is reached through one: a sync is not started
        # while it is down, so the run is retried later instead of failing inside the agent.
        TunnelPort  = if ($Ini.ContainsKey('tunnel')) { [int](& $get $Ini['tunnel'] 'local_port' '15432') } else { 0 }
    }
    # The agent reads [source] database; the watch restores into the same name, so the two can never
    # point at different copies.
    if ($settings.Snapshot -notmatch '^[A-Za-z0-9_]+$') {
        throw "[source] database '$($settings.Snapshot)': letters, digits and _ only"
    }
    if ($script:ProtectedNames -contains $settings.Snapshot.ToLowerInvariant()) {
        throw "[source] database is '$($settings.Snapshot)': the scheduled restore never overwrites it -- use true5_snapshot"
    }
    if (-not $settings.BackupDir) { throw '[restore] backup_dir is required' }
    return $settings
}

function Get-NewestBackup([string]$Dir, [string]$Pattern) {
    # Newest by the time the file was last written, then by name (the name carries the backup time).
    Get-ChildItem -LiteralPath $Dir -Filter $Pattern -File |
        Sort-Object -Property @{ Expression = 'LastWriteTimeUtc'; Descending = $true },
                              @{ Expression = 'Name'; Descending = $true } |
        Select-Object -First 1
}

function Test-FileSettled($File, [int]$Seconds, [scriptblock]$Sleep = { param($s) Start-Sleep -Seconds $s }) {
    # A backup still being copied in grows, and its writer holds it open. Restoring it then fails at
    # best, so wait until the size holds for $Seconds and nobody else has the file open.
    $before = (Get-Item -LiteralPath $File.FullName).Length
    & $Sleep $Seconds
    $after = (Get-Item -LiteralPath $File.FullName).Length
    if ($before -ne $after) { return $false }
    try {
        $fs = [System.IO.File]::Open($File.FullName, 'Open', 'Read', 'None')
        $fs.Close()
        return $true
    } catch {
        return $false
    }
}

function Read-WatchState([string]$Path) {
    if (Test-Path -LiteralPath $Path) {
        return Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
    }
    return [pscustomobject]@{ restored = ''; restored_at = ''; synced = ''; synced_at = '' }
}

function Write-WatchState([string]$Path, $State) {
    # Written to a temporary file and moved over the old one, so a power cut mid-write cannot leave
    # a half-written state that would make the next run skip or repeat work.
    $tmp = "$Path.tmp"
    $State | ConvertTo-Json | Set-Content -LiteralPath $tmp -Encoding UTF8
    Move-Item -LiteralPath $tmp -Destination $Path -Force
}

function Get-WatchPlan([string]$Newest, $State) {
    # 'restore' -> restore the file, then sync. 'sync' -> the file is restored but its sync did not
    # finish (the agent failed, or the machine stopped), so only the sync is repeated.
    if (-not $Newest) { return 'none' }
    if ($State.restored -ne $Newest) { return 'restore' }
    if ($State.synced -ne $Newest) { return 'sync' }
    return 'none'
}

function Invoke-Sql([string]$Server, [string]$Sql, [string]$Database = 'master') {
    $cn = New-Object System.Data.SqlClient.SqlConnection "Server=$Server;Database=$Database;Integrated Security=True;TrustServerCertificate=True"
    try {
        $cn.Open()
        $cmd = $cn.CreateCommand()
        $cmd.CommandText = $Sql
        $cmd.CommandTimeout = 0          # a restore of a growing database has no fixed length
        $table = New-Object System.Data.DataTable
        (New-Object System.Data.SqlClient.SqlDataAdapter $cmd).Fill($table) | Out-Null
        return , $table
    } finally {
        $cn.Close()
    }
}

function Get-RestoreSql($Settings, $File, $Files, [string]$DataDir) {
    $q = { param($s) $s.Replace("'", "''") }
    $db = $Settings.Snapshot
    $moves = foreach ($f in $Files) {
        $ext = if ($f.Type -eq 'L') { 'ldf' } else { 'mdf' }
        # Path.Combine, not Join-Path: Join-Path insists the drive exists in this session.
        $target = [System.IO.Path]::Combine($DataDir, ("{0}_{1}.{2}" -f $db, ($f.LogicalName -replace '[^A-Za-z0-9_]', '_'), $ext))
        "MOVE N'{0}' TO N'{1}'" -f (& $q $f.LogicalName), (& $q $target)
    }
    return "RESTORE DATABASE [$db] FROM DISK = N'$(& $q $File.FullName)' WITH REPLACE, RECOVERY, STATS = 10, " +
           ($moves -join ', ')
}

function Restore-Snapshot($Settings, $File, [scriptblock]$Log) {
    $q = $File.FullName.Replace("'", "''")
    $files = Invoke-Sql $Settings.Server "RESTORE FILELISTONLY FROM DISK = N'$q'"
    if ($files.Rows.Count -eq 0) { throw "$($File.Name): RESTORE FILELISTONLY returned no files" }

    $dataDir = $Settings.DataDir
    if (-not $dataDir) {
        $dataDir = (Invoke-Sql $Settings.Server "SELECT CAST(SERVERPROPERTY('InstanceDefaultDataPath') AS nvarchar(400)) AS p").Rows[0].p
    }

    # Room on the data drive for the restored files, less what the snapshot they replace takes now.
    $db = $Settings.Snapshot
    $need = [int64]0
    foreach ($f in $files) { $need += [int64]$f.Size }
    $have = (Invoke-Sql $Settings.Server "SELECT CAST(COALESCE(SUM(CAST(size AS bigint)) * 8192, 0) AS bigint) AS b FROM sys.master_files WHERE database_id = DB_ID(N'$db')").Rows[0].b
    $free = (New-Object System.IO.DriveInfo ([System.IO.Path]::GetPathRoot($dataDir))).AvailableFreeSpace
    if ($need - [int64]$have -gt $free) {
        throw ("not enough space on {0}: the restore needs {1:N1} GB more, {2:N1} GB free" -f
               [System.IO.Path]::GetPathRoot($dataDir), (($need - $have) / 1GB), ($free / 1GB))
    }

    & $Log ("restoring {0} into [{1}] ({2:N1} GB) ..." -f $File.Name, $db, ($need / 1GB))
    $exists = (Invoke-Sql $Settings.Server "SELECT COUNT(*) AS n FROM sys.databases WHERE name = N'$db'").Rows[0].n
    if ($exists -gt 0) {
        # Anyone still reading the old snapshot (SSMS, a manual agent run) is disconnected: the copy
        # they read is about to be replaced anyway.
        Invoke-Sql $Settings.Server "ALTER DATABASE [$db] SET SINGLE_USER WITH ROLLBACK IMMEDIATE" | Out-Null
    }
    try {
        Invoke-Sql $Settings.Server (Get-RestoreSql $Settings $File $files $dataDir) | Out-Null
    } catch {
        if ($exists -gt 0) {
            try { Invoke-Sql $Settings.Server "ALTER DATABASE [$db] SET MULTI_USER" | Out-Null } catch { }
        }
        if ("$_" -match 'Access is denied|Operating system error 5') {
            throw ("SQL Server cannot read {0}. Give its service account read access once, as administrator:`n" +
                   "  icacls `"{1}`" /grant 'NT SERVICE\MSSQL`$SQLEXPRESS:(OI)(CI)RX'") -f $File.FullName, $Settings.BackupDir
        }
        throw
    }
    # The agent only reads; a read-only snapshot makes sure nothing else writes to it either.
    Invoke-Sql $Settings.Server "ALTER DATABASE [$db] SET MULTI_USER; ALTER DATABASE [$db] SET READ_ONLY WITH ROLLBACK IMMEDIATE" | Out-Null
}

function Test-TcpPort([string]$HostName, [int]$Port, [int]$TimeoutMs = 3000) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $wait = $client.BeginConnect($HostName, $Port, $null, $null)
        if (-not $wait.AsyncWaitHandle.WaitOne($TimeoutMs)) { return $false }
        $client.EndConnect($wait)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

# --------------------------------------------------------------------------- the tunnel

function Get-TunnelSettings($Ini) {
    if (-not $Ini.ContainsKey('tunnel')) { throw 'config.ini has no [tunnel] section' }
    $t = $Ini['tunnel']
    $get = { param($k, $d) if ($t.ContainsKey($k) -and $t[$k] -ne '') { $t[$k] } else { $d } }
    $s = [pscustomobject]@{
        Host       = & $get 'host' ''
        User       = & $get 'user' 'true5tunnel'
        Key        = & $get 'key' 'C:\ProgramData\retail\tunnel_key'
        LocalPort  = [int](& $get 'local_port' '15432')
        RemotePort = [int](& $get 'remote_port' '5433')
    }
    if (-not $s.Host) { throw '[tunnel] host is required' }
    return $s
}

function Get-TunnelArgs($T) {
    # BatchMode: never stop to ask for a password or a host key in a task nobody watches.
    # StrictHostKeyChecking=yes: the server's key must already be known -- a changed key means the
    # tunnel is not talking to our server, and it must not connect.
    # ExitOnForwardFailure: if the local port cannot be opened, exit instead of hanging connected.
    # ServerAlive*: notice a dead connection within 90 seconds and reconnect.
    @('-N', '-i', $T.Key,
      '-L', ('127.0.0.1:{0}:127.0.0.1:{1}' -f $T.LocalPort, $T.RemotePort),
      '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'ExitOnForwardFailure=yes',
      '-o', 'ServerAliveInterval=30', '-o', 'ServerAliveCountMax=3',
      ('{0}@{1}' -f $T.User, $T.Host))
}

function Get-TunnelBackoff([int]$Failures) {
    # 30 s, 60 s, 2 min, 4 min, then every 5 min: quick after a blip, and slow enough after that not
    # to look like an attack to fail2ban on the server, which would lock the tunnel out for longer.
    [Math]::Min(300, 30 * [Math]::Pow(2, [Math]::Max(0, $Failures - 1)))
}

function Invoke-AgentSync($Settings) {
    $agent = Join-Path $Settings.AgentDir 'agent.py'
    & $Settings.Python $agent 'sync' | Out-Null
    return $LASTEXITCODE
}

function Invoke-Watch($Settings, [string]$StatePath, [scriptblock]$Log) {
    $newest = Get-NewestBackup $Settings.BackupDir $Settings.Pattern
    if (-not $newest) {
        & $Log "WARNING no $($Settings.Pattern) in $($Settings.BackupDir)"
        return 1
    }
    $age = ((Get-Date).ToUniversalTime() - $newest.LastWriteTimeUtc).TotalHours
    if ($age -gt $Settings.StaleHours) {
        & $Log ("WARNING newest backup {0} is {1:N1} hours old -- the backups have stopped arriving" -f $newest.Name, $age)
    }

    $state = Read-WatchState $StatePath
    $plan = Get-WatchPlan $newest.Name $state
    if ($plan -eq 'none') { return 0 }

    if ($plan -eq 'restore') {
        if (-not (Test-FileSettled $newest $Settings.SettleSecs)) {
            & $Log "$($newest.Name) is still being written; next run"
            return 0
        }
        $started = Get-Date
        Restore-Snapshot $Settings $newest $Log
        $state.restored = $newest.Name
        $state.restored_at = (Get-Date).ToString('s')
        $state.synced = ''
        Write-WatchState $StatePath $state
        & $Log ("restored {0} in {1:N0}s" -f $newest.Name, ((Get-Date) - $started).TotalSeconds)
    }

    if ($Settings.TunnelPort -and -not (Test-TcpPort '127.0.0.1' $Settings.TunnelPort)) {
        & $Log "tunnel to the database is down (127.0.0.1:$($Settings.TunnelPort)); sync left for the next run"
        return 1
    }
    $code = Invoke-AgentSync $Settings
    if ($code -ne 0) {
        & $Log "ERROR agent sync exited $code -- see logs\agent.log; it is retried on the next run"
        return $code
    }
    $state.synced = $newest.Name
    $state.synced_at = (Get-Date).ToString('s')
    Write-WatchState $StatePath $state
    & $Log "synced $($newest.Name)"
    return 0
}
