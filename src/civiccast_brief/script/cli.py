"""Command line for the script writer and checker.

    python -m civiccast_brief.script write --recap recap.json --out script.txt [--feedback report.txt]
    python -m civiccast_brief.script check --recap recap.json --script script.json [--model-check]
    python -m civiccast_brief.script roundup --recap a.json --recap b.json --out roundup.json

``write``, ``check`` and ``repair`` take ``--story article.json``: the finished story, as ``article
stage`` left it, is then the only source of facts, and the script tells that one story at its own
length. No story, no script. Without it the recap's claims are the source, as for a roundup.

``write`` saves the spoken script (``script.txt``, with ``[S1]``/``[S2]``/``[CHAPTER]`` lines) and
the same lines with their claim ids (``script.json``), then runs the deterministic check.
Then a second model reads each line against the meeting's own record (``spoken.py``).
Exit 0 when the checks pass, 1 when one fails or the model call fails, 4 when a line could not be
read against the record.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from civiccast_brief import models
from civiccast_brief.article.writer import news_value
from civiccast_brief.meeting.roster import load_roster
from civiccast_brief.script import llm
from civiccast_brief.script.checker import (
    CheckReport,
    drop_empty_chapters,
    model_check,
)
from civiccast_brief.script.recap import Claim, Recap, channel_place, load_recap, save_recap
from civiccast_brief.script.roundup import RoundupError, combine, meeting_order
from civiccast_brief.script.spoken import (
    CHECK_NAME,
    MEETINGS_NAME,
    Records,
    SpokenCheck,
    cut_to_the_record,
    judge,
    unchecked,
)
from civiccast_brief.script.story import StoryError, load_story
from civiccast_brief.script.writer import (
    ROUNDUP_ID,
    SHORT_LENGTH,
    ScriptFormatError,
    load_script,
    save_script,
    story_length,
    write_script,
)

#: Lines could not be read against the record: the checking model or the record was not there.
#: Another script would not help; the same step can pass later.
UNCHECKED_EXIT = 4


def _source(args: argparse.Namespace) -> Recap:
    """The facts the script may use: the finished story's with ``--story``, else the recap's."""
    recap = load_recap(args.recap)
    return load_story(recap, args.story, args.db) if args.story else recap


def _spoken_check(args: argparse.Namespace, recap: Recap, script: Path) -> SpokenCheck:
    records = Records(args.recap, recap, args.city, args.roster)
    return SpokenCheck(recap, records, script.with_name(CHECK_NAME))


def _exit(report: CheckReport) -> int:
    if unchecked(report):
        return UNCHECKED_EXIT
    return 0 if report.passed else 1


def _model_call(model: str | None, *, task: str = "script", body: str = "") -> Callable[[str], str]:
    """The writer for ``model`` (tried first, then the rest of the ladder), or the ladder."""
    pick = f"ollama:{model}" if model else None
    inner = models.ladder_complete(task, body, pick=pick)

    def complete(prompt: str) -> str:
        text, receipt = inner(prompt)
        print(receipt.line() if hasattr(receipt, "line") else receipt, file=sys.stderr)
        return text

    return complete


def _picked_call(city: Path, task: str, body: str) -> Callable[[str], str]:
    inner = models.complete_for(city, task, body)

    def complete(prompt: str) -> str:
        text, receipt = inner(prompt)
        print(receipt.line(), file=sys.stderr)
        return text

    return complete


def _writer(args: argparse.Namespace, recap) -> Callable[[str], str]:
    """``--model`` is an Ollama model tried first, then the rest of the ladder; without it a
    ``--city`` write takes the city's pick (task "script", or "roundup" for a weekly roundup)
    for the recap's body, and a run without ``--city`` uses the ladder."""
    task = "roundup" if recap.video_id == ROUNDUP_ID else "script"
    if args.model:
        return _model_call(args.model, task=task, body=recap.body)
    if not args.city:
        return _model_call(None, task=task, body=recap.body)
    return _picked_call(args.city, task, recap.body)


#: The most claims the second ask holds, unless the meeting has more votes and amounts than this.
SHORT_CLAIMS = 60
_VOTE_OR_MONEY_RE = re.compile(
    r"\b(?:vote[sd]?|voting|motion|approved|adopted|passed|carried|denied|rejected|failed"
    r"|dollars?|million|billion)\b|\$\s?\d",
    re.IGNORECASE,
)


