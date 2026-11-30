; CivicCast Brief: a per-user Windows Setup.exe.
;
; The wizard copies the pinned install.ps1, run-install.ps1 and stop-desk.ps1 into
; %LOCALAPPDATA%\CivicCastBrief\setup and runs install.ps1 hidden, so the code, Python, the
; packages and ffmpeg arrive while the wizard says it is working. Then it adds a Start-menu
; shortcut to the desk and, when a person is watching, offers to open it. The uninstaller uses
; stop-desk.ps1 to stop the desk before it deletes the app folder.
;
; AppVersion and SourceDir are given by the build:
;   ISCC.exe /DSourceDir=<folder with install.ps1, run-install.ps1 and stop-desk.ps1> /DAppVersion=0.6.1 /O<out>
;
; The folder SourceDir names holds install.ps1 ALONE beside the other scripts: install.ps1 treats
; a pyproject.toml beside it as a copy of the source and would install that instead.
;
; User data in %USERPROFILE%\Documents\CivicCast Brief is never touched, by Setup or by the
; uninstaller. The uninstaller removes the app code and the shortcut only.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "."
#endif

[Setup]
AppId={{6F1D4B27-8A3E-4C51-9E0B-2D7A5C93E118}
AppName=CivicCast Brief
AppVersion={#AppVersion}
AppPublisher=Scott Converse
DefaultDirName={localappdata}\CivicCastBrief\setup
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
OutputDir=.
OutputBaseFilename=CivicCastBrief-Setup-{#AppVersion}
UninstallDisplayName=CivicCast Brief
UninstallDisplayIcon={localappdata}\CivicCastBrief\app\desk.cmd
; Inno Setup 6.7 turns RedirectionGuard on for Setup and for every process it starts. uv then
; fails with os error 448 on the junction it makes for its downloaded Python, and yt-dlp fails
; with WinError 448 on the scoop junctions on PATH. The same steps pass with the guard off.
RedirectionGuard=no
; A signed uninstaller is only built when the build names a signing folder; without it the
; build is unchanged and unsigned.
#ifdef SignedUninstallerDir
SignedUninstaller=yes
SignedUninstallerDir={#SignedUninstallerDir}
#endif

[Files]
Source: "{#SourceDir}\install.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\run-install.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\stop-desk.ps1"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\CivicCast Brief desk"; Filename: "{localappdata}\CivicCastBrief\app\desk.cmd"

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\run-install.ps1"" -InstallScript ""{app}\install.ps1"" -LogPath ""{localappdata}\CivicCastBrief\install.log"""; Flags: runhidden waituntilterminated; StatusMsg: "Installing CivicCast Brief. This downloads Python, the app and ffmpeg and takes a few minutes..."
Filename: "{localappdata}\CivicCastBrief\app\desk.cmd"; Description: "Open the editor desk"; Flags: postinstall nowait skipifsilent shellexec

; Stop the desk before its files are deleted. The launcher's real Python is a child process,
; so a plain file delete would fail and the desk would keep running; stop-desk.ps1 stops the
; launcher, the real Python and everything they started, by PID.
[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\stop-desk.ps1"" -AppDir ""{localappdata}\CivicCastBrief\app"""; Flags: runhidden waituntilterminated; RunOnceId: "StopDesk"

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\CivicCastBrief\app"
