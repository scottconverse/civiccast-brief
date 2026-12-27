# CivicCast Brief: check the live cities, then rebuild and deploy the home page when it changed.
# Usage: pwsh -File live-check.ps1 -Cities C:\dev\civiccast-brief-scratch\live-check-cities.json `
#            -Out C:\dev\civiccast-brief-scratch\home
#
# 1. Runs `python -m civiccast_brief.site live-check` (read only) and writes its output to a log
#    under <Out>\..\logs.
# 2. When a city has a problem, shows ONE Windows notification (a WinRT toast through Windows
#    PowerShell 5.1, with no window; a balloon tip if the toast fails). The full text is in the log.
# 3. Builds the home page with --count-live into a new folder, compares index.html with the last
#    deployed copy in -Out, and deploys to Pages (civiccast-brief-home) only when it differs.
#    A failed deploy also shows a notification. -NoDeploy skips wrangler and says what it would
#    deploy.
#
# The scheduled task starts this through `conhost.exe --headless pwsh ...`, so nothing here may
# open a console window. PowerShell variable names are not case-sensitive: the parameters are
# -Cities, -Out, -Repo and -NoDeploy, and no other variable here shares one of those names.
param(
    [Parameter(Mandatory)][string]$Cities,
    [Parameter(Mandatory)][string]$Out,
    [string]$Repo = 'C:\dev\civiccast-brief',
    [switch]$NoDeploy
)

$ErrorActionPreference = 'Continue'

$Python = Join-Path $Repo '.venv\Scripts\python.exe'
$Project = 'civiccast-brief-home'
$env:PYTHONPATH = Join-Path $Repo 'src'
$env:PYTHONIOENCODING = 'utf-8'

$OutFull = [System.IO.Path]::GetFullPath($Out)
$HomeParent = Split-Path -Parent $OutFull
$LogDir = Join-Path $HomeParent 'logs'
New-Item -ItemType Directory -Force $LogDir | Out-Null
$Stamp = Get-Date -Format 'yyyy-MM-dd_HHmm'
$LogFile = Join-Path $LogDir "live-check-$Stamp.log"
function Say([string]$Text) {
    $line = "$(Get-Date -Format 's') $Text"
    Add-Content -Path $LogFile -Value $line -Encoding utf8
    Write-Output $line
}

function Show-Notification([string]$Title, [string]$Text) {
    # A WinRT toast needs Windows PowerShell 5.1. It is started with no window at all.
    $titleXml = [System.Security.SecurityElement]::Escape($Title)
    $textXml = [System.Security.SecurityElement]::Escape($Text)
    $inner = @"
`$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
`$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
`$xml.LoadXml('<toast><visual><binding template="ToastGeneric"><text>$titleXml</text><text>$textXml</text></binding></visual></toast>')
`$toast = [Windows.UI.Notifications.ToastNotification]::new(`$xml)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('CivicCast Brief').Show(`$toast)
"@
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($inner))
    try {
        $start = New-Object System.Diagnostics.ProcessStartInfo
        $start.FileName = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $start.Arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand $encoded"
        $start.UseShellExecute = $false
        $start.CreateNoWindow = $true
        $process = [System.Diagnostics.Process]::Start($start)
        $process.WaitForExit()
        if ($process.ExitCode -ne 0) { throw "toast exit code $($process.ExitCode)" }
        return
    } catch {
        Say "toast failed ($($_.Exception.Message)); using a balloon tip"
    }
    # Older Windows: a balloon tip from a tray icon. No window is shown.
    try {
        Add-Type -AssemblyName System.Windows.Forms
        Add-Type -AssemblyName System.Drawing
        $tray = New-Object System.Windows.Forms.NotifyIcon
        $tray.Icon = [System.Drawing.SystemIcons]::Information
        $tray.BalloonTipTitle = $Title
        $tray.BalloonTipText = $Text
        $tray.Visible = $true
        $tray.ShowBalloonTip(10000)
        Start-Sleep -Seconds 6
        $tray.Dispose()
    } catch {
        Say "the balloon tip also failed: $($_.Exception.Message)"
    }
}

# 1. The read-only check.
Say "live check started"
$checkLines = @(& $Python -m civiccast_brief.site live-check --cities $Cities *>&1 | ForEach-Object { "$_" })
$checkCode = $LASTEXITCODE
foreach ($line in $checkLines) { Say $line }
Say "live check exit code $checkCode"

