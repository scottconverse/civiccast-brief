; CivicCast Brief: a per-user Windows Setup.exe.
;
; The wizard copies the pinned install.ps1 and run-install.ps1 into
; %LOCALAPPDATA%\CivicCastBrief\setup and runs install.ps1 hidden, so the code, Python, the
; packages and ffmpeg arrive while the wizard says it is working. Then it adds a Start-menu
; shortcut to the desk and, when a person is watching, offers to open it.
;
; AppVersion and SourceDir are given by the build:
;   ISCC.exe /DSourceDir=<folder with install.ps1 and run-install.ps1> /DAppVersion=0.6.1 /O<out>
;
; The folder SourceDir names holds install.ps1 ALONE beside run-install.ps1: install.ps1 treats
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

[Files]
Source: "{#SourceDir}\install.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\run-install.ps1"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\CivicCast Brief desk"; Filename: "{localappdata}\CivicCastBrief\app\desk.cmd"

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\run-install.ps1"" -InstallScript ""{app}\install.ps1"" -LogPath ""{localappdata}\CivicCastBrief\install.log"""; Flags: runhidden waituntilterminated; StatusMsg: "Installing CivicCast Brief. This downloads Python, the app and ffmpeg and takes a few minutes..."
Filename: "{localappdata}\CivicCastBrief\app\desk.cmd"; Description: "Open the editor desk"; Flags: postinstall nowait skipifsilent shellexec

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\CivicCastBrief\app"
