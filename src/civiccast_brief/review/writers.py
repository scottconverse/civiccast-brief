"""The writers behind the desk's Redraft button.

A desk item keeps the published text, not the evidence it was written from. The weekly run's
work folder has that evidence: one folder per meeting with ``recap.json`` (and, when the run
had them, ``transcript.json`` and ``documents.json``). Redraft finds the item's folder there,
asks the city's model pick for a new draft with the editor's note and the current draft, and
runs the same checks as the weekly run, the second reader's against the meeting's own record too:
one rewrite with the check report, then anything still unsupported is cut. A draft that could not be
checked never says that its checks passed.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from civiccast_brief import models
from civiccast_brief.article import ground
from civiccast_brief.article.__main__ import _cut_too_far, _Draft, _trim
from civiccast_brief.article.writer import (
    Article,
    ArticleReport,
    article_to_dict,
    caption_windows,
    check_article,
    cited_recap,
    drop_unsupported,
    load_documents,
    write_article,
)
from civiccast_brief.meeting import transcript as transcript_mod
from civiccast_brief.review.store import DeskItem, ReviewError, ReviewStore
from civiccast_brief.script.checker import states_a_fact
from civiccast_brief.script.recap import Recap, load_recap, recap_to_dict
from civiccast_brief.script.spoken import (
    CHECK_NAME,
    Records,
    SpokenCheck,
    cut_to_the_record,
    judge,
    meeting_numbers,
    source_in,
    unchecked,
)
from civiccast_brief.script.story import StoryError, from_a_story, load_story
from civiccast_brief.script.writer import ROUNDUP_ID, load_script, render_txt, write_script

#: (task, body) -> a function from prompt to answer text.
CompleteFor = Callable[[str, str], Callable[[str], str]]


def _item_key(recap: Recap) -> str:
    # The same key the episode and article stages give the desk item.
    if recap.video_id == ROUNDUP_ID:
        return f"roundup {recap.meeting_date}"
    return recap.video_id


def _state_folders(work: Path, kind: str) -> list[Path]:
    """The run folders the weekly run's state names. A redone meeting has two; this is the one in
    use, and for an episode the one it was made in. The saved path can be relative to where the
    run started, so only its end is used."""
    try:
        meetings = json.loads((work / "weekly-state.json").read_text(encoding="utf-8"))["meetings"]
        saved = [
            Path((kind == "episode" and entry.get("episode_folder")) or entry["folder"])
            for entry in meetings.values()
            if entry.get("folder")
        ]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    return [
        work / "redo" / folder.name if folder.parent.name == "redo" else work / folder.name
        for folder in saved
    ]


def find_folder(work: Path, item: DeskItem) -> tuple[Path, Recap]:
    """The run folder whose recap the item was written from."""
    work = Path(work)
    named = [folder / "recap.json" for folder in _state_folders(work, item.kind)]
    for path in [*named, *sorted(work.glob("*/recap.json"))]:
        try:
            recap = load_recap(path)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if _item_key(recap) == item.meeting_id:
            return path.parent, recap
    raise ReviewError(
        f"no meeting folder under {work} has the recap for {item.meeting_id}, so the writer "
        "has no claims to work from"
    )


def _picked(city: Path | None) -> CompleteFor:
    def complete_for(task: str, body: str) -> Callable[[str], str]:
        if city is None:
            raise ReviewError("start the desk with --city so Redraft knows which model to use")
        inner = models.complete_for(city, task, body)

        def complete(prompt: str) -> str:
            text, receipt = inner(prompt)
            print(f"redraft model: {receipt}", file=sys.stderr)
            return text

        return complete

    return complete_for


def desk_writer(
    work: Path,
    city: Path | None = None,
    *,
    complete_for: CompleteFor | None = None,
    db: Path | None = None,
) -> Callable[[DeskItem, str], Mapping[str, Any]]:
    """A Redraft writer for a desk (``db``) fed by the weekly run in ``work``."""
    pick = complete_for or _picked(city)

    def writer(item: DeskItem, note: str) -> Mapping[str, Any]:
        folder, recap = find_folder(work, item)
        if item.kind == "episode":
            recap = _script_source(work, folder, recap, item, db)
        records = Records(folder / "recap.json", recap, city, None)
        if item.kind == "article":
            return _story(folder, records, item, note, pick)
        check = SpokenCheck(recap, records, folder / CHECK_NAME)
        return _script(check, item, note, pick)

    return writer


def _script_source(
    work: Path, folder: Path, recap: Recap, item: DeskItem, db: Path | None
) -> Recap:
    """The facts a new script may use: the desk's story when the draft was written from one, else
    the recap. The desk knows it also when a failed rewrite left no script in the folder."""
    if not _made_from_a_story(folder, item, db):
        return recap
    # A redo may have made the story in a later folder than the episode.
    story_folder, _ = find_folder(work, replace(item, kind="article"))
    try:
        return load_story(recap, story_folder / "article.json", db)
    except StoryError as exc:
        raise ReviewError(str(exc)) from exc


def _made_from_a_story(folder: Path, item: DeskItem, db: Path | None) -> bool:
    if db is not None and Path(db).is_file():
        with ReviewStore(db) as store:
            if store.script_story(item.id):
                return True
    try:
        return from_a_story(load_script(folder / "script.json"))
    except (OSError, ValueError):
        return False


def _story_parts(records: Records, draft: _Draft) -> list[tuple[ground.Block, tuple[int, ...]]]:
    """The parts of a story not read yet, each with the roundup meetings its claims are from."""
    known = {claim.id: claim for claim in records.recap.claims}
    parts = []
    for block in ground.unread_blocks(draft.article, known, draft.check):
        ids = tuple(i for i in block.claim_ids if i in known)
        meetings = meeting_numbers(ids) if records.roundup else ()
        if len(meetings) > 1:
            block = replace(block, sources=tuple(source_in(known[i], meetings) for i in ids))
        parts.append((block, meetings))
    return parts


def _unread(report: ArticleReport) -> bool:
    """Whether a line could not be read, which another draft would not change."""
    return any(issue.code == "could_not_check" for issue in report.issues)


def _story(folder: Path, records: Records, item: DeskItem, note: str, pick: CompleteFor):
    recap = records.recap
    complete = pick("article", recap.body)
    windows = None
    if (folder / "transcript.json").exists():
        data = json.loads((folder / "transcript.json").read_text(encoding="utf-8"))
        windows = caption_windows(recap, transcript_mod.from_json(data))
    pages = (
        load_documents(folder / "documents.json") if (folder / "documents.json").exists() else None
    )
    editor = (note, json.dumps(item.article or {}, indent=1, ensure_ascii=False))

    def read(draft: _Draft) -> _Draft:
        found = records.check(_story_parts(records, draft))
        return replace(draft, check=ground.with_findings(draft.check, found))

    def judged(draft: _Draft) -> tuple[_Draft, ArticleReport]:
        """The pattern check, then, on a story that passes it, each line against the record."""
        report = check_article(recap, draft.article, windows, pages)
        if report.passed:
            draft = read(draft)
            report = check_article(recap, draft.article, windows, pages, grounding=draft.check)
            draft.check.tell_once(report)
        return draft, report

    def drop(draft: _Draft):
        return drop_unsupported(recap, draft.article, windows, pages, grounding=draft.check)

    def written(feedback: str = "") -> Article:
        return write_article(
            recap, complete, feedback=feedback, windows=windows, pages=pages, editor=editor
        )

    draft, report = judged(_Draft(written(), ground.StoryCheck(), recap))
    if not report.passed and not _unread(report):
        draft, report = judged(replace(draft, article=written(report.render())))
    if not report.passed and not _unread(report):
        whole = read(draft)
        draft, _dropped = _trim(whole, drop, read)
        draft, report = judged(draft)
        # A headline, dek or lead the record does not back is no small cut.
        report.issues.extend(draft.check.top_issues(whole.article))
        report.issues.extend(_cut_too_far(whole.article, draft.article))
    article = draft.article
    if not article.paragraphs:
        raise ReviewError("every paragraph of the new draft failed the check; nothing was changed")
    return {
        "article": article_to_dict(article),
        "evidence": {
            "recap": recap_to_dict(cited_recap(recap, article)),
            "check": draft.check.to_json(),
        },
        "checks_passed": report.passed,
        "checks_note": report.render(),
    }


def _script(check: SpokenCheck, item: DeskItem, note: str, pick: CompleteFor):
    recap = check.recap
    task = "roundup" if recap.video_id == ROUNDUP_ID else "script"
    complete = pick(task, recap.body)
    editor = (note, item.script)
    lines = write_script(recap, complete, editor=editor)
    check.ask_again()
    report = judge(check, recap, lines)
    if not report.passed and not unchecked(report):
        lines = write_script(recap, complete, feedback=report.render(), editor=editor)
        report = judge(check, recap, lines)
    if not report.passed and not unchecked(report):
        lines, _dropped = cut_to_the_record(check, recap, lines)
        report = judge(check, recap, lines)
    if not states_a_fact(lines):
        raise ReviewError("the new script states no fact from the meeting; nothing was changed")
    return {
        "script": render_txt(lines),
        "story_hash": recap.story_hash,
        "checks_passed": report.passed,
        "checks_note": report.render(),
    }
