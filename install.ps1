# Install CivicCast Brief on a Windows machine, in one step.
#
# From a copy of the code:   double-click install.cmd, or run  powershell -ExecutionPolicy Bypass -File install.ps1
# With no copy yet:          powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/scottconverse/civiccast-brief/main/install.ps1 | iex"
#
# What it does, in order:
#   1. Gets the code (when run without a copy) into %LOCALAPPDATA%\CivicCastBrief\app.
#   2. Installs uv when it is missing (one fixed version, checked against its SHA-256), for this user only.
#   3. Installs the Python packages with uv; uv brings Python 3.12 itself when the machine has none.
#   4. Installs ffmpeg when it is missing (winget when there is one, else the gyan.dev build,
#      checked against its published SHA-256), for this user only.
#   5. Installs yt-dlp into CivicCast Brief's own folder (python -m civiccast_brief tools).
#   6. Checks for Chrome and for Ollama with the writer model, and says what is missing.
#   7. Writes desk.cmd, which starts the editor desk. Setting up a city happens in the desk
#      (Sources > Find a city's sources) or with  python -m civiccast_brief city find.
#
# TownRecord and the speech code are part of CivicCast Brief; nothing else is installed for them.
# The voice engine runs on the GPU machine and is not set up here.
# Nothing needs administrator rights. Runs on Windows PowerShell 5.1 and PowerShell 7.

[CmdletBinding()]
param(
    # Where the code goes when the script is run without a copy of it.
    [string]$AppDir = (Join-Path $env:LOCALAPPDATA 'CivicCastBrief\app'),
    # The branch or tag to download when there is no copy.
    [string]$Ref = 'main',
    # A public YouTube meeting video with captions. A new yt-dlp is kept only when it reads these captions.
    [string]$TestVideo = 'https://www.youtube.com/watch?v=Fcdk3MPz8Ic',
    # Also install speaker diarization (large: PyTorch and pyannote).
    [switch]$Diarize,
    # Print the steps and change nothing.
    [switch]$PlanOnly
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest is many times slower with the progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$Repo = 'scottconverse/civiccast-brief'
$WriterModel = 'deepseek-v4.1-flash:1214-cloud'
# A new uv version needs its own checksum, from the .sha256 file beside the zip.
$UvZip = 'https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-pc-windows-msvc.zip'
$UvSha256 = '4599e5fcab7f4eb1c1524c2ead0a95f825971b5d32015cdc22477193b4b7e27f'
$FfmpegZip = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'
$ToolsDir = Join-Path $env:LOCALAPPDATA 'CivicCastBrief'
$script:Missing = @()

function Step([string]$text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Ok([string]$text) { Write-Host "   ok: $text" -ForegroundColor Green }
function Note([string]$text) { Write-Host "   $text" }
function Warn([string]$text) { Write-Host "   missing: $text" -ForegroundColor Yellow; $script:Missing += $text }

function Have([string]$name) { return [bool](Get-Command $name -ErrorAction SilentlyContinue) }

# PATH as the user and machine have it now, so a tool installed a moment ago is found.
function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = (@($machine, $user, $env:Path) | Where-Object { $_ }) -join ';'
}

function Add-UserPath([string]$dir) {
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $parts = @($user -split ';' | Where-Object { $_ })
    if ($parts -notcontains $dir) {
        [Environment]::SetEnvironmentVariable('Path', (($parts + $dir) -join ';'), 'User')
    }
    if (($env:Path -split ';') -notcontains $dir) { $env:Path = "$env:Path;$dir" }
}

function Invoke-Checked([string]$what, [scriptblock]$block) {
    & $block
    if ($LASTEXITCODE -ne 0) { throw "$what failed with exit code $LASTEXITCODE" }
}

# The SHA-256 of a file. Get-FileHash is not there when Windows PowerShell is started from
# PowerShell 7, which hands it a module path of its own.
function Get-Sha256([string]$path) {
    $stream = [IO.File]::OpenRead($path)
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($stream)) -replace '-' }
    finally { $sha.Dispose(); $stream.Dispose() }
}

