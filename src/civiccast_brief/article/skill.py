"""Run Scott's report-local-news skill as the meeting writer, the TownReporter way.

TownReporter writes a meeting story by running one agent in its own folder: the
skill's ``SKILL.md`` is copied in, the whole meeting is typed out as
``transcript.txt`` with a time stamp on every caption, and the agent writes
``story.txt``. This module is the Python half of that design
(``meeting-skill-writer.ts``): the folder, the transcript, the assignment, and
the split of the agent's answer into the part a reader sees and the part only an
editor sees.

Differences from TownReporter, all because CivicCast Brief already holds the
record: the agenda, packet and minutes text are written into the run folder
(``documents.txt``) instead of the agent fetching them, and the official votes
the minutes record are written beside them (``minutes-votes.txt``). The
assignment therefore forbids a web search outright.

The skill is vendored at the repository root (``report-local-news/``) with its
version and file hashes pinned in ``PIN.json``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from civiccast_brief import models
from civiccast_brief.models import (
    NO_MCP_ARGS,
    SIGN_IN_TOKEN,
    ModelCallError,
    agent_env,
    error_text,
    run_claude,
)
from civiccast_brief.script.recap import Recap, seconds_of

#: The files a usable skill folder must hold.
REQUIRED_FILES = ("SKILL.md", "scripts/audit.py")
#: The marker that ends the publish block.
EDITOR_FILE_MARKER = "EDITOR FILE: NOT FOR PUBLICATION"
CLAIMS_HEADING = "CLAIMS AND SOURCES"
#: The topic of a claim that comes from the story's own CLAIMS AND SOURCES.
STORY_CLAIM = "the story's own claim"
#: One agent run may not take longer than this (TownReporter D200: 45 minutes).
RUN_TIMEOUT_S = 45 * 60


def skill_dir(env: Mapping[str, str] | None = None) -> Path:
    """The vendored skill: ``$CIVICCAST_REPORT_LOCAL_NEWS_DIR``, else the repo's copy."""
    values = os.environ if env is None else env
    configured = values.get("CIVICCAST_REPORT_LOCAL_NEWS_DIR", "").strip()
    if not configured:
        configured = values.get("CIVICAST_REPORT_LOCAL_NEWS_DIR", "").strip()
    if configured:
        return Path(configured)
    # src/civiccast_brief/article/skill.py -> the repository root.
    return Path(__file__).resolve().parents[3] / "report-local-news"


def skill_missing(directory: Path | None = None) -> list[str]:
    base = directory or skill_dir()
    return [name for name in REQUIRED_FILES if not (base / name).is_file()]


def _versions(text: str) -> list[str]:
    found = re.findall(r"^REPORT LOCAL NEWS,\s*v(\d+(?:\.\d+)*)", text, re.MULTILINE)
    found += [
        m.group(1)
        for m in re.finditer(r"^v(\d+(?:\.\d+)*)\s+(?:changes|adds)\b", text, re.MULTILINE)
    ]
    return found


def _compare(a: str, b: str) -> int:
    left = [int(part) for part in a.split(".")]
    right = [int(part) for part in b.split(".")]
    for index in range(max(len(left), len(right))):
        diff = (left[index] if index < len(left) else 0) - (
            right[index] if index < len(right) else 0
        )
        if diff:
            return diff
    return 0