if ($checkCode -ne 0) {
    $problemLines = @($checkLines | Where-Object { $_ -notmatch ': OK$' -and $_ -notmatch '; skipped$' })
    $firstCity = $null
    foreach ($line in $problemLines) {
        if ($line -match '^(?<name>[^:]+):') { $firstCity = $Matches['name']; break }
    }
    if ($problemLines.Count -eq 0) {
        $noticeTitle = 'CivicCast Brief: the live check failed'
        $noticeText = "The live check exited with code $checkCode. See $LogFile."
    } elseif ($problemLines.Count -eq 1 -and $firstCity) {
        $noticeTitle = "CivicCast Brief: $firstCity did not reach the site"
        $noticeText = $problemLines[0]
    } else {
        $howMany = @($problemLines | ForEach-Object { if ($_ -match '^(?<name>[^:]+):') { $Matches['name'] } } | Select-Object -Unique).Count
        $noticeTitle = "CivicCast Brief: $howMany cities did not reach the site"
        $noticeText = $problemLines -join "`n"
    }
    Show-Notification $noticeTitle $noticeText
}

# 2. Build the home page into a new folder. Its notes are counted from the live sitemaps.
$BuildDir = Join-Path $HomeParent "home-build-$Stamp"
if (Test-Path $BuildDir) { Remove-Item -Recurse -Force $BuildDir }
Say "building the home page into $BuildDir"
$buildLines = @(& $Python -m civiccast_brief.site home --out $BuildDir --count-live *>&1 | ForEach-Object { "$_" })
$buildCode = $LASTEXITCODE
foreach ($line in $buildLines) { Say $line }
if ($buildCode -ne 0) {
    Say "home build failed; nothing deployed"
    Show-Notification 'CivicCast Brief: the home page did not build' "The home page build exited with code $buildCode. See $LogFile."
    exit 1
}

$FreshIndex = Join-Path $BuildDir 'index.html'
$DeployedIndex = Join-Path $OutFull 'index.html'
$changed = $true
if ((Test-Path $FreshIndex) -and (Test-Path $DeployedIndex)) {
    $freshHash = (Get-FileHash $FreshIndex -Algorithm SHA256).Hash
    $deployedHash = (Get-FileHash $DeployedIndex -Algorithm SHA256).Hash
    $changed = $freshHash -ne $deployedHash
}

if (-not $changed) {
    Say "the home page is unchanged; nothing deployed"
    Remove-Item -Recurse -Force $BuildDir
    exit 0
}

if ($NoDeploy) {
    Say "would deploy $BuildDir to Pages project $Project (wrangler skipped by -NoDeploy)"
    exit 0
}

# 3. Deploy the new build, with the same token and account handling as publish-city.ps1.
Set-Location (Join-Path $Repo 'worker\signup')
# A Cloudflare API token saved in Credential Manager (target CivicCastBrief/cloudflare-deploy)
# signs wrangler in. Without one, wrangler uses its own sign-in. Never printed or logged.
$token = & $Python -c "import sys; from civiccast_brief.record.credentials import read_windows_credential as r; sys.stdout.write(r('CivicCastBrief/cloudflare-deploy') or '')"
if ($token) { $env:CLOUDFLARE_API_TOKEN = $token; Say "using the saved Cloudflare deploy token" }
# The token is an account token, so wrangler is told the account and does not need to list accounts.
$savedAccount = [Environment]::GetEnvironmentVariable('CIVICCAST_CF_ACCOUNT_ID', 'User')
if ($savedAccount) { $env:CLOUDFLARE_ACCOUNT_ID = $savedAccount }  # unset must not clear one already set
Remove-Variable token
$deployLines = @(& npx.cmd wrangler pages deploy $BuildDir --project-name $Project --branch main --commit-dirty=true 2>&1 | ForEach-Object { "$_" })
$deployCode = $LASTEXITCODE
foreach ($line in $deployLines) { Say $line }
Say "deploy exit code $deployCode"
if ($deployCode -ne 0) {
    Show-Notification 'CivicCast Brief: the home page did not deploy' "The home page deploy exited with code $deployCode. See $LogFile."
    exit 1
}

# The build is now the last deployed copy. Keep it in -Out for the next comparison.
if (Test-Path $OutFull) { Get-ChildItem $OutFull -Force | Remove-Item -Recurse -Force }
else { New-Item -ItemType Directory -Force $OutFull | Out-Null }
Copy-Item (Join-Path $BuildDir '*') $OutFull -Recurse -Force
Remove-Item -Recurse -Force $BuildDir
Say "deployed the home page and updated $OutFull"
exit 0
