# Re-points the existing CivicCast Brief desk logon task at this repo's multi-city hub.
# Run from an ordinary PowerShell window (no administrator rights needed):
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\ops\register-desk-hub.ps1
# The hub runs with pythonw.exe (no console window). The task's action is changed and its
# signed-in principal set; its logon trigger and other settings stay as they are, and the task
# is restarted.

[CmdletBinding()]
param(
    # Default set below: Windows PowerShell 5.1 leaves $PSScriptRoot empty inside param().
    [string]$Repo = '',
    [string]$Cities = 'C:\dev\civiccast-brief-scratch',
    [string]$AccountsDb = '',
    [int]$Port = 8765
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($Port -lt 1 -or $Port -gt 65535) { throw 'Port must be between 1 and 65535.' }

if (-not $Repo) { $Repo = Split-Path -Parent $PSScriptRoot }
$Repo = (Resolve-Path -LiteralPath $Repo).Path
if (-not $AccountsDb) {
    $AccountsDb = Join-Path $env:USERPROFILE 'Documents\CivicCast Brief\desk.db'
}

$pythonw = Join-Path $Repo '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
    throw "pythonw.exe not found at $pythonw. Run 'uv sync' in $Repo first."
}

$taskName = 'CivicCast Brief desk'
# The signed-in identity from Windows itself: $env:USERDOMAIN can read WORKGROUP (an SSH
# session, for one), and Task Scheduler cannot map WORKGROUP\<user> to an account.
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($null -eq $task) {
    throw "Scheduled task '$taskName' was not found. Nothing was changed."
}

$oldActions = @($task.Actions)
if ($oldActions.Count -eq 0) {
    Write-Output 'Old action: (none)'
}
foreach ($old in $oldActions) {
    Write-Output ('Old action: {0} {1}' -f $old.Execute, $old.Arguments)
    if ($old.WorkingDirectory) {
        Write-Output ('Old working directory: {0}' -f $old.WorkingDirectory)
    }
}

$deskArgs = '-m civiccast_brief.review serve --cities "{0}" --db "{1}" --port {2}' -f `
    $Cities, $AccountsDb, $Port
$action = New-ScheduledTaskAction -Execute $pythonw -Argument $deskArgs -WorkingDirectory $Repo
$principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited

Set-ScheduledTask -TaskName $taskName -Action $action -Principal $principal | Out-Null
Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
$deadline = (Get-Date).AddSeconds(15)
while (
    [string]((Get-ScheduledTask -TaskName $taskName).State) -eq 'Running' -and
    (Get-Date) -lt $deadline
) {
    Start-Sleep -Milliseconds 500
}
Start-ScheduledTask -TaskName $taskName

Write-Output "Re-pointed '$taskName' to $pythonw."
Write-Output "  $deskArgs"
Write-Output "Restarted '$taskName'."
