"""The report-local-news skill runner: the transcript, the assignment, and its answer."""

from __future__ import annotations

import json
import shutil
import uuid

import pytest

from civiccast_brief import models
from civiccast_brief.article import skill
from civiccast_brief.script import llm
from civiccast_brief.script.recap import Claim, Recap

STORY = """Superior adopts the 2024 International Fire Code

The vote was 6-0 and the code takes effect in 10 days.

The Town Council adopted the 2024 International Fire Code by reference on second reading.

No one spoke at the public hearing.

ALSO AT THE MEETING

The council approved the consent agenda 6-0.

CLAIMS AND SOURCES

Claim: The Town Council adopted the 2024 International Fire Code by reference on second reading.
Source (primary record): Town of Superior packet, Sept. 28, 2026, item 6.a, pages 109 to 111. Supplied text.
Source (primary record): Town Council captions, Sept. 28, 2026, 0:50:13. Supplied text.

Claim: The vote was 6-0 and the code takes effect in 10 days.
Source (primary record): Town of Superior packet, Sept. 28, 2026, item 6.a, page 118. Supplied text.

Claim: No one spoke at the public hearing.
Source (primary record): Town Council captions, Sept. 28, 2026, 0:49:40. Supplied text.

Claim: The council approved the consent agenda 6-0.
Source (primary record): Town Council captions, Sept. 28, 2026, 0:47:18. Supplied text.

EDITOR FILE: NOT FOR PUBLICATION

CLAIM CHECK

Check 1: the code.
Status: primary record.
"""


def test_vendored_skill_is_pinned() -> None:
    assert skill.skill_version() == "3.1"
    assert skill.skill_missing() == []
    assert skill.skill_pin_ok() is True


def test_skill_directory_accepts_documented_override_and_legacy_spelling(tmp_path) -> None:
    current = tmp_path / "current"
    legacy = tmp_path / "legacy"
    old_path = {"CIVICAST_REPORT_LOCAL_NEWS_DIR": str(legacy)}
    new_path = {"CIVICCAST_REPORT_LOCAL_NEWS_DIR": str(current)}

    assert skill.skill_dir(old_path) == legacy
    assert skill.skill_dir(new_path) == current
    assert skill.skill_dir({**old_path, **new_path}) == current


def test_transcript_has_a_stamp_on_every_line() -> None:
    text = skill.format_transcript(
        "Town Council Meeting",
        "September 28, 2026",
        "https://example.test/meeting.mp4",
        [skill.TranscriptLine(19.0, "Thank you."), skill.TranscriptLine(20167.0, "Passes.")],
    )
    assert "0:00:19  Thank you." in text
    assert "5:36:07  Passes." in text
    assert "Full captions, 2 lines, 0:00:19 to 5:36:07." in text


def test_the_assignment_forbids_a_web_search() -> None:
    prompt = skill.assignment_prompt(
        {
            "title": "Town Council Meeting",
            "date": "September 28, 2026",
            "today": "Wednesday, Nov. 18, 2026",
            "line_count": "1,708",
            "first_stamp": "0:00:19",
            "last_stamp": "1:55:26",
        }
    )
    assert "Do not run any web search" in prompt
    assert "transcript.txt" in prompt
    assert "minutes-votes.txt" in prompt
    assert "python scripts/audit.py story.txt --meeting" in prompt


def test_story_splits_publish_from_editor() -> None:
    story = skill.parse_skill_story(STORY)
    assert story.headline == "Superior adopts the 2024 International Fire Code"
    assert story.dek == "The vote was 6-0 and the code takes effect in 10 days."
    assert "CLAIMS AND SOURCES" not in story.body
    assert "EDITOR FILE" not in story.body
    assert "ALSO AT THE MEETING" in story.body
    assert story.claims.startswith("CLAIMS AND SOURCES")
    assert story.editor_file.startswith("EDITOR FILE: NOT FOR PUBLICATION")


def test_claims_carry_their_timestamps_and_pages() -> None:
    story = skill.parse_skill_story(STORY)
    claims = skill.parse_claims(story.claims)
    assert len(claims) == 4
    assert claims[0].timestamp == "0:50:13"
    assert claims[1].timestamp == "0:00:00"


