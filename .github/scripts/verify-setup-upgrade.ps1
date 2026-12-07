# Verify the published 0.6.1 -> exact signed candidate upgrade on a disposable hosted runner.
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string]$Candidate,
    [Parameter(Mandatory)] [string]$CandidateSha256,
    [Parameter(Mandatory)] [string]$Version
)

$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted') {
    throw 'The install and uninstall check requires a disposable GitHub-hosted runner'
}

$baselineVersion = '0.6.1'
$baselineName = "CivicCastBrief-Setup-$baselineVersion.exe"
$baselineSha256 = 'bf7366a6969e831409d245622fdfd584802012b095b563a8720ea8bdb6c47bbc'
$testRoot = Join-Path $env:RUNNER_TEMP 'setup-upgrade'
$civic = Join-Path $env:LOCALAPPDATA 'CivicCastBrief'
$app = Join-Path $civic 'app'
$uninstaller = Join-Path $civic 'setup\unins000.exe'
$installedPython = Join-Path $app '.venv\Scripts\python.exe'
# desk.cmd uses USERPROFILE\Documents, so test the same data directory the installed app opens.
$dataRoot = Join-Path $env:USERPROFILE 'Documents\CivicCast Brief'
$fixtureRoot = Join-Path $dataRoot 'cities\upgrade-fixture'
$fixtureScript = Join-Path $PSScriptRoot 'verify-setup-upgrade.py'

function Assert-Signed([string]$Path, [string]$Sha256) {
    $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    if ($actual -ne $Sha256) { throw "Unexpected Setup SHA-256: $actual" }
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne 'Valid' -or
        $signature.SignerCertificate.GetNameInfo('SimpleName', $false) -cne 'Scott Converse' -or
        -not $signature.TimeStamperCertificate) {
        throw "Expected a valid, timestamped Scott Converse signature on $Path"
    }
    Write-Host "Verified Setup: $actual"
}

function Invoke-Setup([string]$Path, [string]$Phase) {
    $log = Join-Path $testRoot "$Phase.log"
    $process = Start-Process -FilePath $Path -ArgumentList @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=`"$log`""
    ) -WindowStyle Hidden -Wait -PassThru
    if ($null -eq $process.ExitCode -or $process.ExitCode -ne 0) {
        if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 60 | Write-Host }
        throw "$Phase Setup failed with exit $($process.ExitCode)"
    }
    Write-Host "$Phase Setup exit 0"
}

function Assert-InstalledVersion([string]$Expected) {
    $actual = & $installedPython -I -c 'import civiccast_brief; print(civiccast_brief.__version__)'
    if ($LASTEXITCODE -ne 0 -or $actual -cne $Expected) {
        throw "Installed package was '$actual'; expected $Expected"
    }
    Write-Host "Installed package imports as $actual"
}

function Get-DeskProcesses {
    # Same rule stop-desk.ps1 uses: programs whose path is under the installed app's .venv.
    $venvRoot = (Join-Path $app '.venv') + '\'
    @(Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object {
        $_.ExecutablePath -and
        $_.ExecutablePath.StartsWith($venvRoot, [System.StringComparison]::OrdinalIgnoreCase)
    } | Select-Object ProcessId, CreationDate)
}

