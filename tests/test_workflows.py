"""What the GitHub workflows run on, and whose code they run."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def _starts_ci(changed: str) -> list[bool]:
    """Whether a change to one file starts CI, for the push and the pull request filter.

    GitHub reads ``paths`` from the top; the last pattern that matches decides."""
    text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    answers = []
    for block in re.findall(r"^    paths:\n((?:      .*\n)+)", text, re.MULTILINE):
        runs = False
        for pattern in re.findall(r"^      - '(.+)'$", block, re.MULTILINE):
            wanted = pattern.removeprefix("!")
            # "**/" also matches no folder at all.
            regex = re.escape(wanted).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*")
            if re.fullmatch(regex.replace(r"\*", "[^/]*"), changed):
                runs = not pattern.startswith("!")
        answers.append(runs)
    return answers


@pytest.mark.parametrize(
    "changed",
    ["report-local-news/SKILL.md", "src/civiccast_brief/models.py", "install.ps1", "uv.lock"],
)
def test_a_code_change_starts_ci(changed):
    assert _starts_ci(changed) == [True, True]


@pytest.mark.parametrize(
    "changed",
    ["README.md", "docs/user-manual.md", "docs/img/desk.png", "website/index.html", "LICENSE"],
)
def test_a_docs_change_starts_no_ci(changed):
    assert _starts_ci(changed) == [False, False]


def test_every_action_is_pinned_to_a_commit_with_its_version_beside_it():
    uses = [
        line.strip()
        for path in WORKFLOWS.glob("*.yml")
        for line in path.read_text(encoding="utf-8").splitlines()
        if re.match(r"\s*(?:- )?uses:", line)
    ]
    assert uses
    loose = [u for u in uses if not re.search(r"@[0-9a-f]{40} # v\d+\.\d+\.\d+$", u)]
    assert loose == []