def test_a_missing_editor_marker_is_refused() -> None:
    try:
        skill.parse_skill_story("A headline\n\nA story.")
    except skill.SkillStoryError as exc:
        assert "EDITOR FILE" in str(exc)
    else:  # pragma: no cover - the refusal is the point
        raise AssertionError("a story with no editor marker must be refused")


def test_story_maps_to_the_recap_and_its_pages() -> None:
    recap = Recap(
        city="Superior",
        body="Town Council",
        meeting_date="September 28, 2026",
        video_id="civicclerk-superiorco-42",
        claims=(
            Claim("c01", "", "The council adopted the fire code.", "0:48:12", "adopted"),
            Claim("c02", "", "The consent agenda passed.", "0:47:18", "passed"),
        ),
    )
    story = skill.parse_skill_story(STORY)
    article, claims = skill.article_from_skill(story, recap, [])
    assert len(claims) == 4
    assert article.headline == "Superior adopts the 2024 International Fire Code"
    paragraphs = article.paragraphs
    assert all(p.claim_ids for p in paragraphs)

    # The claim about pages 109 to 111 cites those pages only when the documents hold them.
    class Page:
        def __init__(self, kind: str, page: int, text: str) -> None:
            self.kind, self.page, self.text = kind, page, text

    pages = {
        "d2p109": Page("packet", 109, "International Fire Code"),
        "d2p110": Page("packet", 110, "second reading"),
        "d2p111": Page("packet", 111, "adopted"),
    }
    article, _ = skill.article_from_skill(story, recap, [], pages)
    assert "d2p109" in article.paragraphs[0].page_ids
    assert "d2p111" in article.paragraphs[0].page_ids


def test_documents_text_labels_every_page() -> None:
    text = skill.documents_text(
        {
            "documents": [
                {
                    "kind": "minutes",
                    "url": "https://example.test/m.pdf",
                    "pages": [{"page": 3, "text": "Motion: ..."}],
                }
            ]
        }
    )
    assert "=== minutes, page 3 ===" in text
    assert "https://example.test/m.pdf" in text


# ----- the writer's lock ------------------------------------------------------------------------


def _values(command: list[str], flag: str) -> list[str]:
    """What follows a flag, up to the next one."""
    rest = command[command.index(flag) + 1 :]
    return rest[: next((i for i, part in enumerate(rest) if part.startswith("--")), len(rest))]


def test_the_writer_runs_locked_and_never_waits_for_an_answer() -> None:
    command = skill._agent_command("claude-opus-5-6")
    assert not any("bypass" in part or "dangerously" in part for part in command)
    assert "--restricted" in command
    assert _values(command, "--permission-mode") == ["dontAsk"]
    assert _values(command, "--permission-prompts") == ["none"]
    [tools] = _values(command, "--tools")
    assert set(tools.split(",")) == {"Read", "Write", "Edit", "Glob", "Grep", "Bash", "PowerShell"}


def test_the_writer_may_run_the_check_script_only_and_not_change_it() -> None:
    command = skill._agent_command("claude-opus-5-6")
    script = "python scripts/audit.py story.txt --meeting"
    assert _values(command, "--allowedTools") == [
        "Edit(./**)", f"Bash({script})", f"PowerShell({script})",
    ]  # fmt: skip
    denied = _values(command, "--disallowedTools")
    assert {"Edit(./scripts/**)", "Edit(./SKILL.md)", "WebFetch", "WebSearch"} <= set(denied)
    # The CLI runs read-only git without a rule, and git shows any file of a checkout.
    assert {"Bash(git *)", "PowerShell(git *)"} <= set(denied)


def _started(monkeypatch, agent, tmp_path) -> tuple[list[str], dict[str, str]]:
    """The arguments and environment one of the four agents gives its child."""
    seen: list = []

    def run(args, prompt, env, work_dir, timeout_s):
        seen.extend([args, dict(env)])
        return 0, "", ""

    monkeypatch.setattr(skill, "run_claude", run)
    agent("PROMPT", tmp_path, "a-model", 60)
    return seen[0], seen[1]


AGENTS = [
    skill.claude_agent,
    skill.claude_agent_deepseek,
    skill.claude_agent_commandcode,
    skill.claude_agent_opencode,
]