function Start-InstalledDesk {
    # Start a desk from the old installation and leave it running for the upgrade to stop.
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = $listener.LocalEndpoint.Port
    $listener.Stop()
    # Start-Process joins an argument array without quoting, and the data folder has a space.
    $deskArgs = '-m civiccast_brief.review serve --db "{0}" --cities "{1}" --port {2}' -f `
        (Join-Path $dataRoot 'desk.db'), (Join-Path $dataRoot 'cities'), $port
    $desk = Start-Process -FilePath $installedPython -ArgumentList $deskArgs -WindowStyle Hidden -PassThru
    $base = "http://127.0.0.1:$port/"
    $deadline = (Get-Date).AddSeconds(40)
    while ($true) {
        try {
            $response = Invoke-WebRequest -UseBasicParsing $base -TimeoutSec 3
            if ($response.StatusCode -eq 200) { break }
        } catch { }
        if ($desk.HasExited) {
            throw "The old installed desk exited with code $($desk.ExitCode) before the upgrade"
        }
        if ((Get-Date) -ge $deadline) { throw "The old installed desk did not answer on port $port before the upgrade" }
        Start-Sleep -Milliseconds 500
    }
    $processes = Get-DeskProcesses
    if ($processes.Count -eq 0) { throw 'The old installed desk is not running under app\.venv' }
    Write-Host "Old installed desk running before the upgrade: PID $($processes.ProcessId -join ', ')"
    return $processes
}

function Assert-OldDeskStopped($Processes) {
    # The new Setup.exe must stop the desk it replaces, before and after the file copy. A PID
    # alone could be reused, so a match must also share the recorded creation time.
    $running = @(Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object {
        $process = $_
        @($Processes | Where-Object {
            $_.ProcessId -eq $process.ProcessId -and $_.CreationDate -eq $process.CreationDate
        }).Count -gt 0
    })
    if ($running.Count -gt 0) {
        throw "The upgrade left the old desk running: PID $($running.ProcessId -join ', ')"
    }
    Write-Host "The upgrade stopped the old desk: PID $($Processes.ProcessId -join ', ')"
}

function Get-FixtureHashes {
    # A desk holds its database files open exclusively, so their hashes can only be read while no
    # desk runs: before the old desk starts, and again after the upgrade has stopped it. Starting
    # the desk opens the databases in WAL mode and reads them, which leaves the files themselves
    # byte-identical (only -wal/-shm sidecar files appear), so the two hashes compare the same data.
    $paths = @((Join-Path $dataRoot 'desk.db'), (Join-Path $fixtureRoot 'desk.db'))
    foreach ($name in @('city.json', 'roster.json', 'sources.json', 'models.json')) {
        $paths += Join-Path $fixtureRoot "city\$name"
    }
    $hashes = @{}
    foreach ($path in $paths) { $hashes[$path] = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash }
    return $hashes
}

function Assert-FixtureHashes([hashtable]$Expected, [string]$Phase) {
    $actual = Get-FixtureHashes
    foreach ($path in $Expected.Keys) {
        if ($actual[$path] -ne $Expected[$path]) { throw "$Phase changed saved data: $path" }
    }
    Write-Host "$Phase preserved both desk databases and all four city configuration files"
}

if ((Test-Path -LiteralPath $app) -or (Test-Path -LiteralPath $dataRoot)) {
    throw 'The hosted upgrade runner is not clean'
}
New-Item -ItemType Directory -Path $testRoot | Out-Null
$baseline = Join-Path $testRoot $baselineName
gh release download "v$baselineVersion" --repo $env:GITHUB_REPOSITORY --pattern $baselineName --dir $testRoot
if ($LASTEXITCODE -ne 0) { throw "Could not download the published $baselineName" }
Assert-Signed $baseline $baselineSha256
Assert-Signed $Candidate $CandidateSha256
$env:CIVICCAST_UPGRADE_FIXTURE_PASSWORD = [guid]::NewGuid().ToString('N')
try {
    Invoke-Setup $baseline 'Baseline'
    Assert-InstalledVersion $baselineVersion
    & $installedPython -I $fixtureScript seed $dataRoot
    if ($LASTEXITCODE -ne 0) { throw 'Could not seed user data using the installed 0.6.1 desk' }
    & $installedPython -I $fixtureScript probe $dataRoot
    if ($LASTEXITCODE -ne 0) { throw 'The 0.6.1 desk could not read its seeded data' }
    # Take the snapshot before the desk starts: while it runs it holds the databases open and
    # Get-FileHash cannot read them. The same data is compared again once Setup has stopped it.
    $beforeUpgrade = Get-FixtureHashes
    $oldDesk = Start-InstalledDesk

    Invoke-Setup $Candidate 'Upgrade'
    Assert-OldDeskStopped $oldDesk
    Assert-InstalledVersion $Version
    Assert-FixtureHashes $beforeUpgrade 'In-place upgrade'
    & $installedPython -I $fixtureScript probe $dataRoot
    if ($LASTEXITCODE -ne 0) { throw 'The upgraded desk could not read its saved city and records' }
    $beforeUninstall = Get-FixtureHashes

    Start-Process -FilePath $uninstaller -ArgumentList @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'
    ) -WindowStyle Hidden -Wait
    for ($i = 0; $i -lt 60 -and (Test-Path -LiteralPath $app); $i++) { Start-Sleep -Seconds 1 }
    if (Test-Path -LiteralPath $app) { throw 'The candidate uninstaller left the app installed' }
    Assert-FixtureHashes $beforeUninstall 'Candidate uninstall'
} finally {
    Remove-Item Env:CIVICCAST_UPGRADE_FIXTURE_PASSWORD -ErrorAction SilentlyContinue
}