def skill_version(directory: Path | None = None) -> str:
    """The highest version the vendored SKILL.md declares ("3.1"), or ""."""
    path = (directory or skill_dir()) / "SKILL.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    found = _versions(text)
    return max(found, key=lambda v: [int(p) for p in v.split(".")]) if found else ""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def skill_pin_ok(directory: Path | None = None) -> bool:
    """True when PIN.json lists every file a run uses and each one is as it says."""
    base = directory or skill_dir()
    try:
        pin = json.loads((base / "PIN.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    files = pin.get("files") or {}
    return set(REQUIRED_FILES) <= set(files) and all(
        (base / name).is_file() and _sha256(base / name) == digest for name, digest in files.items()
    )


def meeting_stamp(seconds: float) -> str:
    """``5:36:07`` -- hours unpadded, minutes and seconds two digits."""
    whole = max(0, int(seconds))
    return f"{whole // 3600}:{(whole % 3600) // 60:02d}:{whole % 60:02d}"


@dataclass(frozen=True)
class TranscriptLine:
    start: float
    text: str


def format_transcript(title: str, date: str, media: str, segments: Sequence[TranscriptLine]) -> str:
    """One header line naming the meeting, then one stamped line per caption."""
    lines = [f"{meeting_stamp(s.start)}  {' '.join(s.text.split())}" for s in segments]
    first = meeting_stamp(segments[0].start) if segments else "0:00:00"
    last = meeting_stamp(segments[-1].start) if segments else "0:00:00"
    named = title.strip()
    dated = named if (not date.strip() or date.strip() in named) else f"{named} - {date.strip()}"
    where = f" Media {media}." if media else ""
    return "\n".join(
        [
            f"{dated}.{where} Full captions, {len(lines)} lines, {first} to {last}.",
            "",
            *lines,
            "",
        ]
    )


def _tool_lines() -> list[str]:
    """What the writer can do under the lock, so it does not lose time on what is refused."""
    return [
        "## Your tools",
        (
            "- You can read, search, write and edit files in your working folder with your file "
            "tools. SKILL.md and the scripts folder are read-only."
        ),
        (
            f"- The only program you can run is the audit script, exactly as: {AUDIT_COMMAND} "
            "(you may add > audit-final.txt; if that is refused, save the output with Write)."
        ),
        (
            "- You cannot run scripts of your own, any other program, or anything on the web. A "
            "refused call stays refused: do not try it another way. Do not write helper scripts. "
            "Do not change folder: the audit script runs only from your working folder. "
            "Read a long file in parts and write a long file with Write, then Edit."
        ),
        "",
    ]


def assignment_prompt(input: dict[str, str]) -> str:
    """The assignment handed to the agent. The skill is the only rule set."""
    return "\n".join(
        [
            (
                "Your instructions are the file SKILL.md in your working folder. Read ALL of it "
                "first, every line, then follow it exactly. It is the only rule set for this job. "
                f"Today is {input['today']} (America/Denver)."
            ),
            "",
            "## The assignment (what the editor's desk hands you)",
            (
                f"- Cover the whole meeting, comprehensively: {input['title']}, {input['date']}. "
                "Meeting mode."
            ),
            (
                "- The full caption transcript is transcript.txt in your working folder "
                f"({input['line_count']} lines, {input['first_stamp']} to {input['last_stamp']}). "
                "Read all of it, start to end."
            ),
            (
                "- The meeting's own records are in this folder: documents.txt (the agenda, the "
                "packet and the minutes text, page by page) and minutes-votes.txt (every vote the "
                "official minutes record, with its mover, seconder, tally and page). roster.txt "
                "gives every member's name and role in the record's spelling."
            ),
            (
                "- EDITOR SCOPE: SUPPLIED MATERIAL ONLY. Do not run any web search and do not "
                "fetch any other web page, record, packet or outlet; this overrides any research "
                "step in SKILL.md. Everything you may use is in this folder. Write only what the "
                "supplied material supports, and say in the EDITOR FILE what it does not show."
            ),
            "",
            *_tool_lines(),
            "## Output",
            (
                "- Write the full deliverable (both blocks, exactly as the skill lays them out) "
                "to story.txt in your working folder."
            ),
            "- Write the script's final run output to audit-final.txt.",
            (
                "- Write CHECK-FIRST.txt: AT MOST 3 lines, the items an editor must check before "
                "publishing that would do the most harm if wrong, most harmful first. Plain "
                "sentences, one per line. No bullets or numbering. If nothing rises to that "
                "level, write an empty file."
            ),
            (
                "- Write RUN-NOTES.md: which records you opened, what you could not get and why, "
                "the final script result line, and your ranking record line. Last line: RUN-DONE."
            ),
            "",
            "## Limits",
            "- Work only inside your working folder. Do not search the disk.",
            (
                "- Never open or print any .env file, any file with .private in its name, "
                "session.json or auth.json."
            ),
            "- No outreach: send no email or message to anyone. No posting anywhere.",
            (
                "- No questions: nobody can answer. If something is unclear, choose the reading "
                "the skill supports, note it in the EDITOR FILE, and keep going."
            ),
            "",
        ]
    )


def documents_text(data: dict[str, Any]) -> str:
    """Every page of ``documents.json``, labelled so a citation can name it."""
    blocks: list[str] = []
    for document in data.get("documents") or []:
        kind = str(document.get("kind") or "document")
        url = str(document.get("url") or "")
        for page in document.get("pages") or []:
            text = str(page.get("text") or "").strip()
            if not text:
                continue
            blocks.append(f"=== {kind}, page {page.get('page')} ===\nSource: {url}\n{text}\n")
    return "\n".join(blocks)


def roster_text(roster: Any, path: str = "") -> str:
    """The members' names, roles and the record's spelling, one per line."""
    members = getattr(roster, "members", None) or []
    lines = [f"Roster: {path}" if path else "Roster"]
    for member in members:
        role = getattr(member, "role", "") or ""
        district = getattr(member, "district", "") or ""
        extra = f" ({district})" if district else ""
        lines.append(f"- {member.name} — {role}{extra}")
    return "\n".join(lines) + "\n"


#: The agent runner. Tests pass a stand-in; the real one spawns the CLI.
AgentRunner = Callable[[str, Path, str, int], tuple[int, str, str]]


#: The one command the writer may run, word for word. A pattern such as ``audit.py *`` would let it
#: name any file on the disk as the draft and read the script's findings about it.
AUDIT_COMMAND = "python scripts/audit.py story.txt --meeting"
#: The writer's tools. A Windows PC without Git Bash has only PowerShell.
SHELLS = ("Bash", "PowerShell")
AGENT_TOOLS = ("Read", "Write", "Edit", "Glob", "Grep", *SHELLS)
#: ``Edit`` rules cover every tool that writes a file, and a command's ``>`` too.
AGENT_ALLOWED = ("Edit(./**)", *(f"{shell}({AUDIT_COMMAND})" for shell in SHELLS))
#: The check script is run, so a writer that could change it could run anything.
#: The CLI runs read-only git without a rule, and when the run folder is inside a checkout, git
#: shows every file of it. Other ways to call git (``git.exe``, a full path) match no rule.
AGENT_DENIED = (
    "Edit(./scripts/**)",
    "Edit(./SKILL.md)",
    *(f"{shell}(git *)" for shell in SHELLS),
    "WebFetch",
    "WebSearch",
    "mcp__*",
)


def _agent_command(model: str) -> list[str]:
    """The CLI arguments that lock the writer in its run folder.

    The meeting text it reads comes from the internet, so words in it could try to steer it.
    ``--restricted`` keeps the file tools in the folder and ignores the owner's own settings;
    ``--permission-prompts none`` refuses what no rule allows, since nobody is there to answer.
    ``dontAsk`` would do that too, but the CLI goes back to its default mode when ``agent_env``
    tells it to keep credentials from commands. Without a rule the CLI still runs commands it
    counts as read-only, some of which describe this PC (``tasklist``, ``ipconfig /all``)."""
    return [
        "-p",
        "--restricted",
        "--permission-mode",
        "dontAsk",
        "--permission-prompts",
        "none",
        "--tools",
        ",".join(AGENT_TOOLS),
        "--allowedTools",
        *AGENT_ALLOWED,
        "--disallowedTools",
        *AGENT_DENIED,
        *NO_MCP_ARGS,
        "--disable-slash-commands",
        "--no-chrome",
        "--no-session-persistence",
        "--settings",
        json.dumps(
            {
                "claudeMdExcludes": ["**"],
                "disableAllHooks": True,
                "autoMemoryEnabled": False,
                "outputStyle": "default",
            }
        ),
        "--exclude-dynamic-system-prompt-sections",
        "--model",
        model,
        "--output-format",
        "json",
    ]


def claude_agent(prompt: str, work_dir: Path, model: str, timeout_s: int) -> tuple[int, str, str]:
    """``claude -p`` with tools, in the run folder, on the owner's subscription.

    The child gets only the variables ``agent_env`` lists, so no API key or other
    secret of this PC reaches it. ``_agent_command`` keeps it in the folder.
    """
    return run_claude(_agent_command(model), prompt, agent_env(), work_dir, timeout_s)


def claude_agent_deepseek(
    prompt: str, work_dir: Path, model: str, timeout_s: int
) -> tuple[int, str, str]:
    """The same agent run, with the CLI pointed at local Ollama's DeepSeek.

    Same folder, same prompt, same lock. It has no use for the Claude sign-in token, so it does
    not get it, and it gets no Command Code or OpenCode Go key.
    """
    env = agent_env()
    env.pop(SIGN_IN_TOKEN, None)
    env = models.deepseek_child_env(env, model=model)
    return run_claude(_agent_command(model), prompt, env, work_dir, timeout_s)


def claude_agent_commandcode(
    prompt: str, work_dir: Path, model: str, timeout_s: int
) -> tuple[int, str, str]:
    """The same agent run, with the CLI pointed at Command Code's DeepSeek.

    The Command Code key goes only this child's environment. The Claude sign-in token does not
    go to it, and the key is never on the command line.
    """
    key = models.commandcode_key()
    if not key:
        raise models.RungOut("no_key", "no Command Code key file")
    env = agent_env()
    env.pop(SIGN_IN_TOKEN, None)
    env = models.commandcode_child_env(env, model=model, key=key)
    return run_claude(_agent_command(model), prompt, env, work_dir, timeout_s)


def claude_agent_opencode(
    prompt: str, work_dir: Path, model: str, timeout_s: int
) -> tuple[int, str, str]:
    """The same agent run, with the CLI pointed at OpenCode Go's DeepSeek.

    The OpenCode Go key goes only this child's environment, with one session id for this run.
    The Claude sign-in token does not go to it, and the key is never on the command line.
    """
    key = models.opencode_key()
    if not key:
        raise models.RungOut("no_key", "no OpenCode Go key file")
    env = agent_env()
    env.pop(SIGN_IN_TOKEN, None)
    env = models.opencode_child_env(env, model=model, key=key)
    return run_claude(_agent_command(model), prompt, env, work_dir, timeout_s)


@dataclass(frozen=True)
class SkillStory:
    headline: str
    dek: str
    body: str
    claims: str
    editor_file: str


class SkillStoryError(ValueError):
    """The agent did not write a deliverable in the skill's shape."""


def parse_skill_story(text: str) -> SkillStory:
    """Split ``story.txt`` at the EDITOR FILE marker and cut out CLAIMS AND SOURCES.

    The publish block is the headline, the dek and the body. The claims block is
    the editor's checking tool, not prose (TownReporter D217), so it is returned
    separately and kept off the public page.
    """
    lines = str(text or "").splitlines()
    marker = next((i for i, line in enumerate(lines) if line.strip() == EDITOR_FILE_MARKER), -1)
    if marker == -1:
        raise SkillStoryError(
            f'the writer did not separate the story from the editor file (no "{EDITOR_FILE_MARKER}" line)'
        )
    publish = lines[:marker]
    filled = [(i, line.strip()) for i, line in enumerate(publish) if line.strip()]
    if not filled:
        raise SkillStoryError("the writer produced no headline")
    headline = filled[0][1]
    dek = filled[1][1] if len(filled) > 1 else ""
    body_start = filled[1][0] if len(filled) > 1 else filled[0][0]
    claims_at = next(
        (i for i, line in enumerate(publish) if line.strip().upper() == CLAIMS_HEADING), -1
    )
    body_end = len(publish)
    if claims_at != -1:
        body_end = claims_at
        for index in range(claims_at - 1, -1, -1):
            line = publish[index].strip()
            if not line:
                continue
            if line == "---":
                body_end = index
            break
    body = "\n".join(publish[body_start + 1 : body_end]).strip()
    if not body:
        raise SkillStoryError("the writer produced a headline but no story")
    return SkillStory(
        headline=headline,
        dek=dek,
        body=body,
        claims="\n".join(publish[claims_at:]).strip() if claims_at != -1 else "",
        editor_file="\n".join(lines[marker:]).strip(),
    )


@dataclass(frozen=True)
class ClaimEntry:
    claim: str
    sources: tuple[str, ...]

    @property
    def timestamp(self) -> str:
        """The first ``h:mm:ss`` a source line prints, or ``0:00:00``."""
        for source in self.sources:
            match = re.search(r"\b(\d{1,2}:\d{2}:\d{2})\b", source)
            if match:
                return match.group(1)
        return "0:00:00"


def parse_claims(block: str) -> list[ClaimEntry]:
    """The Claim/Source entries of a CLAIMS AND SOURCES block, in story order."""
    entries: list[ClaimEntry] = []
    claim = ""
    sources: list[str] = []
    for line in str(block or "").splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("claim:"):
            if claim:
                entries.append(ClaimEntry(claim, tuple(sources)))
            claim = stripped.split(":", 1)[1].strip()
            sources = []
        elif stripped.lower().startswith("source") and claim:
            sources.append(stripped)
    if claim:
        entries.append(ClaimEntry(claim, tuple(sources)))
    return entries


# --------------------------------------------------------------------------------------
# Mapping the skill's prose onto the recap's checked claims
# --------------------------------------------------------------------------------------

_WORD = re.compile(r"[a-z0-9$%]+")
_STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "of",
        "to",
        "in",
        "on",
        "for",
        "and",
        "or",
        "but",
        "with",
        "from",
        "by",
        "as",
        "at",
        "is",
        "was",
        "were",
        "be",
        "been",
        "are",
        "this",
        "that",
        "these",
        "those",
        "it",
        "its",
        "he",
        "she",
        "they",
        "them",
        "their",
        "there",
        "here",
        "which",
        "who",
        "whom",
        "whose",
        "said",
        "says",
        "say",
        "would",
        "could",
        "should",
        "will",
        "shall",
        "may",
        "might",
        "can",
        "did",
        "do",
        "does",
        "have",
        "has",
        "had",
        "not",
        "no",
        "than",
        "then",
        "so",
        "such",
        "also",
        "about",
        "over",
        "under",
        "into",
        "onto",
        "more",
        "most",
        "other",
        "another",
    ]
)


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if len(w) > 2 and w not in _STOP}