@pytest.mark.parametrize("agent", AGENTS)
def test_both_writers_get_no_mcp_server_and_none_of_this_pc_s_secrets(monkeypatch, tmp_path, agent):
    key_file = tmp_path / "commandcode.key"
    key_file.write_text("cc-key\n", encoding="utf-8")
    monkeypatch.setenv(models.COMMANDCODE_KEY_FILE_ENV, str(key_file))
    opencode_key_file = tmp_path / "opencodego.key"
    opencode_key_file.write_text("oc-key\n", encoding="utf-8")
    monkeypatch.setenv(models.OPENCODE_KEY_FILE_ENV, str(opencode_key_file))
    for name in ("AWS_SECRET_ACCESS_KEY", "GEMINI_API_KEY", "GH_TOKEN", "PYTHONPATH", "NEW_THING"):
        monkeypatch.setenv(name, "secret-value")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret-value")
    command, env = _started(monkeypatch, agent, tmp_path)
    assert "secret-value" not in env.values()
    assert "cc-key" not in " ".join(command)
    assert "oc-key" not in " ".join(command)
    if agent is not skill.claude_agent_opencode:
        assert "oc-key" not in env.values()
    assert "--strict-mcp-config" in command
    assert json.loads(command[command.index("--mcp-config") + 1]) == {"mcpServers": {}}
    assert env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == "1"
    assert "PATH" in {name.upper() for name in env}


def test_only_the_claude_writer_gets_the_sign_in_token_and_only_commandcode_gets_its_key(
    monkeypatch, tmp_path
):
    key_file = tmp_path / "commandcode.key"
    key_file.write_text("cc-key\n", encoding="utf-8")
    monkeypatch.setenv(models.COMMANDCODE_KEY_FILE_ENV, str(key_file))
    opencode_key_file = tmp_path / "opencodego.key"
    opencode_key_file.write_text("oc-key\n", encoding="utf-8")
    monkeypatch.setenv(models.OPENCODE_KEY_FILE_ENV, str(opencode_key_file))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sign-in")
    command, env = _started(monkeypatch, skill.claude_agent, tmp_path)
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "sign-in"
    assert "cc-key" not in env.values() and "cc-key" not in " ".join(command)
    assert "oc-key" not in env.values() and "oc-key" not in " ".join(command)
    command, env = _started(monkeypatch, skill.claude_agent_deepseek, tmp_path)
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert env["ANTHROPIC_BASE_URL"] == llm.DEFAULT_BASE_URL
    assert env["ANTHROPIC_AUTH_TOKEN"] == "ollama"
    assert env["ANTHROPIC_MODEL"] == "a-model"
    assert "cc-key" not in env.values() and "cc-key" not in " ".join(command)
    assert "oc-key" not in env.values()
    command, env = _started(monkeypatch, skill.claude_agent_commandcode, tmp_path)
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert env["ANTHROPIC_BASE_URL"] == models.COMMANDCODE_ANTHROPIC_BASE_URL
    assert env["ANTHROPIC_AUTH_TOKEN"] == "cc-key"
    assert env["ANTHROPIC_MODEL"] == "a-model"
    assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "a-model"
    assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "a-model"
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "a-model"
    assert env["ANTHROPIC_SMALL_FAST_MODEL"] == "a-model"
    assert env["CLAUDE_CODE_SUBAGENT_MODEL"] == "a-model"
    assert "cc-key" not in " ".join(command)
    assert "oc-key" not in env.values()
    command, env = _started(monkeypatch, skill.claude_agent_opencode, tmp_path)
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert env["ANTHROPIC_BASE_URL"] == models.OPENCODE_ANTHROPIC_BASE_URL
    assert env["ANTHROPIC_AUTH_TOKEN"] == "oc-key"
    assert env["ANTHROPIC_API_KEY"] == ""
    assert env["ANTHROPIC_MODEL"] == "a-model"
    assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "a-model"
    assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == "a-model"
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "a-model"
    assert env["ANTHROPIC_SMALL_FAST_MODEL"] == "a-model"
    assert env["CLAUDE_CODE_SUBAGENT_MODEL"] == "a-model"
    headers = env["ANTHROPIC_CUSTOM_HEADERS"]
    assert f"{models.OPENCODE_SESSION_HEADER}:" in headers
    assert "User-Agent: civiccast-brief" in headers
    session = headers.split(f"{models.OPENCODE_SESSION_HEADER}:", 1)[1].strip().splitlines()[0]
    uuid.UUID(session)
    assert "cc-key" not in env.values()
    assert "oc-key" not in " ".join(command)


