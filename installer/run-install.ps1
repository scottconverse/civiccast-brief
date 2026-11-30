# Runs the pinned install.ps1 that the Setup.exe carries, with all its output in one log.
#
# Setup.exe starts this with runhidden, so nothing flashes on the screen while the wizard says
# it is installing. If install.ps1 fails, a person at the machine gets a message box naming the
# log; a silent (unattended) run gets no box, and Setup's own log says what happened.
#
# Exits with install.ps1's exit code. Writes nothing but the log.
# Runs on Windows PowerShell 5.1 and PowerShell 7.

[CmdletBinding()]
param(
    # The pinned install.ps1 next to this script.
    [Parameter(Mandatory = $true)]
    [string]$InstallScript,
    # Where the whole of install.ps1's output and this script's own messages go.
    [Parameter(Mandatory = $true)]
    [string]$LogPath,
    # Suppress the failure message box. Setup passes this for a silent (unattended) run, where a
    # box would wait for nobody; the log is the only report then.
    [switch]$Quiet
)

$ErrorActionPreference = 'Stop'

# A message box is only useful, and only safe, when a person is looking at this session.
# A service or an unattended run has no desktop, and a box there would hang Setup.
function Test-InteractiveSession {
    if (-not [Environment]::UserInteractive) { return $false }
    $session = "$env:SESSIONNAME"
    return ($session -eq 'Console' -or $session -like 'RDP-*')
}

function Show-Failure([string]$message) {
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
        [void][System.Windows.Forms.MessageBox]::Show(
            $message, 'CivicCast Brief',
            [System.Windows.Forms.MessageBoxButtons]::OK,
            [System.Windows.Forms.MessageBoxIcon]::Warning
        )
    } catch {
        # No forms support: the log and Setup's log still have the reason.
    }
}

$exitCode = 1
$failure = $null

try {
    if (-not (Test-Path -LiteralPath $InstallScript -PathType Leaf)) {
        throw "no install script at $InstallScript"
    }
    $logDir = Split-Path -Parent $LogPath
    if ($logDir -and -not (Test-Path -LiteralPath $logDir)) {
        New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    }

    # An earlier install can leave a .venv with no pyvenv.cfg, for example when the desk was
    # still running and the uninstaller could not delete every file. uv then stops with "No
    # pyvenv.cfg file" and the install never finishes. Remove that broken .venv only, and keep
    # the reason so it shows in the log after the child call replaces it.
    $appDir = Join-Path (Split-Path -Parent $LogPath) 'app'
    $venvDir = Join-Path $appDir '.venv'
    $repairNotes = @()
    if ((Test-Path -LiteralPath $venvDir -PathType Container) -and
        -not (Test-Path -LiteralPath (Join-Path $venvDir 'pyvenv.cfg') -PathType Leaf)) {
        try {
            Remove-Item -LiteralPath $venvDir -Recurse -Force -ErrorAction Stop
            $repairNotes += "run-install: removed $venvDir, a damaged .venv left by an earlier install (it had no pyvenv.cfg)"
        } catch {
            throw "could not remove the damaged .venv at ${venvDir}: $($_.Exception.Message)"
        }
    }

    # Windows PowerShell is named explicitly: Setup itself is 32-bit or 64-bit without this
    # choosing a runtime, and the log must be the child's own.
    #
    # 'Continue' only around the call: with 'Stop', the first line install.ps1 (or a tool it
    # starts, like uv) writes to stderr becomes a terminating error, and this script would give
    # up mid-install. The exit code below is what decides success.
    $ErrorActionPreference = 'Continue'
    & "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
        -NoProfile -ExecutionPolicy Bypass -File $InstallScript *> $LogPath
    $ErrorActionPreference = 'Stop'
    $exitCode = if ($null -eq $LASTEXITCODE) { 0 } else { $LASTEXITCODE }
    # The child call above wrote the whole log with *>, which replaces it, so any repair note
    # is appended here to survive.
    if ($repairNotes.Count -gt 0) {
        Add-Content -LiteralPath $LogPath -Value $repairNotes
    }
    if ($exitCode -ne 0) {
        $failure = "install.ps1 exited with code $exitCode"
    }
} catch {
    $failure = $_.Exception.Message
    $exitCode = 1
    try { Add-Content -LiteralPath $LogPath -Value "run-install: $failure" } catch { }
}

if ($null -ne $failure) {
    if ((Test-InteractiveSession) -and -not $Quiet) {
        Show-Failure("CivicCast Brief did not finish installing. See the log: $LogPath")
    }
}

exit $exitCode