_ALSO_LINE = re.compile(r"ALSO AT THE MEETING", re.IGNORECASE)


def _paragraphs(body: str) -> list[str]:
    """The body's paragraphs; the ``ALSO AT THE MEETING`` line is a heading, not a paragraph."""
    blocks = (block.strip() for block in re.split(r"\n\s*\n", body))
    return [block for block in blocks if block and not _ALSO_LINE.fullmatch(block)]


def _split_sections(body: str) -> list[tuple[str | None, list[str]]]:
    """The body as (heading, paragraphs), splitting at ``ALSO AT THE MEETING``."""
    sections: list[tuple[str | None, list[str]]] = []
    heading: str | None = None
    paragraphs: list[str] = []
    for block in re.split(r"\n\s*\n", body):
        text = block.strip()
        if not text:
            continue
        if _ALSO_LINE.fullmatch(text):
            if paragraphs:
                sections.append((heading, paragraphs))
            heading, paragraphs = "Also at the meeting", []
            continue
        paragraphs.append(" ".join(text.split()))
    if paragraphs:
        sections.append((heading, paragraphs))
    return sections


def _claim_paragraphs(
    story: SkillStory, recap: Recap, segments: Sequence[Any], pages: dict[str, Any] | None = None
) -> tuple[list[Any], list[Any]]:
    """The paragraphs, each citing the skill claim it belongs to, and the skill claims.

    The skill's CLAIMS AND SOURCES says where each part of its prose comes from: the
    Claim line is written in the story's own words, so the paragraph a claim belongs to
    is the one it shares the most words with. Every skill claim becomes a claim of
    the story's own recap (ids ``s01``...), with its time stamp. It is only the writer's
    word until ``ground.py`` finds it in the record. The document pages a
    Source line names are cited too ("packet ... pages 109 to 111" -> the packet's
    page 109 to 111). A paragraph with no claim is dropped.
    """
    from civiccast_brief.article.writer import Paragraph
    from civiccast_brief.script.recap import Claim

    entries = parse_claims(story.claims)
    paragraphs = _paragraphs(story.body)
    paragraph_words = [_words(p) for p in paragraphs]
    claims = [
        Claim(
            id=f"s{number:02d}",
            topic=STORY_CLAIM,
            text=entry.claim,
            timestamp=entry.timestamp,
            # The writer's own words are not a quote. The second reader (ground.py) fills this
            # with the record's words, or the claim does not become evidence.
            quote="",
        )
        for number, entry in enumerate(entries, start=1)
    ]
    assigned: dict[int, list[str]] = {}
    page_ids: dict[int, list[str]] = {}
    used: set[int] = set()
    for number, entry in enumerate(entries):
        words = _words(entry.claim)
        best, score = -1, 0.0
        for index, words_in_paragraph in enumerate(paragraph_words):
            if not words:
                continue
            overlap = len(words & words_in_paragraph) / len(words)
            bonus = 0.05 if index not in used else 0.0
            if overlap + bonus > score:
                best, score = index, overlap + bonus
        if best == -1 or score < 0.34:
            best = _nearest_paragraph(entry.timestamp, paragraphs, segments, used)
        if best == -1:
            best = next((i for i in range(len(paragraphs)) if i not in used), -1)
        if best == -1:
            continue
        used.add(best)
        assigned.setdefault(best, []).append(claims[number].id)
        page_ids.setdefault(best, []).extend(_source_pages(entry.sources, pages))
    result = []
    for index, text in enumerate(paragraphs):
        words = paragraph_words[index]
        ids = list(dict.fromkeys(assigned.get(index, ())))
        # A paragraph can carry a fact from a claim the one-to-one assignment gave to a
        # neighbouring paragraph. Any claim the paragraph shares half its words with is
        # cited too, so the paragraph's names and numbers have their evidence.
        extra = [
            claim.id
            for claim in claims
            if claim.id not in ids
            and words
            and len(words & _words(claim.text)) / len(words) >= 0.45
        ]
        ids += extra[:4]
        # The skill writes each Claim line as a sentence of the story, so a paragraph that
        # holds a claim's words holds that claim: it cites it and the pages its Source names.
        for number, claim in enumerate(claims):
            claim_words = _words(claim.text)
            if claim.id in ids or not claim_words:
                continue
            if len(words & claim_words) / len(claim_words) >= 0.9:
                ids.append(claim.id)
                page_ids.setdefault(index, []).extend(_source_pages(entries[number].sources, pages))
        if not ids and claims:
            # Every paragraph a reader sees must rest on a claim. A paragraph the
            # assignment left out takes the claim it shares the most words with.
            best = max(
                range(len(claims)),
                key=lambda n: len(words & _words(claims[n].text)) / max(1, len(words)),
            )
            ids = [claims[best].id]
        result.append(
            Paragraph(
                text=text,
                claim_ids=tuple(ids),
                page_ids=tuple(dict.fromkeys(page_ids.get(index, ()))),
            )
        )
    return result, claims


