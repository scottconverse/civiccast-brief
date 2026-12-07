; CivicCast Brief: a per-user Windows Setup.exe.
;
; The wizard copies the pinned install.ps1, run-install.ps1 and stop-desk.ps1 into
; %LOCALAPPDATA%\CivicCastBrief\setup and runs install.ps1 hidden, so the code, Python, the
; packages and ffmpeg arrive while the wizard says it is working. Then it adds a Start-menu
; shortcut to the desk and, when a person is watching, offers to open it. Setup and the
; uninstaller use stop-desk.ps1 to stop the desk before files are replaced or deleted.
;
; AppVersion and SourceDir are given by the build:
;   ISCC.exe /DSourceDir=<folder with install.ps1, run-install.ps1 and stop-desk.ps1> /DAppVersion=1.1.1 /O<out>
;
; The folder SourceDir names holds install.ps1 ALONE beside the other scripts: install.ps1 treats
; a pyproject.toml beside it as a copy of the source and would install that instead.
;
; User data in %USERPROFILE%\Documents\CivicCast Brief is never touched, by Setup or by the
; uninstaller. The uninstaller removes the shortcut and the app folder, and the folder only
; when Setup installed it (see the [Code] note).
;
; The [Code] section runs install.ps1 itself. Inno ignores a [Run] entry's exit code: a failed
; install.ps1 said "Installation process succeeded" in Setup's log and Setup still exited 0.
; The code below runs the same command at ssPostInstall, keeps the exit code, fails the run
; (GetCustomSetupExitCode returns 1), removes the desk shortcut when there is no desk.cmd to
; point at, and makes the Finished page name the install log.
;
; It also stops Setup at the start when Smart App Control is on: Windows would block the Python
; uv downloads, after Setup had already put files on the PC, so InitializeSetup reads the policy
; value, says why and returns False before anything is written, downloaded or started.
;
; It also owns the app folder. install.ps1 refuses a folder that holds other files; Setup used
; to leave an uninstaller that deleted the whole folder anyway, the other person's file with
; it. An uninstall-delete entry cannot tell the two cases apart: its Check is judged at
; install time, not at uninstall. So after a successful install the code writes a mark file
; inside the app folder, and at uninstall it deletes the folder only when that mark is there.
; The mark is inside the folder on purpose: if someone replaces the folder, the mark goes with
; it and the uninstaller leaves the new folder alone.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "."
#endif
; The Smart App Control check reads this value. The defaults are the real ones; the defines exist
; so CI can compile a copy that reads a test key of its own and never touches the real setting.
#ifndef SacRoot
  #define SacRoot "HKLM"
#endif
#ifndef SacKey
  #define SacKey "SYSTEM\CurrentControlSet\Control\CI\Policy"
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
; A second copy for PrepareToInstall, which runs before the [Files] step and extracts it to {tmp}.
Source: "{#SourceDir}\stop-desk.ps1"; Flags: dontcopy

[Icons]
Name: "{userprograms}\CivicCast Brief desk"; Filename: "{localappdata}\CivicCastBrief\app\desk.cmd"

[Run]
Filename: "{localappdata}\CivicCastBrief\app\desk.cmd"; Description: "Open the editor desk"; Flags: postinstall nowait skipifsilent shellexec; Check: OpenDeskWanted

