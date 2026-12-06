"""ops/weekly-city.ps1 passes a redo to the command the program reads.

The script is PowerShell, so a flag rename would only show when the scheduled task runs. These
tests read the flags out of the script and give them to the real parser.
"""

from __future__ import annotations

import re
from pathlib import Path

from civiccast_brief.weekly import __main__ as weekly

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "ops" / "weekly-city.ps1"
TEXT = SCRIPT.read_text(encoding="utf-8")


def test_the_script_takes_a_redo_video_list():
    assert re.search(r"\[string\[\]\]\$Redo", TEXT), "weekly-city.ps1 lost its -Redo parameter"


def test_a_redo_is_passed_to_the_weekly_run():
    assert "'--redo', $video" in TEXT
    assert "'--first', $firstDay" in TEXT and "'--last', $lastDay" in TEXT


def test_the_weekly_parser_reads_the_redo_and_date_flags():
    args = weekly.build_parser().parse_args(
        [
            "run",
            "--city",
            "cities/boulder",
            "--work",
            "runs/weekly",
            "--db",
            "desk.db",
            "--redo",
            "K6gqRL2wH5s",
            "--first",
            "2026-12-01",
            "--last",
            "2026-12-01",
        ]
    )
    assert args.redo == ["K6gqRL2wH5s"]
    assert (args.first.isoformat(), args.last.isoformat()) == ("2026-12-01", "2026-12-01")


def test_the_script_still_uploads_and_deploys_after_the_run():
    assert "wrangler r2 object put" in TEXT
    assert "wrangler pages deploy" in TEXT