_KIND_WORD = re.compile(r"\b(packet|minutes|agenda|document)\b", re.IGNORECASE)
# "page 41", "pages 41 to 42", "p. 41", "p.41", "pp. 41-42", "p. 41 and 42",
# "pages 41, 42 and 45". Only to/through/hyphen/en dash make a range; "and" and
# commas list separate pages. The label needs a word boundary, so "7 p.m." and
# "step 41" name no page. A number followed by ":" is a video timestamp ("page 41,
# 1:10:24"), never a page, so it ends the list.
_PAGES_REF = re.compile(
    r"\b(?:pages?|pp?\.)\s*"
    r"(\d+(?!\d*\s*:)(?:\s*(?:to|through|[-–])\s*\d+(?!\d*\s*:))?"
    r"(?:\s*(?:,|and)\s*\d+(?!\d*\s*:)(?:\s*(?:to|through|[-–])\s*\d+(?!\d*\s*:))?)*)",
    re.IGNORECASE,
)
_PAGE_TERM = re.compile(r"\s*(?:,|and)\s*", re.IGNORECASE)
_PAGE_RANGE = re.compile(r"(\d+)\s*(?:to|through|[-–])\s*(\d+)", re.IGNORECASE)


def _named_documents(source: str, pages: dict[str, Any]) -> list[str]:
    """The ids of every page of the document a Source line names.

    A printed address names one document exactly; a meeting can hold eight files of one kind.
    Without one, the kind does: "agenda packet ... council minutes, page 24" counts the packet's
    pages, the most specific kind the line names. Portals file a packet as an agenda and the
    other way round, so each stands in for the other when the documents hold no such kind.
    """
    urls = {str(getattr(page, "url", "") or "") for page in pages.values()} - {""}
    linked = {u for u in urls if re.search(re.escape(u) + r"(?![\w/&=-])", source)}
    if linked:
        return [pid for pid, page in pages.items() if page.url in linked]
    named = {match.group(1).lower() for match in _KIND_WORD.finditer(source)}
    held = {str(page.kind).lower() for page in pages.values()}
    order = [kind for kind in ("packet", "minutes", "agenda", "document") if kind in named]
    if named & {"packet", "agenda"}:
        order += ["packet", "agenda"]
    kind = next((kind for kind in order if kind in held), None)
    return [pid for pid, page in pages.items() if str(page.kind).lower() == kind]