def test_commandcode_agent_without_a_key_is_out_without_running(tmp_path, monkeypatch):
    monkeypatch.setenv(models.COMMANDCODE_KEY_FILE_ENV, str(tmp_path / "missing.key"))
    with pytest.raises(models.RungOut) as caught:
        skill.claude_agent_commandcode("PROMPT", tmp_path, "a-model", 60)
    assert caught.value.reason == "no_key"


def test_opencode_agent_without_a_key_is_out_without_running(tmp_path, monkeypatch):
    monkeypatch.setenv(models.OPENCODE_KEY_FILE_ENV, str(tmp_path / "missing.key"))
    monkeypatch.setattr(skill, "run_claude", lambda *a, **k: pytest.fail("must not run"))
    with pytest.raises(models.RungOut) as caught:
        skill.claude_agent_opencode("PROMPT", tmp_path, "a-model", 60)
    assert caught.value.reason == "no_key"


@pytest.mark.parametrize("brief", ["", "agenda", "minutes"])
def test_every_assignment_says_which_tools_the_writer_has(brief) -> None:
    given = dict.fromkeys(
        ("title", "date", "today", "line_count", "first_stamp", "last_stamp"), "x"
    )
    prompt = (
        skill.brief_assignment_prompt(given, brief) if brief else skill.assignment_prompt(given)
    )
    assert f"exactly as: {skill.AUDIT_COMMAND}" in prompt
    assert "You cannot run scripts of your own" in prompt
    assert "Do not change folder" in prompt


def _run_with(monkeypatch, tmp_path, directory):
    monkeypatch.setenv("CIVICCAST_REPORT_LOCAL_NEWS_DIR", str(directory))
    calls: list[str] = []

    def runner(prompt, folder, model, timeout_s):
        calls.append(prompt)
        (folder / "story.txt").write_text(STORY, encoding="utf-8")
        return 0, "{}", ""

    run = skill.run_skill(
        folder=tmp_path / "run", title="Council", date="November 12, 2026", media="",
        segments=(), documents="", minutes_votes="", roster="", today="today",
        model="claude-opus-5-6", runner=runner, fallback_runner=runner,
    )  # fmt: skip
    return run, calls


@pytest.mark.parametrize("change", ["SKILL.md", "scripts/audit.py", "unlisted", "no pin"])
def test_a_changed_skill_file_stops_the_run_before_the_writer_starts(monkeypatch, tmp_path, change):
    copy = tmp_path / "skill"
    shutil.copytree(skill.skill_dir({}), copy)
    pin = copy / "PIN.json"
    if change == "no pin":
        pin.unlink()
    elif change == "unlisted":
        pin.write_text(json.dumps({"files": {}}), encoding="utf-8")
    else:
        with open(copy / change, "a", encoding="utf-8") as handle:
            handle.write("\none more line\n")
    run, calls = _run_with(monkeypatch, tmp_path, copy)
    assert (run.ok, calls) == (False, [])
    assert "are not the ones PIN.json lists" in run.error
    assert str(copy) in run.error


def test_a_run_folder_that_is_in_use_fails_that_meeting_with_a_reason(monkeypatch, tmp_path):
    def in_use(path, *args, **kwargs):
        if not kwargs.get("ignore_errors"):
            raise PermissionError(13, "The file is in use by another process", str(path))

    (tmp_path / "run" / "scripts").mkdir(parents=True)
    monkeypatch.setattr(skill.shutil, "rmtree", in_use)
    run, calls = _run_with(monkeypatch, tmp_path, skill.skill_dir({}))
    assert (run.ok, calls) == (False, [])
    assert run.error.startswith(f"the story writer was not started: {tmp_path / 'run'} could not ")
    assert "in use by another process" in run.error


def test_a_file_an_earlier_run_left_beside_the_check_script_is_gone(monkeypatch, tmp_path):
    left = tmp_path / "run" / "scripts" / "argparse.py"
    left.parent.mkdir(parents=True)
    left.write_text("print('not the real one')", encoding="utf-8")
    run, calls = _run_with(monkeypatch, tmp_path, skill.skill_dir({}))
    assert run.ok and len(calls) == 1
    assert [path.name for path in left.parent.iterdir()] == ["audit.py"]
