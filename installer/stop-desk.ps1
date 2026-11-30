# Stops the editor desk by the processes that run it, so the uninstaller can delete app\.
#
# The desk is started by app\.venv\Scripts\python.exe, but that file is a launcher: the real
# Python is its CHILD and runs from another folder. Stopping the launcher alone leaves the real
# process alive and the app folder open. So this script finds every process whose program lives
# under <AppDir>\.venv\, takes them and all their descendants, and stops them by PID.
#
# It never stops by name, port or command line; it never stops itself or its own ancestors; and
# it only counts a child when the child was created at or after its parent, because Windows
# reuses PIDs and an old process can look like the parent of a new one.
#
# Prints what it stopped. Exits 0 when nothing is left, 1 otherwise.
# Runs on Windows PowerShell 5.1 and PowerShell 7.

[CmdletBinding()]
param(
    # The installed app folder, whose .venv holds the desk's processes.
    [Parameter(Mandatory = $true)]
    [string]$AppDir
)

$ErrorActionPreference = 'Stop'

# Every backslash path with .venv and a trailing backslash: a sibling folder named .venv2 or a
# file called .venv cannot match, and the comparison is case-insensitive.
$appFull = [System.IO.Path]::GetFullPath($AppDir).TrimEnd('\')
$venvRoot = $appFull + '\.venv\'

function Get-ProcessTable {
    Get-CimInstance -ClassName Win32_Process -ErrorAction Stop |
        Select-Object ProcessId, ParentProcessId, ExecutablePath, CreationDate
}

function Get-AncestorIds($table) {
    # This process and every parent above it, so it can never stop itself or what started it.
    $ids = @{}
    $pid_ = $PID
    $seen = @{}
    while ($pid_ -and -not $seen.ContainsKey($pid_)) {
        $seen[$pid_] = $true
        $ids[$pid_] = $true
        $row = $table | Where-Object { $_.ProcessId -eq $pid_ } | Select-Object -First 1
        if (-not $row) { break }
        $pid_ = [int]$row.ParentProcessId
    }
    return $ids
}

$table = @(Get-ProcessTable)
$byId = @{}
foreach ($p in $table) { $byId[[int]$p.ProcessId] = $p }

# The processes whose program lives under <AppDir>\.venv\.
$targets = @{}
foreach ($p in $table) {
    $exe = $p.ExecutablePath
    if ([string]::IsNullOrEmpty($exe)) { continue }
    if ($exe.StartsWith($venvRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        $targets[[int]$p.ProcessId] = $p
    }
}

# Add every descendant, but only when the child was created at or after its parent.
$added = $true
while ($added) {
    $added = $false
    foreach ($p in $table) {
        $childId = [int]$p.ProcessId
        $parentId = [int]$p.ParentProcessId
        if ($targets.ContainsKey($childId)) { continue }
        if (-not $targets.ContainsKey($parentId)) { continue }
        $parent = $byId[$parentId]
        if (-not $parent) { continue }
        if ($p.CreationDate -lt $parent.CreationDate) { continue }
        $targets[$childId] = $p
        $added = $true
    }
}

# Never this script or anything that started it.
$ancestors = Get-AncestorIds $table
foreach ($a in $ancestors.Keys) { $targets.Remove($a) }

if ($targets.Count -eq 0) {
    Write-Output 'stop-desk: nothing from the app .venv is running'
    exit 0
}

foreach ($p in $targets.Values) {
    $exe = if ($p.ExecutablePath) { $p.ExecutablePath } else { '(no path)' }
    Write-Output "stop-desk: stopping PID $($p.ProcessId) $exe"
}

$ids = @($targets.Keys)
foreach ($id in $ids) {
    try { Stop-Process -Id $id -Force -ErrorAction Stop } catch { }
}

# Wait up to 10 seconds for them to end.
$deadline = (Get-Date).AddSeconds(10)
while ((Get-Date) -lt $deadline) {
    $alive = @(Get-Process -Id $ids -ErrorAction SilentlyContinue)
    if ($alive.Count -eq 0) { break }
    Start-Sleep -Milliseconds 250
}

# Anything still running from the app .venv, old or newly seen, is a failure.
$left = @(Get-ProcessTable | Where-Object {
    $_.ExecutablePath -and
    $_.ExecutablePath.StartsWith($venvRoot, [System.StringComparison]::OrdinalIgnoreCase) -and
    -not $ancestors.ContainsKey([int]$_.ProcessId)
})

if ($left.Count -gt 0) {
    foreach ($p in $left) { Write-Output "stop-desk: still running: PID $($p.ProcessId) $($p.ExecutablePath)" }
    exit 1
}

Write-Output 'stop-desk: the desk is stopped'
exit 0