def _source_pages(sources: Sequence[str], pages: dict[str, Any] | None) -> tuple[str, ...]:
    """The document page ids a skill Source line names: "packet ... pages 109 to 111"."""
    if not pages:
        return ()
    found: list[str] = []
    for source in sources:
        wanted = _named_documents(source, pages)
        for match in _PAGES_REF.finditer(source):
            for term in _PAGE_TERM.split(match.group(1)):
                span = _PAGE_RANGE.fullmatch(term.strip())
                if span:
                    first, last = int(span.group(1)), int(span.group(2))
                else:
                    first = int(term)
                    last = first
                # A source can name a long range ("pages 112 to 118"); keep the pages the
                # documents actually hold.
                for number in range(first, min(last, first + 30) + 1):
                    for pid in wanted:
                        if pages[pid].page == number:
                            found.append(pid)
    return tuple(dict.fromkeys(found))


def _nearest_recap_claim(timestamp: str, recap: Recap) -> str | None:
    try:
        at = seconds_of(timestamp)
    except (ValueError, TypeError):
        return None
    best: tuple[int, str] | None = None
    for claim in recap.claims:
        try:
            gap = abs(seconds_of(claim.timestamp) - at)
        except (ValueError, TypeError):
            continue
        if best is None or gap < best[0]:
            best = (gap, claim.id)
    return best[1] if best else None


