"""install.ps1 calls the program the way the program reads its commands.

The installer is PowerShell, so a renamed command, flag or extra would only show when someone
installs on a new machine. These tests read the calls out of the script and give them to the
real parsers and to pyproject.toml.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from civiccast_brief import __main__ as cli
from civiccast_brief.review import cli as review_cli

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install.ps1"
TEXT = SCRIPT.read_text(encoding="utf-8")


def test_the_extras_it_installs_are_in_pyproject():
    extras = set(re.findall(r"'--extra', '([a-z]+)'", TEXT))
    assert extras == {"browser", "diarize"}
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert extras <= set(declared["project"]["optional-dependencies"])


def test_the_tools_call_is_one_the_program_reads(monkeypatch):
    call = re.search(r"-m civiccast_brief (tools --test-video) \$TestVideo", TEXT)
    assert call, "install.ps1 no longer runs the tools step"
    seen = {}

    def fake_tools(args):
        seen["video"] = args.test_video
        return 0

    monkeypatch.setattr(cli, "_tools", fake_tools)
    default = re.search(r"\[string\]\$TestVideo = '([^']+)'", TEXT).group(1)
    assert cli.main([*call.group(1).split(), default]) == 0
    assert seen["video"] == default


def test_the_desk_starter_is_a_command_the_desk_reads():
    line = re.search(r"-m civiccast_brief\.review (serve --db) `\"%WORK%\\desk\.db`\"", TEXT)
    assert line, "desk.cmd no longer starts the desk"
    args = review_cli.build_parser().parse_args([*line.group(1).split(), "desk.db"])
    assert args.command == "serve"
    assert f"http://127.0.0.1:{args.port}/" in TEXT


def test_the_desk_starter_opens_a_city_folder_so_sources_and_find_work():
    # Without --city the desk shows "Start the desk with --city" on Sources, Find and Settings,
    # yet the installer tells the user to set up a city in the desk.
    serve = re.search(r'-m civiccast_brief\.review (serve [^\n]*)"[,]?\r?$', TEXT, re.MULTILINE)
    assert serve, "desk.cmd no longer starts the desk"
    argv = [a.strip('`"') for a in re.findall(r'`"[^`]*`"|\S+', serve.group(1))]
    args = review_cli.build_parser().parse_args(argv)
    assert args.city == Path(r"%WORK%\city")
    mkdir = r"""'if not exist "%WORK%\city" mkdir "%WORK%\city"'"""
    assert mkdir in TEXT, "the desk refuses a missing city folder, so desk.cmd must make it"


def test_the_desk_starter_can_hold_several_cities():
    # A fresh install has no %WORK%\city\city.json, so desk.cmd starts the hub; an old
    # single-city install that does have one keeps its exact command (the test above).
    line = re.search(
        r'-m civiccast_brief\.review (serve --db [^\n]*--cities `"%WORK%\\cities`")', TEXT
    )
    assert line, "desk.cmd no longer starts the hub for several cities"
    argv = [a.strip('`"') for a in re.findall(r'`"[^`]*`"|\S+', line.group(1))]
    args = review_cli.build_parser().parse_args(argv)
    assert args.cities == Path(r"%WORK%\cities")
    assert args.city is None
    assert 'if exist "%WORK%\\city\\city.json" goto singlecity' in TEXT


def test_the_city_setup_it_points_to_is_a_command_the_program_reads():
    hint = re.search(
        r"civiccast_brief (city find) --name `\"Your City`\" --state CO --dry-run", TEXT
    )
    assert hint, "install.ps1 no longer points to city find"
    from civiccast_brief.citybuild import cli as city_cli

    parser = argparse.ArgumentParser()
    city_cli.add_commands(parser.add_subparsers(dest="command"))
    args = parser.parse_args(
        [*hint.group(1).split(), "--name", "Your City", "--state", "CO", "--dry-run"]
    )
    assert args.dry_run is True


@pytest.mark.skipif(sys.platform != "win32", reason="install.ps1 is for Windows")
@pytest.mark.skipif(shutil.which("powershell") is None, reason="needs Windows PowerShell")
def test_it_parses_and_plans_in_windows_powershell():
    # Windows PowerShell 5.1 is what a new machine has; PowerShell 7 syntax would fail there.
    out = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(SCRIPT),
            "-PlanOnly",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    steps = [line.split(". ", 1)[1] for line in out.stdout.splitlines() if line.strip()]
    assert steps == [
        "Get the code",
        "uv",
        "Python packages",
        "ffmpeg",
        "yt-dlp",
        "Chrome and Ollama",
        "desk.cmd",
    ]


on_windows = pytest.mark.skipif(
    sys.platform != "win32" or shutil.which("powershell") is None,
    reason="runs a part of install.ps1 in Windows PowerShell",
)


def _run_function(name: str, call: str) -> subprocess.CompletedProcess[str]:
    """Run one function of install.ps1 alone, in the PowerShell a new machine has."""
    script = f"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$tree = [Management.Automation.Language.Parser]::ParseFile('{SCRIPT}', [ref]$null, [ref]$null)
foreach ($name in 'Note', 'Get-Sha256', '{name}') {{
    $found = $tree.Find({{ param($n) $n.Name -eq $name -and
        $n -is [Management.Automation.Language.FunctionDefinitionAst] }}, $true)
    if (-not $found) {{ throw "install.ps1 has no function $name" }}
    Invoke-Expression $found.Extent.Text
}}
{call}
"""
    return subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def _files(folder: Path) -> dict[str, str]:
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8").strip()
        for path in folder.rglob("*")
        if path.is_file() and path.name != ".installed-files.txt"
    }


