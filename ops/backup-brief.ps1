# backup-brief.ps1
# Nightly backup of the CivicCast Brief working files to drive D:.
# Run by the coordinator; this script does not schedule itself.

[CmdletBinding()]
param(
    [string]$Dest   = 'D:\CivicCast-Brief-backups',
    [string]$Source = 'C:\dev\civiccast-brief-scratch',
    # The desk's sign-in accounts. The default is the one register-desk-hub.ps1 uses.
    [string]$AccountsDb = (Join-Path $env:USERPROFILE 'Documents\CivicCast Brief\desk.db'),
    [string]$Python = 'C:\dev\civiccast-brief\.venv\Scripts\python.exe',
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# robocopy ends with a code above 0 when all went well. Windows PowerShell 5.1 has no such
# setting and only gains a variable that nothing reads.
$PSNativeCommandUseErrorActionPreference = $false

$KeepDaily  = 30          # newest dated folders to keep
$MonthlyMax = 366         # keep one folder per month if younger than this

$stamp    = Get-Date
$runDate  = $stamp.ToString('yyyy-MM-dd')
$dailyDir = Join-Path $Dest 'daily'
$runDir   = Join-Path $dailyDir $runDate
# A run is made here and becomes $runDir when it is whole, so the day's good copy is never
# removed for one that may fail. Neither name is a date, so nothing takes them for a backup.
$partDir  = Join-Path $dailyDir ".partial-$runDate"
$oldDir   = Join-Path $dailyDir ".old-$runDate"
$incompleteName = 'INCOMPLETE.txt'
$logFile  = Join-Path $Dest 'backup.log'
$lastFile = Join-Path $Dest 'last-result.txt'

# Collect log lines in memory, write once at the end.
$log = [System.Collections.Generic.List[string]]::new()
function Write-Log([string]$msg) {
    $log.Add($msg)
    Write-Host $msg
}

# Decide which dated folder names in a daily folder to keep.
#   - the newest $KeepDaily dated folders
#   - for each calendar month (year + month), the OLDEST dated folder of that
#     month, if it is less than $MonthlyMax days old.
#   - INCOMPLETE copies take no place in either. One is kept while it is newer than the oldest of
#     the newest $KeepDaily.
# The backup only runs when the PC is on and the user is logged in, so a
# "Day -eq 1" rule would keep no monthly copy in a month with no run on the 1st.
# Both the -DryRun preview and the real run use this one function.
function Get-RetentionKeep([string]$dir, [datetime]$now) {
    $dated = @(Get-ChildItem -LiteralPath $dir -Directory |
               Where-Object { $_.Name -match '^\d{4}-\d{2}-\d{2}$' })
    $parsed = foreach ($d in $dated) {
        $dt = [datetime]::MinValue
        if ([datetime]::TryParseExact($d.Name, 'yyyy-MM-dd',
                [System.Globalization.CultureInfo]::InvariantCulture,
                [System.Globalization.DateTimeStyles]::None, [ref]$dt)) {
            $whole = -not (Test-Path -LiteralPath (Join-Path $d.FullName $incompleteName))
            [pscustomobject]@{ Name = $d.Name; Date = $dt; Whole = $whole }
        }
    }
    $sorted = @($parsed | Sort-Object Date -Descending)
    $keep = [System.Collections.Generic.HashSet[string]]::new()
    $whole = @($sorted | Where-Object { $_.Whole })
    $daily = @($whole | Select-Object -First $KeepDaily)
    foreach ($p in $daily) { [void]$keep.Add($p.Name) }
    foreach ($p in $sorted) {
        if (-not $p.Whole -and ($daily.Count -lt $KeepDaily -or $p.Date -gt $daily[-1].Date)) { [void]$keep.Add($p.Name) }
    }
    $monthly = $whole |
        Group-Object { '{0}-{1:D2}' -f $_.Date.Year, $_.Date.Month } |
        ForEach-Object { $_.Group | Sort-Object Date | Select-Object -First 1 }
    foreach ($p in $monthly) {
        if (($now.Date - $p.Date).Days -lt $MonthlyMax) { [void]$keep.Add($p.Name) }
    }
    return [pscustomobject]@{ Sorted = $sorted; Keep = $keep }
}

function Get-FolderMb([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return 0.0 }
    # Measure-Object has no Sum at all when it is given no file.
    $files = @(Get-ChildItem -LiteralPath $path -Recurse -File -ErrorAction SilentlyContinue)
    if ($files.Count -eq 0) { return 0.0 }
    $bytes = ($files | Measure-Object -Property Length -Sum).Sum
    return [math]::Round($bytes / 1MB, 2)
}

# robocopy returns 0-7 for success. Return the code without treating it as an error.
function Invoke-Robocopy([string]$src, [string]$dst, [string[]]$extra) {
    & robocopy $src $dst /E /XF *.wav desk*.db desk*.db-wal desk*.db-shm desk*.db-journal `
        /R:2 /W:5 /NP /NFL /NDL @extra | Out-Null
    return $LASTEXITCODE
}

# Run the venv python and return its exit code.
function Invoke-Python([string]$code, [string[]]$pyArgs) {
    & $Python -I -c $code @pyArgs
    return $LASTEXITCODE
}

# Copy one SQLite database safely with the SQLite backup API.
# A zero-byte file is copied as-is.
function Copy-SqliteDb([string]$srcFile, [string]$dstFile) {
    if ((Get-Item -LiteralPath $srcFile).Length -eq 0) {
        Copy-Item -LiteralPath $srcFile -Destination $dstFile -Force
        return
    }
    # File URI needs forward slashes on Windows.
    $uriSrc = $srcFile.Replace('\', '/')
    # If the app has the database open in WAL mode its sidecar files exist.
    # Read normally then (the app is already using them). Otherwise read with
    # immutable=1 so SQLite never creates anything in the source folder.
    $live = (Test-Path -LiteralPath "$srcFile-wal") -or (Test-Path -LiteralPath "$srcFile-shm")
    $uri = if ($live) { "file:${uriSrc}?mode=ro" } else { "file:${uriSrc}?mode=ro&immutable=1" }
    $code = "import sqlite3,sys`ntry:`n s=sqlite3.connect(sys.argv[2], uri=True); d=sqlite3.connect(sys.argv[1]); s.backup(d); d.close(); s.close()`nexcept Exception as e:`n sys.stderr.write(str(e)+chr(10)); sys.exit(1)"
    $rc = Invoke-Python $code @($dstFile, $uri)
    if ($rc -ne 0) { throw "sqlite backup failed for $srcFile (exit $rc)" }
}

# Integrity check the copy. Returns $true when the result is "ok".
# The copy is not being written, so immutable=1 is safe and creates no sidecars.
function Test-SqliteIntegrity([string]$file) {
    if ((Get-Item -LiteralPath $file).Length -eq 0) { return $true }  # empty db is valid
    $uri = "file:" + $file.Replace('\', '/') + '?mode=ro&immutable=1'
    # The error is printed as output: 5.1 turns a program's redirected error text into an exception.
    $code = "import sqlite3,sys`ntry:`n c=sqlite3.connect(sys.argv[1], uri=True); print(c.execute('PRAGMA integrity_check').fetchone()[0])`nexcept Exception as e:`n print(e); sys.exit(1)"
    $out = & $Python -I -c $code $uri
    return (($LASTEXITCODE -eq 0) -and (($out | Out-String).Trim() -eq 'ok'))
}

# The folders the desk takes for cities: weekly-<city>, and <city>\city for one added on the desk.
function Get-CityFolders([string]$root) {
    Get-ChildItem -LiteralPath $root -Directory | Where-Object {
        $_.Name -like 'weekly-*' -or (Test-Path -LiteralPath (Join-Path $_.FullName 'city') -PathType Container)
    } | Sort-Object Name
}

# Remove what a stopped run left. If it stopped during the swap, its set-aside copy is the good one.
function Clear-Leftovers {
    foreach ($old in @(Get-ChildItem -LiteralPath $dailyDir -Directory -Force -Filter '.old-*')) {
        $day = Join-Path $dailyDir $old.Name.Substring('.old-'.Length)
        if (Test-Path -LiteralPath $day) { Remove-Item -LiteralPath $old.FullName -Recurse -Force }
        else { Move-Item -LiteralPath $old.FullName -Destination $day }
    }
    Get-ChildItem -LiteralPath $dailyDir -Directory -Force -Filter '.partial-*' |
        Remove-Item -Recurse -Force
}

# Put the new copy in the day's place, and the old one back if that does not work.
function Move-IntoPlace {
    $replaces = Test-Path -LiteralPath $runDir
    if ($replaces) { Move-Item -LiteralPath $runDir -Destination $oldDir }
    try { Move-Item -LiteralPath $partDir -Destination $runDir }
    catch {
        if ($replaces) { Move-Item -LiteralPath $oldDir -Destination $runDir }
        throw
    }
    if ($replaces) { Remove-Item -LiteralPath $oldDir -Recurse -Force -ErrorAction SilentlyContinue }
}

# ---------------------------------------------------------------- start

# One backup at a time, from here to the end: two would clear and swap each other's copies.
# Windows lets go of the open file when the process ends, however it ends, so the file that a
# dead run leaves blocks nobody.
if (-not $DryRun) {
    New-Item -ItemType Directory -Force -Path $Dest | Out-Null
    $lockFile = Join-Path $Dest '.backup.lock'
    try { $lock = [System.IO.File]::Open($lockFile, 'OpenOrCreate', 'ReadWrite', 'None') }
    catch [System.IO.IOException] {
        # The running backup writes the result; this one touches nothing.
        Write-Host "another backup is running; this one did nothing ($lockFile is in use)"
        exit 1
    }
}

Write-Log ("=== Backup start {0} ===" -f $stamp.ToString('yyyy-MM-dd HH:mm'))

if (-not (Test-Path -LiteralPath $Source -PathType Container)) {
    $msg = "Source folder not found: $Source"
    Write-Log "FAIL $msg"
    if (-not $DryRun) {
        New-Item -ItemType Directory -Force -Path $Dest | Out-Null
        Set-Content -LiteralPath $lastFile -Value ("FAIL {0} {1}" -f $stamp.ToString('yyyy-MM-dd HH:mm'), $msg) -ErrorAction SilentlyContinue
        Add-Content -LiteralPath $logFile  -Value $log -ErrorAction SilentlyContinue
    }
    exit 1
}

$cities = @(Get-CityFolders $Source)
$publishScript = Join-Path $Source 'publish-city.ps1'

if ($DryRun) {
    Write-Host "DRY RUN - nothing will change"
    Write-Host "Source : $Source"
    Write-Host "Dest   : $Dest"
    Write-Host "Run dir: $runDir"
    Write-Host "Cities : $($cities.Count)"
    foreach ($c in $cities) {
        Write-Host "  would robocopy $($c.FullName) -> $(Join-Path $runDir $c.Name)"
        $dbs = @(Get-ChildItem -LiteralPath $c.FullName -File -Filter 'desk*.db')
        foreach ($db in $dbs) {
            Write-Host "  would sqlite-backup $($db.Name) ($([math]::Round($db.Length/1MB,2)) MB)"
        }
    }
    Write-Host "  would sqlite-backup the desk accounts $AccountsDb"
    if (Test-Path -LiteralPath $publishScript) {
        Write-Host "  would copy publish-city.ps1"
    }
    Write-Host "  would then put the new copy in place as $runDir"

    # Show what retention would delete (based on what is on disk today).
    if (Test-Path -LiteralPath $dailyDir) {
        $retention = Get-RetentionKeep $dailyDir $stamp
        $sorted = @($retention.Sorted)
        $keep = $retention.Keep
        $wouldDelete = @($sorted | Where-Object { -not $keep.Contains($_.Name) })
        Write-Host ("  retention would delete {0} folder(s): {1}" -f $wouldDelete.Count,
                    (($wouldDelete | ForEach-Object Name) -join ', '))
    }
    Write-Host "DRY RUN complete - no changes made"
    exit 0
}

# ---------------------------------------------------------------- run

# Whatever goes wrong, last night's OK must not stay as the last result.
trap {
    $line = "FAIL {0} {1}" -f (Get-Date).ToString('yyyy-MM-dd HH:mm'), ($_.Exception.Message -replace '\s+', ' ')
    Write-Host $line
    if (-not $DryRun) { Set-Content -LiteralPath $lastFile -Value $line -ErrorAction SilentlyContinue }
    exit 1
}

try {
    New-Item -ItemType Directory -Force -Path $dailyDir | Out-Null
    Clear-Leftovers
    New-Item -ItemType Directory -Force -Path $partDir | Out-Null
}
catch {
    $reason = "cannot prepare $partDir : $($_.Exception.Message)"
    Write-Log "FAIL $reason"
    Set-Content -LiteralPath $lastFile -Value ("FAIL {0} {1}" -f $stamp.ToString('yyyy-MM-dd HH:mm'), $reason) -ErrorAction SilentlyContinue
    Add-Content -LiteralPath $logFile  -Value $log -ErrorAction SilentlyContinue
    exit 1
}

$failed = [System.Collections.Generic.List[string]]::new()

if ($cities.Count -eq 0) {
    $failed.Add("no city folders in $Source")
    Write-Log "FAIL no city folders in $Source"
}

foreach ($city in $cities) {
    $dstCity = Join-Path $partDir $city.Name
    try {
        $rc = Invoke-Robocopy $city.FullName $dstCity @()
        if ($rc -ge 8) { throw "robocopy exit $rc" }

        # SQLite databases copied safely with the backup API.
        $dbs = @(Get-ChildItem -LiteralPath $city.FullName -File -Filter 'desk*.db')
        foreach ($db in $dbs) {
            $dstDb = Join-Path $dstCity $db.Name
            Copy-SqliteDb $db.FullName $dstDb
            if (-not (Test-SqliteIntegrity $dstDb)) {
                throw "integrity_check failed on $($db.Name)"
            }
        }

        $mb = Get-FolderMb $dstCity
        Write-Log ("{0} OK {1} MB" -f $city.Name, $mb)
    }
    catch {
        $failed.Add($city.Name)
        Write-Log ("{0} FAIL {1}" -f $city.Name, $_.Exception.Message)
    }
}

try {
    if (-not (Test-Path -LiteralPath $AccountsDb -PathType Leaf)) { throw "not found: $AccountsDb" }
    $accountsDir = Join-Path $partDir 'accounts'
    New-Item -ItemType Directory -Force -Path $accountsDir | Out-Null
    $dstAccounts = Join-Path $accountsDir (Split-Path -Leaf $AccountsDb)
    Copy-SqliteDb $AccountsDb $dstAccounts
    if (-not (Test-SqliteIntegrity $dstAccounts)) { throw 'integrity_check failed' }
    Write-Log 'desk accounts OK'
}
catch {
    $failed.Add('desk accounts')
    Write-Log ("desk accounts FAIL {0}" -f $_.Exception.Message)
}

# publish-city.ps1 sits at the source root, not inside a city folder.
if (Test-Path -LiteralPath $publishScript -PathType Leaf) {
    try {
        Copy-Item -LiteralPath $publishScript -Destination (Join-Path $partDir 'publish-city.ps1') -Force
    }
    catch {
        $failed.Add('publish-city.ps1')
        Write-Log ("publish-city.ps1 FAIL {0}" -f $_.Exception.Message)
    }
}

$totalMb = Get-FolderMb $partDir
Write-Log ("TOTAL {0} MB" -f $totalMb)

# ---------------------------------------------------------------- put in place

try {
    if ($failed.Count -gt 0) {
        Set-Content -LiteralPath (Join-Path $partDir $incompleteName) -Value ("Failed: " + ($failed -join ', '))
    }
    $haveGood = (Test-Path -LiteralPath $runDir) -and
        -not (Test-Path -LiteralPath (Join-Path $runDir $incompleteName))
    if ($failed.Count -gt 0 -and $haveGood) {
        Write-Log "Kept the earlier good copy of $runDate; removed this failed one"
        Remove-Item -LiteralPath $partDir -Recurse -Force
    }
    else { Move-IntoPlace }
}
catch {
    $failed.Add("could not put the copy in place as $runDir")
    Write-Log ("FAIL could not put the copy in place as {0}: {1}" -f $runDir, $_.Exception.Message)
}

# ---------------------------------------------------------------- retention

$deleted = @()
if ($failed.Count -eq 0) {
    $retention = Get-RetentionKeep $dailyDir $stamp
    $sorted = @($retention.Sorted)
    $keep = $retention.Keep
    foreach ($p in $sorted) {
        if ($keep.Contains($p.Name)) { continue }
        $fullName = Join-Path $dailyDir $p.Name
        # Only exact date-named folders, only under daily\.
        if (-not (Test-Path -LiteralPath $fullName -PathType Container)) { continue }
        try {
            Remove-Item -LiteralPath $fullName -Recurse -Force
            $deleted += $p.Name
        }
        catch {
            Write-Log ("Retention FAIL deleting {0}: {1}" -f $p.Name, $_.Exception.Message)
        }
    }
}
else {
    Write-Log "Retention skipped because the run failed"
}

if ($deleted.Count -gt 0) {
    Write-Log ("Retention deleted: {0}" -f ($deleted -join ', '))
}
else {
    Write-Log "Retention deleted: none"
}

# ---------------------------------------------------------------- finish

$finish = Get-Date
$overall = if ($failed.Count -eq 0) { 'OK' } else { 'FAIL' }
Write-Log ("=== Backup finish {0} : {1} ===" -f $finish.ToString('yyyy-MM-dd HH:mm'), $overall)

Add-Content -LiteralPath $logFile -Value $log

if ($overall -eq 'OK') {
    $line = "OK {0} {1}" -f $finish.ToString('yyyy-MM-dd HH:mm'), $totalMb
}
else {
    $line = "FAIL {0} {1}" -f $finish.ToString('yyyy-MM-dd HH:mm'), ($failed -join ', ')
}
Set-Content -LiteralPath $lastFile -Value $line

$lock.Dispose()
if ($overall -eq 'OK') { exit 0 } else { exit 1 }