def _nearest_paragraph(
    timestamp: str, paragraphs: list[str], segments: Sequence[Any], used: set[int]
) -> int:
    try:
        at = seconds_of(timestamp)
    except (ValueError, TypeError):
        return -1
    if not segments:
        return -1
    caption = " ".join(
        str(getattr(s, "text", ""))
        for s in segments
        if at - 20 <= float(getattr(s, "start", 0)) <= at + 60
    )
    words = _words(caption)
    best, score = -1, 0.0
    for index, text in enumerate(paragraphs):
        if index in used or not words:
            continue
        overlap = len(words & _words(text)) / len(words)
        if overlap > score:
            best, score = index, overlap
    return best if score >= 0.2 else -1


def _best_recap_claims(text: str, recap: Recap, limit: int = 3) -> tuple[str, ...]:
    words = _words(text)
    if not words:
        return ()
    scored: list[tuple[float, str]] = []
    for claim in recap.claims:
        overlap = len(words & _words(claim.text)) / max(1, len(words))
        if overlap >= 0.18:
            scored.append((overlap, claim.id))
    scored.sort(reverse=True)
    return tuple(claim_id for _, claim_id in scored[:limit])


def article_from_skill(
    story: SkillStory,
    recap: Recap,
    segments: Sequence[Any],
    pages: dict[str, Any] | None = None,
) -> tuple[Any, list[Any]]:
    """The skill's story in the site's Article shape, and its claims as recap claims."""
    from civiccast_brief.article.writer import Article, Section

    flat, claims = _claim_paragraphs(story, recap, segments, pages)
    sections_raw = _split_sections(story.body)
    # _claim_paragraphs walks the same paragraphs in the same order.
    position = 0
    sections = []
    for heading, texts in sections_raw:
        group = flat[position : position + len(texts)]
        position += len(texts)
        sections.append(Section(heading=heading, paragraphs=tuple(group)))
    article = Article(
        headline=" ".join(story.headline.split()),
        dek=" ".join(story.dek.split()),
        sections=tuple(sections),
    )
    return article, claims


# --------------------------------------------------------------------------------------
# One run
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SkillRun:
    ok: bool
    work_dir: Path
    story: SkillStory | None = None
    error: str = ""
    seconds: float = 0.0
    version: str = ""
    #: The model that wrote the story (the rung that answered).
    model: str = ""
    #: Why it fell back to another rung; "" when the first rung answered.
    fallback_reason: str = ""
    #: The provider that answered (ollama, commandcode, opencode or claude).
    provider: str = ""
    #: The rung that was out before the answer: provider:model; "" when none was.
    fallback_from: str = ""