; Stop the desk before its files are deleted. The launcher's real Python is a child process,
; so a plain file delete would fail and the desk would keep running; stop-desk.ps1 stops the
; launcher, the real Python and everything they started, by PID.
[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\stop-desk.ps1"" -AppDir ""{localappdata}\CivicCastBrief\app"""; Flags: runhidden waituntilterminated; RunOnceId: "StopDesk"

[Code]
var
  InstallFailed: Boolean;

// Smart App Control on (1) blocks unsigned Python, so the install would fail after files had been
// put on the PC. 0 is off, 2 is evaluation (it does not block), and a missing value means off.
function InitializeSetup(): Boolean;
var
  State: Cardinal;
begin
  Result := True;
  // The root must reach RegQueryDWordValue as the constant HKLM or HKCU, never as a quoted string:
  // a string raises "Type Mismatch" at runtime.
  if RegQueryDWordValue({#SacRoot}, '{#SacKey}', 'VerifiedAndReputablePolicyState', State) and (State = 1) then
  begin
    Log('Smart App Control is on: Setup stops before it changes anything');
    SuppressibleMsgBox('CivicCast Brief cannot be installed on this PC because Smart App Control is on.' + #13#10#13#10 +
      'Windows would block Python, which CivicCast Brief needs. Nothing has been installed or changed.' + #13#10#13#10 +
      'To see the setting: Windows Security, App & browser control, Smart App Control settings.',
      mbError, MB_OK, IDOK);
    Result := False;
  end;
end;

function AppFolder: String;
begin
  Result := ExpandConstant('{localappdata}\CivicCastBrief\app');
end;

function MarkFile: String;
begin
  Result := AppFolder + '\.installed-by-setup';
end;

function OpenDeskWanted: Boolean;
begin
  Result := not InstallFailed;
end;

// A running desk keeps the old code in memory while Setup replaces its files, so an upgrade
// would serve the old version until the next reboot. Inno copies files after this step, so
// stop the desk first, with the same script and app folder the uninstaller uses, and fail
// Setup rather than replace files under a desk that would not stop. After a successful
// install the scheduled task starts the desk again from the new files.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Args: String;
  Code: Integer;
  Ok: Boolean;
begin
  Result := '';
  ExtractTemporaryFile('stop-desk.ps1');
  Args := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{tmp}\stop-desk.ps1') +
    '" -AppDir "' + AppFolder + '"';
  Ok := Exec('powershell.exe', Args, '', SW_HIDE, ewWaitUntilTerminated, Code);
  if not Ok then
    Code := -1;
  Log('stop-desk.ps1 exit code: ' + IntToStr(Code));
  if (not Ok) or (Code <> 0) then
    Result := 'CivicCast Brief could not stop the running editor desk.' + #13#10#13#10 +
      'Close the editor desk and run Setup again. If the desk keeps running, see the Setup log.';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Args: String;
  Code: Integer;
  Ok: Boolean;
begin
  if CurStep <> ssPostInstall then
    Exit;
  WizardForm.StatusLabel.Caption := 'Installing CivicCast Brief. This downloads Python, the app and ffmpeg and takes a few minutes...';
  Args := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\run-install.ps1') +
    '" -InstallScript "' + ExpandConstant('{app}\install.ps1') +
    '" -LogPath "' + ExpandConstant('{localappdata}\CivicCastBrief\install.log') + '"';
  if WizardSilent then
    Args := Args + ' -Quiet';
  Ok := Exec('powershell.exe', Args, '', SW_HIDE, ewWaitUntilTerminated, Code);
  if not Ok then
    Code := -1;
  InstallFailed := (not Ok) or (Code <> 0);
  Log('run-install.ps1 exit code: ' + IntToStr(Code));
  if InstallFailed then
  begin
    if not FileExists(AppFolder + '\desk.cmd') then
      DeleteFile(ExpandConstant('{userprograms}\CivicCast Brief desk.lnk'));
    Exit;
  end;
  if not SaveStringToFile(MarkFile, 'installed by Setup', False) then
    Log('could not write the install mark: ' + MarkFile);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;
  if FileExists(MarkFile) then
  begin
    DelTree(AppFolder, True, True, True);
    Log('uninstall: removed the app folder Setup installed: ' + AppFolder);
  end
  else
    Log('uninstall: left ' + AppFolder + ' alone: it has no mark from Setup');
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and InstallFailed then
  begin
    WizardForm.FinishedHeadingLabel.Caption := 'CivicCast Brief did not finish installing';
    WizardForm.FinishedLabel.Caption := 'The install did not finish. See the log:' + #13#10 +
      ExpandConstant('{localappdata}\CivicCastBrief\install.log');
  end;
end;

function GetCustomSetupExitCode: Integer;
begin
  if InstallFailed then
    Result := 1
  else
    Result := 0;
end;
