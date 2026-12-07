"""The asset builder prepares pinned scripts and the workflow tests the Windows installer.

The script is PowerShell, so these tests run it with the PowerShell this machine has and read
what it wrote. No network.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "release-assets.ps1"
WORKFLOW = ROOT / ".github" / "workflows" / "release-assets.yml"
INSTALL_PS1 = ROOT / "install.ps1"
INSTALL_CMD = ROOT / "install.cmd"
TAG = "v9.9.9"
ZIP_NAME = f"civiccast-brief-install-{TAG}.zip"

POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")
needs_powershell = pytest.mark.skipif(POWERSHELL is None, reason="needs powershell or pwsh on PATH")


@pytest.fixture(scope="module")
def assets(tmp_path_factory):
    out = tmp_path_factory.mktemp("assets")
    subprocess.run(
        [
            POWERSHELL,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(SCRIPT),
            "-Tag",
            TAG,
            "-OutDir",
            str(out),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return out


@needs_powershell
def test_it_writes_the_four_files(assets):
    for name in ("install.ps1", "install.cmd", ZIP_NAME, "SHA256SUMS.txt"):
        assert (assets / name).is_file(), name


@needs_powershell
def test_the_pinned_script_differs_only_in_the_ref_line(assets):
    pinned = (assets / "install.ps1").read_text(encoding="utf-8").splitlines()
    original = INSTALL_PS1.read_text(encoding="utf-8").splitlines()
    stripped = [line.strip() for line in pinned]
    assert f"[string]$Ref = '{TAG}'," in stripped
    assert "[string]$Ref = 'main'," not in stripped
    assert len(pinned) == len(original)
    changed = [(a, b) for a, b in zip(original, pinned) if a != b]
    assert len(changed) == 1, changed
    assert changed[0][0].strip() == "[string]$Ref = 'main',"
    assert changed[0][1].strip() == f"[string]$Ref = '{TAG}',"


@needs_powershell
def test_the_zip_holds_the_two_installer_files(assets):
    with zipfile.ZipFile(assets / ZIP_NAME) as archive:
        assert sorted(archive.namelist()) == ["install.cmd", "install.ps1"]
        assert archive.read("install.ps1") == (assets / "install.ps1").read_bytes()
        assert archive.read("install.cmd") == INSTALL_CMD.read_bytes()


@needs_powershell
def test_the_sums_match_the_files(assets):
    lines = (assets / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
    names = []
    for line in lines:
        digest, name = line.split("  ")
        assert digest == hashlib.sha256((assets / name).read_bytes()).hexdigest(), name
        assert digest == digest.lower()
        names.append(name)
    assert names == sorted(names)
    assert sorted(names) == sorted(["install.cmd", "install.ps1", ZIP_NAME])


def test_the_workflow_tests_installer_candidates_without_publishing_assets():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert re.search(r"^on:\s*$", text, re.MULTILINE)
    for trigger in ("workflow_dispatch:", "pull_request:"):
        assert re.search(rf"^  {trigger}", text, re.MULTILINE), trigger
    assert not re.search(r"^  release:", text, re.MULTILINE)
    assert "gh release upload" not in text
    assert "signed_sha256:" in text
    assert "gh release download" in text
    assert "Get-AuthenticodeSignature" in text

    assert ".github\\scripts\\verify-setup-upgrade.ps1" in text
    # A dispatch checks out the release tag at the root, so the upgrade check must run from the
    # workflow commit's own copy at tools\, or a check fix stays invisible until the next tag.
    assert ".\\tools\\.github\\scripts\\verify-setup-upgrade.ps1 -Candidate" in text
    upgrade = (ROOT / ".github" / "scripts" / "verify-setup-upgrade.ps1").read_text(
        encoding="utf-8"
    )
    assert "$baselineVersion = '0.6.1'" in upgrade
    assert upgrade.index("Invoke-Setup $baseline") < upgrade.index("Invoke-Setup $Candidate")
    assert upgrade.index("Invoke-Setup $Candidate") < upgrade.index(
        "Start-Process -FilePath $uninstaller"
    )
    assert "Assert-FixtureHashes $beforeUpgrade" in upgrade
    assert "Assert-FixtureHashes $beforeUninstall" in upgrade
    # An upgrade must stop the old desk and prove it, around the candidate Setup.
    assert upgrade.index("$oldDesk = Start-InstalledDesk") < upgrade.index(
        "Invoke-Setup $Candidate"
    )
    assert upgrade.index("Invoke-Setup $Candidate") < upgrade.index(
        "Assert-OldDeskStopped $oldDesk"
    )
    # A running desk holds its databases open, so the snapshot is taken before it starts and
    # compared only after Setup has stopped it. The comparison itself is never skipped.
    assert upgrade.index("$beforeUpgrade = Get-FixtureHashes") < upgrade.index(
        "$oldDesk = Start-InstalledDesk"
    )
    assert upgrade.index("Assert-OldDeskStopped $oldDesk") < upgrade.index(
        "Assert-FixtureHashes $beforeUpgrade"
    )


def test_setup_stops_the_running_desk_before_it_replaces_files():
    iss = (ROOT / "installer" / "civiccast-brief.iss").read_text(encoding="utf-8")
    # PrepareToInstall runs before the [Files] step, so the desk is stopped before its files
    # change. It uses the same hidden stop-desk.ps1 call as the uninstaller, never a kill by name.
    assert "function PrepareToInstall(var NeedsRestart: Boolean): String;" in iss
    assert "ExtractTemporaryFile('stop-desk.ps1');" in iss
    assert 'Source: "{#SourceDir}\\stop-desk.ps1"; Flags: dontcopy' in iss
    assert "-File \"' + ExpandConstant('{tmp}\\stop-desk.ps1')" in iss
    assert "'\" -AppDir \"' + AppFolder + '\"'" in iss
    assert "SW_HIDE" in iss
    # A stop that fails fails Setup with a clear message instead of continuing.
    assert "if (not Ok) or (Code <> 0) then" in iss
    assert "Result := 'CivicCast Brief could not stop the running editor desk." in iss
    assert "taskkill" not in iss.lower()