# Download one file, and keep it only when its SHA-256 is the expected one.
function Get-CheckedFile([string]$what, [string]$uri, [string]$file, [string]$want) {
    Invoke-WebRequest -UseBasicParsing -Uri $uri -OutFile $file
    $got = Get-Sha256 $file
    if ($got -ne $want) {
        Remove-Item -LiteralPath $file
        throw "the $what download does not match its published SHA-256 ($got, expected $want)"
    }
}

# Replace the code in $app with the code in $from. $app holds a list of the files an install put
# there, each with its SHA-256. Only such a file that is still the same is deleted. What the user
# added or changed is never deleted: when it is in the way it goes to a folder beside $app, and so
# does an install from before that list. Nothing is deleted or written through a link.
function Install-Code([string]$from, [string]$app) {
    $app = [IO.Path]::GetFullPath($app).TrimEnd('\')
    $from = (Get-Item -LiteralPath $from).FullName
    $list = Join-Path $app '.installed-files.txt'
    $aside = "$app-before-$(Get-Date -Format yyyyMMdd-HHmmss)"
    while (Test-Path -LiteralPath $aside) { $aside += 'x' }
    function Test-Link([string]$path) {
        return [bool]((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)
    }
    function Move-Aside([string]$name) {
        $kept = Join-Path $aside $name
        New-Item -ItemType Directory -Force (Split-Path $kept) | Out-Null
        Move-Item -LiteralPath (Join-Path $app $name) -Destination $kept
    }
    # The first part of a path in $app that is a link, or a file where a folder is needed; or nothing.
    function Get-Block([string]$name) {
        $part = ''
        foreach ($piece in (Split-Path $name) -split '\\' | Where-Object { $_ }) {
            $part = if ($part) { Join-Path $part $piece } else { $piece }
            $path = Join-Path $app $part
            if (-not (Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue)) { return }
            if ((Test-Link $path) -or (Test-Path -LiteralPath $path -PathType Leaf)) { return $part }
        }
    }
    New-Item -ItemType Directory -Force $app | Out-Null
    if ((Test-Path -LiteralPath $list) -and -not (Test-Link $list)) {
        foreach ($line in Get-Content -LiteralPath $list -Encoding UTF8) {
            $hash, $name = if ($line -match '^([0-9A-F]{64})  (.+)$') { $Matches[1], $Matches[2] } else { '', $line }
            $old = [IO.Path]::GetFullPath((Join-Path $app $name))
            if (-not $old.StartsWith("$app\")) { continue }
            $name = $old.Substring($app.Length + 1)
            if ((Get-Block $name) -or -not (Test-Path -LiteralPath $old -PathType Leaf) -or (Test-Link $old)) { continue }
            # A list without checksums cannot say whether the user changed the file; the new code can.
            $new = Join-Path $from $name
            if (-not $hash -and (Test-Path -LiteralPath $new -PathType Leaf)) { $hash = Get-Sha256 $new }
            if ((Get-Sha256 $old) -eq $hash) { Remove-Item -LiteralPath $old -Force }
            else { Move-Aside $name }
        }
    } else {
        $there = @(Get-ChildItem -LiteralPath $app -Force | Where-Object { $_.Name -ne '.venv' } | ForEach-Object { $_.Name })
        $project = Join-Path $app 'pyproject.toml'
        $isEarlier = (Test-Path -LiteralPath $project) -and ((Get-Content -LiteralPath $project -Raw) -match 'name = "civiccast-brief"')
        if ($there -and -not $isEarlier) {
            throw "$app already holds other files; pick an empty folder with -AppDir"
        }
        # pyproject.toml goes last: it shows a later run that this is an install, if this one is cut off.
        $there | Sort-Object { $_ -eq 'pyproject.toml' } | ForEach-Object { Move-Aside $_ }
    }
    $names = @(Get-ChildItem -LiteralPath $from -Recurse -Force -File | ForEach-Object { $_.FullName.Substring($from.Length + 1) })
    foreach ($name in $names) {
        $block = Get-Block $name
        if ($block) { Move-Aside $block }
        elseif (Test-Path -LiteralPath (Join-Path $app $name)) { Move-Aside $name }
    }
    # The list goes in before the code, so a run that is cut off here can be run again. It replaces
    # the old one whole, so it is not written through a link either.
    $lines = $names | ForEach-Object { "$(Get-Sha256 (Join-Path $from $_))  $_" }
    if (Test-Path -LiteralPath "$list.new") { Remove-Item -LiteralPath "$list.new" -Force }
    Set-Content -LiteralPath "$list.new" -Value $lines -Encoding UTF8
    Move-Item -LiteralPath "$list.new" -Destination $list -Force
    Get-ChildItem -LiteralPath $from -Force | Copy-Item -Destination $app -Recurse -Force
    if (Test-Path -LiteralPath $aside) { Note "files you added or changed that were in the way, or an older install, are now in $aside; delete that folder when you do not need them" }
}

$steps = @(
    'Get the code',
    'uv',
    'Python packages',
    'ffmpeg',
    'yt-dlp',
    'Chrome and Ollama',
    'desk.cmd'
)
if ($PlanOnly) {
    $i = 1
    foreach ($s in $steps) { Write-Output "$i. $s"; $i++ }
    return
}

# 1. The code. A copy next to this script is used as it is.
Step $steps[0]
$here = $PSScriptRoot
if ($here -and (Test-Path (Join-Path $here 'pyproject.toml'))) {
    $AppDir = $here
    $fromCopy = $true
    Ok "using the copy in $AppDir"
} else {
    $fromCopy = $false
    $zip = Join-Path $env:TEMP "civiccast-brief-$Ref.zip"
    $unpack = Join-Path $env:TEMP "civiccast-brief-$Ref"
    Note "downloading $Repo ($Ref)"
    Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/$Repo/archive/$Ref.zip" -OutFile $zip
    if (Test-Path $unpack) { Remove-Item -Recurse -Force $unpack }
    Expand-Archive -Path $zip -DestinationPath $unpack
    $top = Get-ChildItem $unpack -Directory | Select-Object -First 1
    Install-Code $top.FullName $AppDir
    Remove-Item -Recurse -Force $unpack, $zip
    Ok "code in $AppDir"
}

# 2. uv
Step $steps[1]
Update-SessionPath
if (-not (Have 'uv')) {
    Note "installing uv for this user from $UvZip"
    $zip = Join-Path $env:TEMP 'civiccast-brief-uv.zip'
    Get-CheckedFile 'uv' $UvZip $zip $UvSha256
    $uvBin = Join-Path $env:USERPROFILE '.local\bin'
    Expand-Archive -Path $zip -DestinationPath $uvBin -Force
    Remove-Item $zip
    Update-SessionPath
    Add-UserPath $uvBin
}
if (-not (Have 'uv')) { throw 'uv is still not on PATH after installing it' }
Ok "uv $((uv --version) -replace '^uv ', '')"

# 3. Python packages. uv downloads Python 3.12 when the machine has none.
Step $steps[2]
Push-Location $AppDir
try {
    $sync = @('sync', '--frozen', '--python', '3.12', '--extra', 'browser')
    # A downloaded install leaves out the developer tools; a copy of the code keeps them.
    if (-not $fromCopy) { $sync += '--no-dev' }
    if ($Diarize) { $sync += @('--extra', 'diarize') }
    Invoke-Checked 'uv sync' { uv @sync }
} finally { Pop-Location }
$python = Join-Path $AppDir '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw "uv sync made no Python at $python" }
Ok "$(& $python --version) in $AppDir\.venv"

# 4. ffmpeg and ffprobe
Step $steps[3]
if (-not ((Have 'ffmpeg') -and (Have 'ffprobe'))) {
    $installed = $false
    if (Have 'winget') {
        Note 'installing ffmpeg with winget, for this user'
        winget install --id Gyan.FFmpeg -e --scope user --silent --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Host
        Update-SessionPath
        $installed = (Have 'ffmpeg') -and (Have 'ffprobe')
    }
    if (-not $installed) {
        Note "downloading ffmpeg from $FfmpegZip"
        $zip = Join-Path $env:TEMP 'ffmpeg-release-essentials.zip'
        $want = ((Invoke-WebRequest -UseBasicParsing -Uri "$FfmpegZip.sha256").Content | Out-String).Trim().Split()[0]
        Get-CheckedFile 'ffmpeg' $FfmpegZip $zip $want
        $dest = Join-Path $ToolsDir 'ffmpeg'
        if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
        Expand-Archive -Path $zip -DestinationPath $dest
        Remove-Item $zip
        $bin = (Get-ChildItem $dest -Recurse -Filter ffmpeg.exe | Select-Object -First 1).DirectoryName
        Add-UserPath $bin
    }
}
if (-not ((Have 'ffmpeg') -and (Have 'ffprobe'))) { throw 'ffmpeg or ffprobe is still not on PATH' }
Ok ((ffmpeg -hide_banner -version | Select-Object -First 1) -replace ' Copyright.*', '')

# 5. yt-dlp, in CivicCast Brief's own folder. It is kept only when it reads the test video's captions.
Step $steps[4]
$env:PYTHONPATH = ''
$env:PYTHONIOENCODING = 'utf-8'
& $python -m civiccast_brief tools --test-video $TestVideo
if ($LASTEXITCODE -eq 0) { Ok 'yt-dlp is ready' }
else { Warn "yt-dlp: it did not read the test video's captions (exit code $LASTEXITCODE). Run  `"$python`" -m civiccast_brief tools --test-video <URL>  later. Granicus cities do not need it." }

# 6. Chrome and Ollama are separate programs. They are checked, not installed.
Step $steps[5]
$chrome = @(
    (Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'),
    (Join-Path ${env:ProgramFiles(x86)} 'Google\Chrome\Application\chrome.exe'),
    (Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application\chrome.exe')
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if ($chrome) { Ok "Chrome at $chrome" }
else { Warn 'Chrome. A few meeting sites can only be read through it. Install it from https://www.google.com/chrome/' }
try {
    $tags = Invoke-RestMethod -UseBasicParsing -TimeoutSec 5 -Uri 'http://127.0.0.1:11434/api/tags'
    if (@($tags.models | ForEach-Object { $_.name }) -contains $WriterModel) { Ok "Ollama with $WriterModel" }
    else { Warn "the writer model. Ollama is running but does not list $WriterModel. Run  ollama pull $WriterModel" }
} catch {
    Warn "Ollama at 127.0.0.1:11434 is not answering. It is the first writing rung; Command Code, OpenCode Go and Claude are tried after it if it is out. Install it from https://ollama.com/download, then run  ollama pull $WriterModel"
}

# 7. A starter for the editor desk. Its data lives in Documents\CivicCast Brief, not with the code.
Step $steps[6]
$launcher = Join-Path $AppDir 'desk.cmd'
$lines = @(
    '@echo off',
    'rem Starts the CivicCast Brief editor desk at http://127.0.0.1:8765/ . Written by install.ps1.',
    'set "WORK=%USERPROFILE%\Documents\CivicCast Brief"',
    'if not exist "%WORK%" mkdir "%WORK%"',
    'if not exist "%WORK%\city" mkdir "%WORK%\city"',
    'set PYTHONIOENCODING=utf-8',
    'rem The browser opens a few seconds later, once the desk answers.',
    'start "" /min powershell -NoProfile -Command "Start-Sleep 4; Start-Process http://127.0.0.1:8765/"',
    'rem A city set up here before the hub existed keeps its own desk; a new install holds several.',
    'if exist "%WORK%\city\city.json" goto singlecity',
    'goto multicities',
    ':singlecity',
    "`"%~dp0.venv\Scripts\python.exe`" -m civiccast_brief.review serve --db `"%WORK%\desk.db`" --city `"%WORK%\city`"",
    'goto done',
    ':multicities',
    "`"%~dp0.venv\Scripts\python.exe`" -m civiccast_brief.review serve --db `"%WORK%\desk.db`" --cities `"%WORK%\cities`"",
    ':done'
)
Set-Content -Path $launcher -Value $lines -Encoding ascii
Ok "wrote $launcher"

Write-Host ""
if ($script:Missing.Count -eq 0) {
    Write-Host 'CivicCast Brief is installed.' -ForegroundColor Green
} else {
    Write-Host "CivicCast Brief is installed. $($script:Missing.Count) thing(s) still to do:" -ForegroundColor Yellow
    foreach ($m in $script:Missing) { Write-Host " - $m" }
}
Write-Host "Start the editor desk:  `"$launcher`""
Write-Host "A new install opens on the setup wizard (Everything works at the end); This computer shows what is still missing."
Write-Host "Set up a city: in the desk, Sources > Find a city's sources. Or:"
Write-Host "  `"$python`" -m civiccast_brief city find --name `"Your City`" --state CO --dry-run"