def brief_assignment_prompt(input: dict[str, str], brief: str) -> str:
    """The assignment for a meeting with documents but no video: a written brief only."""
    what = "agenda" if brief == "agenda" else "minutes"
    return "\n".join(
        [
            (
                "Your instructions are the file SKILL.md in your working folder. Read ALL of it "
                "first, every line, then follow it exactly. It is the only rule set for this job. "
                f"Today is {input['today']} (America/Denver)."
            ),
            "",
            "## The assignment (what the editor's desk hands you)",
            (
                f"- Write a short written brief of one meeting from its {what}: "
                f"{input['title']}, {input['date']}. There is no video and no transcript."
            ),
            (
                "- The meeting's own documents are in this folder: documents.txt (the agenda, the "
                "packet and the minutes text, page by page) and minutes-votes.txt (every vote the "
                "official minutes record, with its mover, seconder, tally and page). roster.txt "
                "gives the members' names and roles in the record's spelling."
            ),
            (
                "- EDITOR SCOPE: SUPPLIED MATERIAL ONLY. Do not run any web search and do not "
                "fetch any other web page, record, packet or outlet; this overrides any research "
                "step in SKILL.md. Everything you may use is in this folder. Write only what the "
                "supplied documents support, and say in the EDITOR FILE what they do not show."
            ),
            "",
            "## The brief (the desk's rules for this job)",
            (
                "- Every sentence must rest on a document page. In CLAIMS AND SOURCES, each Claim "
                "line's Source line names the document kind and the page it comes from, for "
                'example "Source: agenda, page 3" or "Source: minutes, page 2".'
            ),
            (
                "- The agenda shows what the body is SCHEDULED to consider. Never say the body "
                "approved, passed, voted, denied, adopted, decided or took any action; write what "
                "is listed or proposed."
                if brief == "agenda"
                else "- The minutes record what the body decided. Give each vote's tally exactly "
                'as the minutes print it (for example "6-0").'
            ),
            "- No interviews and no quotes from people: the documents have no spoken words.",
            "",
            *_tool_lines(),
            "## Output",
            (
                "- Write the full deliverable (both blocks, exactly as the skill lays them out) "
                "to story.txt in your working folder."
            ),
            "- Write the script's final run output to audit-final.txt.",
            (
                "- Write CHECK-FIRST.txt: AT MOST 3 lines, the items an editor must check before "
                "publishing that would do the most harm if wrong, most harmful first. Plain "
                "sentences, one per line. No bullets or numbering. If nothing rises to that "
                "level, write an empty file."
            ),
            (
                "- Write RUN-NOTES.md: which records you opened, what you could not get and why, "
                "the final script result line, and your ranking record line. Last line: RUN-DONE."
            ),
            "",
            "## Limits",
            "- Work only inside your working folder. Do not search the disk.",
            (
                "- Never open or print any .env file, any file with .private in its name, "
                "session.json or auth.json."
            ),
            "- No outreach: send no email or message to anyone. No posting anywhere.",
        ]
    )


def _story_written(path: Path) -> bool:
    return path.is_file() and bool(path.read_text(encoding="utf-8").strip())


def _failure_reason(out: str, err: str) -> str:
    """Why an agent run wrote no story: its JSON ``result``, else the tail of its stderr."""
    try:
        envelope = json.loads(out)
        text = str(envelope.get("result") or envelope.get("subtype") or "")
    except ValueError:
        text = (err or out).strip()[-300:]
    return models._redact(text)


def _call_failed(code: int, out: str) -> bool:
    """Whether the CLI call itself failed: a non-zero exit or an error envelope."""
    if code != 0:
        return True
    try:
        envelope = json.loads(out)
    except (TypeError, ValueError):
        return False
    if not isinstance(envelope, dict):
        return False
    return bool(envelope.get("is_error")) or envelope.get("subtype") not in (None, "success")


def _lay_out(directory: Path, folder: Path) -> None:
    """Put the skill's own files in the run folder, in place of an earlier run's."""
    scripts = folder / "scripts"
    # Python looks for modules beside the script first, so nothing an earlier run left stays there.
    if scripts.exists():
        shutil.rmtree(scripts)
    scripts.mkdir(parents=True)
    for name in REQUIRED_FILES:
        shutil.copyfile(directory / name, folder / name)


@dataclass(frozen=True)
class _AgentAttempt:
    code: int
    out: str
    err: str
    failure: str = ""