def _spread(claims: list[Claim], count: int) -> list[Claim]:
    """``count`` of the claims, evenly over the list, so no part of the meeting is left out."""
    if count >= len(claims):
        return claims
    return [claims[index * len(claims) // count] for index in range(count)]


def main_claims(recap: Recap) -> Recap:
    """The recap with its main claims only, in its own order: every vote and amount, then the
    strongest news (:func:`news_value`), up to :data:`SHORT_CLAIMS` or half of a shorter recap."""
    size = min(SHORT_CLAIMS, (len(recap.claims) + 1) // 2)
    kept = [claim for claim in recap.claims if _VOTE_OR_MONEY_RE.search(claim.text)]
    by_value: dict[int, list[Claim]] = {}
    for claim in recap.claims:
        if claim not in kept:
            by_value.setdefault(news_value(claim), []).append(claim)
    for value in sorted(by_value, reverse=True):
        kept += _spread(by_value[value], max(0, size - len(kept)))
    ids = {claim.id for claim in kept}
    return replace(recap, claims=tuple(claim for claim in recap.claims if claim.id in ids))


def _write(args: argparse.Namespace) -> int:
    recap = _source(args)
    feedback = args.feedback.read_text(encoding="utf-8") if args.feedback else ""
    roster = load_roster(args.roster) if args.roster else None
    try:
        try:
            lines = write_script(recap, _writer(args, recap), feedback=feedback, roster=roster)
        except llm.ModelCutOff:
            # A long answer can run past the output cap, which leaves no script at all. Ask once
            # more for a shorter one (Longmont Library, Dec 3 2026: "no script was written"). The
            # cap counts the model's thinking, which goes over every claim, so asking for fewer
            # words is not enough: the same 278 claims were cut off twice (Nederland Parks,
            # Dec 18 2026). The second ask holds the main claims only.
            # A story is asked for whole: its parts are few, and one left out can be the news.
            story = recap.story_words
            fewer = recap if story else main_claims(recap)
            print(
                "the model answer hit the output cap; asking once more for a shorter script "
                f"from {len(fewer.claims)} of the {len(recap.claims)} claims",
                file=sys.stderr,
            )
            lines = write_script(
                fewer,
                _writer(args, recap),
                feedback=feedback,
                roster=roster,
                length=story_length(story, 0.6) if story else SHORT_LENGTH,
            )
        except llm.ModelError as exc:
            # The model sometimes answers with nothing at all. One more ask is worth it: an
            # empty answer is not the story failing a check, it is no answer.
            if "empty" not in str(exc):
                raise
            print("the model answered nothing; asking once more", file=sys.stderr)
            lines = write_script(recap, _writer(args, recap), feedback=feedback, roster=roster)
    except (
        llm.ModelError,
        models.ModelCallError,
        models.ModelSettingsError,
        ScriptFormatError,
    ) as exc:
        print(f"write failed: {exc}", file=sys.stderr)
        return 1
    lines, marks = drop_empty_chapters(lines)
    for mark in marks:
        print(f"dropped empty chapter: {mark.text}")
    json_path = args.out.with_suffix(".json")
    save_script(lines, args.out, json_path)
    check = _spoken_check(args, recap, json_path)
    check.ask_again()
    report = judge(check, recap, lines, roster)
    print(f"wrote {args.out} and {json_path}")
    print(report.render())
    return _exit(report)


def _check(args: argparse.Namespace) -> int:
    recap = _source(args)
    lines = load_script(args.script)
    roster = load_roster(args.roster) if args.roster else None
    check = _spoken_check(args, recap, args.script)
    if args.ask_again:
        check.ask_again()
    report = judge(check, recap, lines, roster)
    if args.model_check:
        if args.model:
            call = _model_call(args.model, task="script", body=recap.body)
        elif args.city:
            call = _picked_call(args.city, "script", recap.body)
        else:
            call = _model_call(None, task="script", body=recap.body)
        report = model_check(report, recap, call)
    text = report.render()
    print(text)
    if args.report:
        args.report.write_text(text, encoding="utf-8")
    return _exit(report)


def _site(folder: Path) -> tuple[str, list[tuple[str, str]]]:
    """A city folder's name and the boards it carries from another city: a roster whose own
    city is not this one (a school district's, copied to every town on its channel)."""
    try:
        data = json.loads((folder / "city.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", []
    site = str(data.get("name") or "")
    shared: list[tuple[str, str]] = []
    for path in sorted((folder / "rosters").glob("*.json")):
        try:
            rostered = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        name, body = str(rostered.get("city") or ""), str(rostered.get("body") or "")
        if site and name and body and name.casefold() != site.casefold():
            shared.append((name, body))
    return site, shared


def _recap_places(paths: list[Path], recaps: list[Recap]) -> dict[tuple[str, str], str]:
    """The place each recap's video channel names before its body, from the meeting's own
    record beside the recap. A carried board ("Board of Education") gets its own place
    ("Boulder Valley"), so the roundup never gives it the site's city."""
    places: dict[tuple[str, str], str] = {}
    for path, recap in zip(paths, recaps, strict=True):
        place = channel_place(recap, path.parent)
        if place:
            places[(recap.city.casefold(), recap.body.casefold())] = place
    return places


def _roundup(args: argparse.Namespace) -> int:
    site, shared = _site(args.city) if args.city else ("", [])
    recaps = [load_recap(path) for path in args.recap]
    try:
        recap = combine(
            recaps,
            city=site,
            shared=shared,
            places=_recap_places(args.recap, recaps),
        )
    except RoundupError as exc:
        print(f"roundup failed: {exc}", file=sys.stderr)
        return 1
    save_recap(recap, args.out)
    # The script's lines are read against these meetings' records, by the numbers in claim ids.
    order = [str(args.recap[place].resolve()) for place in meeting_order(recaps)]
    args.out.with_name(MEETINGS_NAME).write_text(json.dumps(order, indent=2), encoding="utf-8")
    print(f"wrote {args.out}: {len(recap.claims)} claims from {len(args.recap)} meetings")
    return 0


def _repair(args: argparse.Namespace) -> int:
    recap = _source(args)
    lines = load_script(args.script)
    roster = load_roster(args.roster) if args.roster else None
    json_path = args.out.with_suffix(".json")
    check = _spoken_check(args, recap, json_path)
    kept, dropped = cut_to_the_record(check, recap, lines, roster)
    save_script(kept, args.out, json_path)
    for line in dropped:
        print(f"dropped {line.speaker}: {line.text}")
    report = judge(check, recap, kept, roster)
    print(f"wrote {args.out} and {json_path}")
    print(report.render())
    return _exit(report)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m civiccast_brief.script")
    commands = parser.add_subparsers(dest="command", required=True)

    write = commands.add_parser("write", help="write a script from a recap, then check it")
    write.add_argument("--recap", type=Path, required=True)
    write.add_argument("--out", type=Path, required=True, help="the spoken script (.txt)")
    write.add_argument("--feedback", type=Path, help="checker problems to fix on a rerun")
    write.add_argument(
        "--model",
        help="an Ollama model, tried first, then the rest of the ladder (default: the --city "
        "pick in models.json, or the ladder)",
    )
    write.add_argument("--city", type=Path, help="city folder (models.json)")
    write.add_argument(
        "--roster",
        type=Path,
        help="the body's roster file: a member's bare first name prints as the record's full name",
    )
    write.set_defaults(run=_write)

    check = commands.add_parser("check", help="check a script (script.json) against a recap")
    check.add_argument("--recap", type=Path, required=True)
    check.add_argument("--script", type=Path, required=True)
    check.add_argument("--model-check", action="store_true", help="also ask the model per line")
    check.add_argument(
        "--model",
        default=None,
        help="an Ollama model for --model-check, tried first, then the rest of the ladder "
        "(default: the ladder)",
    )
    check.add_argument("--report", type=Path, help="also write the report to this file")
    check.add_argument(
        "--ask-again",
        action="store_true",
        help="read every line again that an earlier run did not find proven",
    )
    check.add_argument(
        "--roster",
        type=Path,
        help="the body's roster file: a member's full name is allowed where a claim prints the first",
    )
    check.add_argument("--city", type=Path, help="city folder (rosters)")
    check.set_defaults(run=_check)

    repair = commands.add_parser("repair", help="drop lines that add facts, then re-check")
    repair.add_argument("--recap", type=Path, required=True)
    repair.add_argument("--script", type=Path, required=True, help="script.json to repair")
    repair.add_argument("--out", type=Path, required=True, help="the repaired script (.txt)")
    repair.add_argument(
        "--roster",
        type=Path,
        help="the body's roster file: a member's full name is allowed where a claim prints the first",
    )
    repair.add_argument("--city", type=Path, help="city folder (rosters)")
    repair.set_defaults(run=_repair)

    for command in (write, check, repair):
        command.add_argument(
            "--story",
            type=Path,
            help="the finished story (article.json): the only facts the script may use",
        )
        command.add_argument(
            "--db",
            type=Path,
            help="review database: the --story as it is on the desk; one held or killed is refused",
        )

    roundup = commands.add_parser("roundup", help="combine meeting recaps into one roundup recap")
    roundup.add_argument("--recap", type=Path, action="append", required=True)
    roundup.add_argument("--out", type=Path, required=True, help="the roundup recap.json")
    roundup.add_argument(
        "--city", type=Path, help="the city folder: a board it shares from another city counts"
    )
    roundup.set_defaults(run=_roundup)

    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except StoryError as exc:
        print(f"{args.command} failed: {exc}", file=sys.stderr)
        return 1
