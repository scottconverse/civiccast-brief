# Registers the CivicCast Brief status dashboard for the signed-in Windows user.
# Run from an ordinary PowerShell window (no administrator rights needed):
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\ops\register-status-task.ps1
# The dashboard server runs with pythonw.exe (no console). A second logon task opens
# the page in an Edge app window once the server has had time to start.

[CmdletBinding()]
param(
    # Default set below: Windows PowerShell 5.1 leaves $PSScriptRoot empty inside param().
    [string]$Repo = '',
    [string]$Scratch = 'C:\dev\civiccast-brief-scratch',
    [string]$Backups = 'F:\CivicCast-Brief-backups',
    [int]$Port = 8770,
    [string]$BindHost = '127.0.0.1'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($Port -lt 1 -or $Port -gt 65535) { throw 'Port must be between 1 and 65535.' }

if (-not $Repo) { $Repo = Split-Path -Parent $PSScriptRoot }
$Repo = (Resolve-Path -LiteralPath $Repo).Path
$pythonw = Join-Path $Repo '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
    throw "pythonw.exe not found at $pythonw. Run 'uv sync' in $Repo first."
}

$edgeCandidates = @()
$x86 = [Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
$programFiles = [Environment]::GetEnvironmentVariable('ProgramFiles')
$localAppData = [Environment]::GetEnvironmentVariable('LOCALAPPDATA')
if ($x86) {
    $edgeCandidates += (Join-Path $x86 'Microsoft\Edge\Application\msedge.exe')
}
if ($programFiles) {
    $edgeCandidates += (Join-Path $programFiles 'Microsoft\Edge\Application\msedge.exe')
}
if ($localAppData) {
    $edgeCandidates += (Join-Path $localAppData 'Microsoft\Edge\Application\msedge.exe')
}
$edge = $edgeCandidates |
    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
    Select-Object -First 1
if (-not $edge) {
    throw 'Microsoft Edge (msedge.exe) was not found in the usual install locations.'
}

$serverTaskName = 'CivicCast Brief status'
$pageTaskName = 'CivicCast Brief status page'
# The signed-in identity from Windows itself: $env:USERDOMAIN can read WORKGROUP (an SSH
# session, for one), and Task Scheduler cannot map WORKGROUP\<user> to an account.
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

$serverArgs = '-m civiccast_brief status --port {0} --host {1} --scratch "{2}" --backups "{3}"' -f `
    $Port, $BindHost, $Scratch, $Backups

$pageHost = $BindHost
if ($pageHost -eq '0.0.0.0' -or $pageHost -eq '::') { $pageHost = '127.0.0.1' }
if ($pageHost -eq '::1') { $pageHost = '[::1]' }
$pageUrl = 'http://{0}:{1}' -f $pageHost, $Port

$serverAction = New-ScheduledTaskAction -Execute $pythonw -Argument $serverArgs -WorkingDirectory $Repo
$pageAction = New-ScheduledTaskAction -Execute $edge -Argument ('--app=' + $pageUrl)

$logon = New-ScheduledTaskTrigger -AtLogOn -User $me
$pageLogon = New-ScheduledTaskTrigger -AtLogOn -User $me
$pageLogon.Delay = 'PT8S'

$serverSettings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 10 `
    -RestartInterval (New-TimeSpan -Minutes 1)

$pageSettings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries

$principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $serverTaskName -Action $serverAction -Trigger $logon `
    -Settings $serverSettings -Principal $principal -Force | Out-Null
Register-ScheduledTask -TaskName $pageTaskName -Action $pageAction -Trigger $pageLogon `
    -Settings $pageSettings -Principal $principal -Force | Out-Null

Write-Output "Registered '$serverTaskName' at logon with $pythonw."
Write-Output "Registered '$pageTaskName' at logon to open $pageUrl in Edge (app window)."
Write-Output 'Nothing was started. To start the dashboard now:'
Write-Output "  Start-ScheduledTask -TaskName '$serverTaskName'"