def run_skill(
    *,
    folder: Path,
    title: str,
    date: str,
    media: str,
    segments: Sequence[TranscriptLine],
    documents: str,
    minutes_votes: str,
    roster: str,
    today: str,
    model: str = "",
    feedback: str = "",
    desk_rules: str = "",
    brief: str = "",
    city: str | Path | None = None,
    body: str = "",
    runner: AgentRunner | None = None,
    fallback_runner: AgentRunner | None = None,
    commandcode_runner: AgentRunner | None = None,
    opencode_runner: AgentRunner | None = None,
    ollama_runner: AgentRunner | None = None,
    timeout_s: int = RUN_TIMEOUT_S,
) -> SkillRun:
    """One agent run in ``folder``: inputs first, then the agents, then its story.txt."""
    directory = skill_dir()
    missing = skill_missing(directory)
    if missing:
        return SkillRun(False, folder, error=f"the skill folder is missing {', '.join(missing)}")
    if not skill_pin_ok(directory):
        # The writer follows SKILL.md and runs audit.py, so neither may change unnoticed.
        return SkillRun(
            False,
            folder,
            error=(
                f"the story writer was not started: the skill files in {directory} are not the "
                "ones PIN.json lists. Restore that folder from the release"
            ),
        )
    try:
        _lay_out(directory, folder)
    except OSError as exc:
        return SkillRun(
            False,
            folder,
            error=f"the story writer was not started: {folder} could not be made ready: {exc}",
        )
    transcript = "" if brief else format_transcript(title, date, media, segments)
    (folder / "transcript.txt").write_text(transcript, encoding="utf-8", newline="\n")
    (folder / "documents.txt").write_text(documents, encoding="utf-8", newline="\n")
    (folder / "minutes-votes.txt").write_text(minutes_votes, encoding="utf-8", newline="\n")
    (folder / "roster.txt").write_text(roster, encoding="utf-8", newline="\n")
    first = meeting_stamp(segments[0].start) if segments else "0:00:00"
    last = meeting_stamp(segments[-1].start) if segments else "0:00:00"
    input = {
        "title": title,
        "date": date,
        "today": today,
        "line_count": f"{len(segments):,}",
        "first_stamp": first,
        "last_stamp": last,
    }
    prompt = brief_assignment_prompt(input, brief) if brief else assignment_prompt(input)
    if desk_rules.strip():
        prompt += "\n## The desk's rules for this story\n" + desk_rules.strip() + "\n"
    if feedback.strip():
        prompt += (
            "\n## The editor's checking report on your last draft\n"
            "A previous draft failed the desk's deterministic check. Fix every problem below "
            "and write the whole deliverable again; every rule above still holds.\n"
            + feedback.strip()
            + "\n"
        )
    # A previous run's story is never read as this run's: each try gets a fresh story file.
    story_path = folder / "story.txt"
    story_path.unlink(missing_ok=True)
    claude_runner = runner or claude_agent
    deepseek_runner = ollama_runner or fallback_runner or claude_agent_deepseek
    runners = {
        "ollama": deepseek_runner,
        "commandcode": commandcode_runner or claude_agent_commandcode,
        "opencode": opencode_runner or claude_agent_opencode,
        "claude": claude_runner,
    }
    try:
        pick = (
            models.load_settings(city).configured_pick("article", body)
            if city is not None and not model
            else None
        )
    except models.ModelSettingsError as exc:
        return SkillRun(False, folder, error=f"the model picks could not be read: {exc}")
    if model:
        rungs = models.ladder("article", body, f"claude:{models.normalize_model(model)}")
    else:
        rungs = models.ladder("article", body, pick)
    started = time.monotonic()

    def attempt(rung: models.Rung) -> _AgentAttempt:
        story_path.unlink(missing_ok=True)
        try:
            code, out, err = runners[rung.provider](prompt, folder, rung.model, timeout_s)
        except (OSError, ModelCallError, models.RungOut) as exc:
            reason = models.out_reason(exc)
            if reason:
                detail = models._redact(str(exc))
                raise models.RungOut(reason, detail) from exc
            raise
        if _call_failed(code, out):
            story_path.unlink(missing_ok=True)
            failure = error_text(out, err)
            reason = models.out_reason_text(failure) or "error"
            detail = models._redact(failure or f"the CLI exited {code}")
            raise models.RungOut(reason, detail)
        if _story_written(story_path):
            return _AgentAttempt(code, out, err)
        failure_reason = models._redact(_failure_reason(out, err))
        return _AgentAttempt(code, out, err, failure_reason)

    try:
        outcome, answered, failures = models.run_rungs(rungs, attempt)
    except (OSError, ModelCallError) as exc:
        return SkillRun(
            False,
            folder,
            error=models._redact(f"the writer failed: {exc}"),
            seconds=time.monotonic() - started,
            version=skill_version(directory),
        )
    seconds = time.monotonic() - started
    last = failures[-1] if failures else None
    fallback_reason = last.reason if last is not None else ""
    fallback_from = f"{last.rung.provider}:{last.rung.model}" if last is not None else ""
    if outcome.failure or not _story_written(story_path):
        reason = outcome.failure or _failure_reason(outcome.out, outcome.err)
        error = (
            f"the writer finished without a story (exit {outcome.code})"
            f"{': ' + reason if reason else ''}"
        )
        if last is not None:
            error += (
                f"; fallback from {last.rung.provider}:{last.rung.model} "
                f"(reason={last.reason}): {last.detail[-300:]}"
            )
        error = models._redact(error)
        return SkillRun(
            False,
            folder,
            error=error,
            seconds=seconds,
            version=skill_version(directory),
            model=answered.model,
            fallback_reason=fallback_reason,
            provider=answered.provider,
            fallback_from=fallback_from,
        )
    try:
        story = parse_skill_story(story_path.read_text(encoding="utf-8"))
    except SkillStoryError as exc:
        return SkillRun(
            False,
            folder,
            error=str(exc),
            seconds=seconds,
            version=skill_version(directory),
            model=answered.model,
            fallback_reason=fallback_reason,
            provider=answered.provider,
            fallback_from=fallback_from,
        )
    return SkillRun(
        True,
        folder,
        story=story,
        seconds=seconds,
        version=skill_version(directory),
        model=answered.model,
        fallback_reason=fallback_reason,
        provider=answered.provider,
        fallback_from=fallback_from,
    )


def checks(text: str) -> list[str]:
    """CHECK-FIRST.txt as plain lines, at most three."""
    return [
        line.strip().lstrip("-*•·–— ").strip()
        for line in str(text or "").splitlines()
        if line.strip()
    ][:3]