def _write(folder: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")


def _install(tmp_path: Path, version: str, files: dict[str, str]) -> Path:
    """Put one version of the code in the app folder, as a run without a copy does."""
    new, app = tmp_path / version, tmp_path / "app"
    _write(new, {"pyproject.toml": 'name = "civiccast-brief"', ".hidden/x": version, **files})
    done = _run_function("Install-Code", f"Install-Code '{new}' '{app}'")
    assert done.returncode == 0, done.stderr
    return app


@on_windows
def test_a_reinstall_replaces_the_code_and_keeps_every_file_of_the_user(tmp_path):
    app = _install(tmp_path, "v1", {"src/old.py": "v1", "src/main.py": "v1"})
    _write(app, {".venv/python": "env", "my city/notes.txt": "mine", "src/mine.py": "mine"})
    _install(tmp_path, "v2", {"src/main.py": "v2", "src/new.py": "v2"})
    assert _files(app) == {
        "pyproject.toml": 'name = "civiccast-brief"',
        ".hidden/x": "v2",
        "src/main.py": "v2",
        "src/new.py": "v2",
        ".venv/python": "env",
        "my city/notes.txt": "mine",
        "src/mine.py": "mine",
    }


@on_windows
def test_a_file_of_the_user_in_the_place_of_a_new_code_file_is_set_aside(tmp_path):
    app = _install(tmp_path, "v1", {"src/main.py": "v1"})
    _write(app, {"src/new.py": "mine"})
    _install(tmp_path, "v2", {"src/new.py": "v2"})
    assert _files(app)["src/new.py"] == "v2"
    (aside,) = tmp_path.glob("app-before-*")
    assert _files(aside) == {"src/new.py": "mine"}


@on_windows
def test_an_install_from_before_the_file_list_is_set_aside_whole(tmp_path):
    app = tmp_path / "app"
    _write(app, {"pyproject.toml": 'name = "civiccast-brief"', "mine.txt": "mine", ".venv/p": "e"})
    _install(tmp_path, "v2", {"src/main.py": "v2"})
    assert set(_files(app)) == {"pyproject.toml", ".hidden/x", "src/main.py", ".venv/p"}
    (aside,) = tmp_path.glob("app-before-*")
    assert _files(aside)["mine.txt"] == "mine"


@on_windows
def test_the_file_list_cannot_name_a_file_outside_the_app_folder(tmp_path):
    app = _install(tmp_path, "v1", {})
    mine = tmp_path / "mine.txt"
    mine.write_text("mine", encoding="utf-8")
    with (app / ".installed-files.txt").open("a", encoding="utf-8") as listed:
        listed.write("..\\mine.txt\n")
    _install(tmp_path, "v2", {})
    assert mine.read_text(encoding="utf-8") == "mine"


@on_windows
def test_a_folder_with_other_files_is_refused_and_left_alone(tmp_path):
    app, new = tmp_path / "app", tmp_path / "v1"
    _write(app, {"mine.txt": "mine"})
    _write(new, {"pyproject.toml": "x"})
    done = _run_function("Install-Code", f"Install-Code '{new}' '{app}'")
    assert done.returncode != 0
    assert "already holds other files" in done.stderr
    assert _files(app) == {"mine.txt": "mine"}


@on_windows
def test_a_download_with_the_wrong_checksum_is_refused_and_removed(tmp_path):
    source, got = tmp_path / "tool.zip", tmp_path / "got.zip"
    source.write_bytes(b"tool")
    good = hashlib.sha256(b"tool").hexdigest()
    call = "Get-CheckedFile 'the tool' '{}' '{}' '{}'"
    done = _run_function("Get-CheckedFile", call.format(source.as_uri(), got, good))
    assert done.returncode == 0, done.stderr
    assert got.read_bytes() == b"tool"
    bad = _run_function("Get-CheckedFile", call.format(source.as_uri(), got, "0" * 64))
    assert bad.returncode != 0
    assert "SHA-256" in bad.stderr
    assert not got.exists()


def test_every_tool_download_is_checked_against_a_checksum():
    # The code itself comes from the same place as this script, so it has no other checksum.
    direct = re.findall(r"Invoke-WebRequest -.*", TEXT)
    allowed = ("https://github.com/$Repo/archive/", "-Uri $uri -OutFile", '"$FfmpegZip.sha256"')
    assert [line for line in direct if not any(part in line for part in allowed)] == []
    assert re.search(r"\$UvSha256 = '[0-9a-f]{64}'", TEXT)


def test_the_desk_starter_works_in_a_folder_with_any_letters_in_its_name():
    # desk.cmd is written as ASCII, so a path such as C:\Users\José would be broken in it. It
    # names its Python from its own place instead.
    starter = TEXT[TEXT.index("$lines = @(") : TEXT.index("Set-Content -Path $launcher")]
    assert starter.count(r"%~dp0.venv\Scripts\python.exe") == 2
    assert "$" not in starter.removeprefix("$lines")


def _junction(link: Path, target: Path) -> None:
    import _winapi

    link.parent.mkdir(parents=True, exist_ok=True)
    _winapi.CreateJunction(str(target), str(link))


@on_windows
def test_a_shipped_file_the_user_edited_is_set_aside(tmp_path):
    app = _install(tmp_path, "v1", {"city/city.json": "v1", "src/a.py": "v1"})
    _write(app, {"city/city.json": "my edit"})
    _install(tmp_path, "v2", {"city/city.json": "v2", "src/a.py": "v2"})
    assert _files(app)["city/city.json"] == "v2"
    (aside,) = tmp_path.glob("app-before-*")
    assert _files(aside) == {"city/city.json": "my edit"}


@on_windows
def test_a_file_of_the_user_named_like_a_new_folder_is_set_aside(tmp_path):
    app = _install(tmp_path, "v1", {})
    _write(app, {"new": "mine"})
    _install(tmp_path, "v2", {"new/f.py": "v2"})
    assert _files(app)["new/f.py"] == "v2"
    (aside,) = tmp_path.glob("app-before-*")
    assert _files(aside) == {"new": "mine"}


@on_windows
def test_a_reinstall_never_goes_through_a_link(tmp_path):
    app = _install(tmp_path, "v1", {"city/city.json": "v1"})
    outside = tmp_path / "outside"
    _write(outside, {"city.json": "v1", "other.txt": "mine"})
    shutil.rmtree(app / "city")
    _junction(app / "city", outside)
    _install(tmp_path, "v2", {"city/city.json": "v2"})
    # The file outside has the shipped words, so only the link rule keeps it.
    assert _files(outside) == {"city.json": "v1", "other.txt": "mine"}
    assert (app / "city" / "city.json").read_text(encoding="utf-8") == "v2"
    assert not (app / "city").is_junction()


@on_windows
def test_a_file_list_without_checksums_still_works(tmp_path):
    app = _install(tmp_path, "v1", {"src/old.py": "v1", "src/same.py": "same"})
    names = ["pyproject.toml", r".hidden\x", r"src\old.py", r"src\same.py"]
    (app / ".installed-files.txt").write_text("\n".join(names), encoding="utf-8")
    _install(tmp_path, "v2", {"src/same.py": "same"})
    assert set(_files(app)) == {"pyproject.toml", ".hidden/x", "src/same.py"}
    # Nobody can tell whether these were edited, so they are kept beside the app.
    (aside,) = tmp_path.glob("app-before-*")
    assert _files(aside) == {".hidden/x": "v1", "src/old.py": "v1"}


@on_windows
def test_an_upgrade_of_an_old_install_that_was_cut_off_can_go_on(tmp_path):
    app, new = tmp_path / "app", tmp_path / "v2"
    old = {"pyproject.toml": 'name = "civiccast-brief"', "a.py": "old", "uv.lock": "old"}
    _write(app, old)
    _write(new, {"pyproject.toml": 'name = "civiccast-brief"', "a.py": "v2"})
    call = f"Install-Code '{new}' '{app}'"
    lock = f"$held = [IO.File]::Open('{app / 'uv.lock'}', 'Open', 'Read', 'None')"
    assert _run_function("Install-Code", f"{lock}\n{call}").returncode != 0
    done = _run_function("Install-Code", call)
    assert done.returncode == 0, done.stderr
    assert _files(app)["a.py"] == "v2"
    kept = [_files(aside) for aside in tmp_path.glob("app-before-*")]
    assert {name: text for files in kept for name, text in files.items()} == old
