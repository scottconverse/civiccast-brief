"""ops\\backup-brief.ps1 backs up every city and the desk accounts, and says so when it cannot."""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "ops" / "backup-brief.ps1"
#: The scheduled task may use either: PowerShell 7, or the Windows PowerShell 5.1 of every PC.
SHELLS = [name for name in ("pwsh", "powershell") if shutil.which(name)]

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not SHELLS,
    reason="ops\\backup-brief.ps1 is a Windows PowerShell script",
)


def _database(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS t (v TEXT)")
        conn.execute("DELETE FROM t")
        conn.execute("INSERT INTO t VALUES (?)", (value,))


def _value(path: Path) -> str:
    with closing(sqlite3.connect(path)) as conn:
        return str(conn.execute("SELECT v FROM t").fetchone()[0])


class Box:
    """A run PC's folders, small."""

    def __init__(self, root: Path, shell: str) -> None:
        self.shell = shell
        self.source = root / "scratch"
        self.dest = root / "backups"
        self.accounts = root / "accounts" / "desk.db"
        self.erie = self.source / "weekly-erie"
        self.source.mkdir()
        _database(self.erie / "desk.db", "erie")
        (self.erie / "story.txt").write_text("first", encoding="utf-8")
        _database(self.accounts, "accounts")

    def command(self, *more: str) -> list[str]:
        paths = {
            "-Source": self.source,
            "-Dest": self.dest,
            "-AccountsDb": self.accounts,
            "-Python": sys.executable,
        }
        args = [str(part) for pair in paths.items() for part in pair]
        shell = [self.shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
        return [*shell, "-File", str(SCRIPT), *args, *more]

    def run(self, *more: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            self.command(*more),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            env=dict(os.environ),
        )

    @property
    def day(self) -> Path:
        [folder] = [p for p in (self.dest / "daily").iterdir() if not p.name.startswith(".")]
        datetime.strptime(folder.name, "%Y-%m-%d")
        return folder

    @property
    def result(self) -> str:
        return (self.dest / "last-result.txt").read_text(encoding="utf-8").strip()


@pytest.fixture(params=SHELLS)
def box(tmp_path: Path, request: pytest.FixtureRequest) -> Box:
    root = tmp_path / "CivicCast Brief"  # the real accounts folder has a space in it
    root.mkdir()
    return Box(root, request.param)


def test_every_city_and_the_accounts_are_backed_up(box: Box) -> None:
    added = box.source / "ward"  # the layout of a city added on the desk
    (added / "city").mkdir(parents=True)
    (added / "city" / "city.json").write_text("{}", encoding="utf-8")
    _database(added / "desk.db", "ward")
    (box.source / "backup").mkdir()

    done = box.run()

    assert done.returncode == 0, done.stdout + done.stderr
    assert box.result.startswith("OK ")
    assert {p.name for p in box.day.iterdir()} == {"weekly-erie", "ward", "accounts"}
    assert _value(box.day / "weekly-erie" / "desk.db") == "erie"
    assert _value(box.day / "ward" / "desk.db") == "ward"
    assert (box.day / "ward" / "city" / "city.json").is_file()
    assert _value(box.day / "accounts" / "desk.db") == "accounts"


def test_a_second_run_replaces_the_day_only_when_it_worked(box: Box) -> None:
    assert box.run().returncode == 0
    (box.erie / "story.txt").write_text("second", encoding="utf-8")
    assert box.run().returncode == 0
    assert (box.day / "weekly-erie" / "story.txt").read_text(encoding="utf-8") == "second"

    (box.erie / "desk.db").write_bytes(b"this is not a database" * 100)
    (box.erie / "story.txt").write_text("third", encoding="utf-8")
    broken = box.run()

    assert broken.returncode == 1
    assert box.result.startswith("FAIL ") and "weekly-erie" in box.result
    assert _value(box.day / "weekly-erie" / "desk.db") == "erie"
    assert (box.day / "weekly-erie" / "story.txt").read_text(encoding="utf-8") == "second"


def test_a_failed_first_run_keeps_what_it_has_and_a_good_one_replaces_it(box: Box) -> None:
    good = (box.erie / "desk.db").read_bytes()
    (box.erie / "desk.db").write_bytes(b"this is not a database" * 100)
    assert box.run().returncode == 1
    assert _value(box.day / "accounts" / "desk.db") == "accounts"
    assert (box.day / "INCOMPLETE.txt").is_file()

    (box.erie / "desk.db").write_bytes(good)
    assert box.run().returncode == 0
    assert not (box.day / "INCOMPLETE.txt").exists()
    assert _value(box.day / "weekly-erie" / "desk.db") == "erie"
    assert [p.name for p in (box.dest / "daily").iterdir()] == [box.day.name]


def test_a_run_stopped_during_the_swap_loses_nothing(box: Box) -> None:
    assert box.run().returncode == 0
    day = box.day
    day.rename(day.with_name(f".old-{day.name}"))
    (day.with_name(f".partial-{day.name}")).mkdir()
    (box.erie / "desk.db").write_bytes(b"this is not a database" * 100)

    assert box.run().returncode == 1
    assert _value(box.day / "weekly-erie" / "desk.db") == "erie"


def test_no_city_is_a_failed_backup(box: Box) -> None:
    shutil.rmtree(box.erie)
    assert box.run().returncode == 1
    assert box.result.startswith("FAIL ") and "no city folders" in box.result


def test_missing_accounts_are_a_failed_backup(box: Box) -> None:
    box.accounts.unlink()
    assert box.run().returncode == 1
    assert box.result.startswith("FAIL ") and "desk accounts" in box.result
    assert _value(box.day / "weekly-erie" / "desk.db") == "erie"


def test_a_dry_run_writes_nothing(box: Box) -> None:
    done = box.run("-DryRun")
    assert done.returncode == 0, done.stderr
    assert "weekly-erie" in done.stdout and str(box.accounts) in done.stdout
    assert not box.dest.exists()


def test_a_backup_that_copies_nothing_is_recorded_as_failed(box: Box) -> None:
    shutil.rmtree(box.erie)
    box.accounts.unlink()
    box.dest.mkdir()
    (box.dest / "last-result.txt").write_text("OK 2026-12-24 23:00 800", encoding="utf-8")

    done = box.run()

    assert done.returncode == 1
    assert box.result.startswith("FAIL ") and "no city folders" in box.result
    assert "Backup finish" in (box.dest / "backup.log").read_text(encoding="utf-8")


def test_an_error_nobody_planned_for_is_recorded_as_failed(box: Box) -> None:
    (box.dest / "daily").mkdir(parents=True)
    (box.dest / "last-result.txt").write_text("OK 2026-12-24 23:00 800", encoding="utf-8")
    (box.dest / "backup.log").mkdir()  # the log cannot be written

    assert box.run().returncode == 1
    assert box.result.startswith("FAIL ") and "backup.log" in box.result


def _copies(box: Box, incomplete: set[date]) -> tuple[date, set[date]]:
    """A folder for each of the last 100 days, those in ``incomplete`` marked so; then one run.
    Returns today and the days that are left."""
    today = date.today()
    for back in range(1, 101):
        day = today - timedelta(days=back)
        folder = box.dest / "daily" / day.isoformat()
        folder.mkdir(parents=True)
        (folder / "x").write_text("x", encoding="utf-8")
        if day in incomplete:
            (folder / "INCOMPLETE.txt").write_text("Failed: weekly-erie", encoding="utf-8")
    assert box.run().returncode == 0
    return today, {date.fromisoformat(p.name) for p in (box.dest / "daily").iterdir()}


def test_an_incomplete_copy_is_never_a_months_keeper(box: Box) -> None:
    today = date.today()
    firsts = {day for back in range(1, 101) if (day := today - timedelta(days=back)).day == 1}
    old = {day for day in firsts if (today - day).days > 31}
    _, left = _copies(box, incomplete=old)
    assert old and not old & left
    assert {day + timedelta(days=1) for day in old} <= left


def test_incomplete_copies_take_no_place_among_the_newest_good_ones(box: Box) -> None:
    today = date.today()
    recent = {today - timedelta(days=back) for back in range(1, 6)}
    _, left = _copies(box, incomplete=recent)
    # Today's and the 29 good ones before the five incomplete, which are still the newest there is.
    assert {today - timedelta(days=back) for back in range(35)} <= left


def test_a_second_backup_leaves_the_running_one_alone_and_a_dead_one_blocks_nobody(
    box: Box,
) -> None:
    assert box.run().returncode == 0
    before = box.result
    partial = box.day.with_name(f".partial-{box.day.name}")
    partial.mkdir()
    lock = str(box.dest / ".backup.lock").replace("'", "''")
    hold = f"$f = [IO.File]::Open('{lock}', 'OpenOrCreate', 'ReadWrite', 'None'); 'held'; sleep 60"
    running = subprocess.Popen(
        [box.shell, "-NoProfile", "-NonInteractive", "-Command", hold],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert running.stdout is not None and running.stdout.readline().strip() == "held"
        second = box.run()
        assert second.returncode == 1
        assert "another backup is running" in second.stdout
        assert partial.is_dir() and box.result == before
    finally:
        running.kill()
        running.wait()

    assert (box.dest / ".backup.lock").exists()
    assert box.run().returncode == 0
    assert not partial.exists()


def test_two_backups_at_once_leave_one_whole_copy(box: Box) -> None:
    for number in range(300):
        (box.erie / f"{number}.txt").write_text("x", encoding="utf-8")
    both = [
        subprocess.Popen(box.command(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(2)
    ]
    for process in both:
        process.communicate(timeout=120)
    assert 0 in [process.returncode for process in both]
    assert box.result.startswith("OK ")
    assert len(list((box.day / "weekly-erie").iterdir())) == 302
    assert [p.name for p in (box.dest / "daily").iterdir()] == [box.day.name]
