"""Parse weekly run logs into the facts the mission-control page needs."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

_TIMESTAMP = re.compile(r"^(?:\ufeff)?(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})\s+(.*)$")
_LOG_STAMP = re.compile(r"^(?:publish-)?(\d{4}-\d{2}-\d{2})_(\d{4})\.log$")
_WEEKLY_EXIT = re.compile(r"\bweekly run exit code (-?\d+)\b")
_PUBLISH_EXIT = re.compile(r"\bpublish exit code (-?\d+)\b")
#: The deploy scripts stop here, before the site itself is sent.
_UPLOAD_FAILED = re.compile(r"\bupload failed for\b")
_DEPLOY_EXIT = re.compile(r"\bdeploy exit code (-?\d+)\b")
_ROUNDUP_FAILED = re.compile(r"\broundup: failed:\s*(.+)$")
_ROUNDUP_DONE = re.compile(r"\broundup: done \((\d+) meetings?\)")
_ROUNDUP_NOT_MADE = re.compile(r"\broundup: not made \((.+)\)$")
_ROUNDUP_OFF = re.compile(r"\broundup: off$")
_ROUNDUP_SKIPPED = re.compile(r"\broundup: skipped \((.+)\)$")
_CHECK_RESULT = re.compile(r"\bCHECK RESULT:\s*(PASS|FAIL)\b")
_CHECK_ERROR = re.compile(r"\bERROR\s+([A-Za-z_][\w-]*):\s*(.+)$", re.IGNORECASE)
_CHECK_SUMMARY = re.compile(r"^(?:Article|Script|Deterministic|Model check):", re.IGNORECASE)
_CHECK_SCRIPT_LINE = re.compile(r"^line\s+\d+\s+\[", re.IGNORECASE)
_CHECK_ARTICLE_ISSUE = re.compile(
    r"^(?P<where>\S(?:.*?\S)?)\s+(?P<code>[A-Za-z_][\w-]*):\s*(?P<message>.+)$"
)
_MEETING_FAILURE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}\s+.+?):\s+(?:brief\s+)?failed:\s*(.+)$",
    re.IGNORECASE,
)
_DOCUMENT_PROBLEM = re.compile(r"^(\d{4}-\d{2}-\d{2}\s+.+?):\s+DOCUMENT PROBLEM:\s*(.+)$")
_AUDIO_PROBLEM = re.compile(r"^(\d{4}-\d{2}-\d{2}\s+.+?):\s+AUDIO PROBLEM:\s*(.+)$")
_PARTIAL_PROBLEM = re.compile(r"^partial source problem:\s*(.+)$", re.IGNORECASE)
#: Lines about a meeting that may hold the word "failed" and are not a failed meeting.
_NOT_FAILURES = (_DOCUMENT_PROBLEM, _AUDIO_PROBLEM, _PARTIAL_PROBLEM)
_TRACEBACK_START = "Traceback (most recent call last):"
_EXPORT_RESULT = re.compile(r"\b(\d+) exported,\s*(\d+) skipped\b")
_MINUTES_PENDING = re.compile(r"\bminutes:\s*not published yet\b", re.IGNORECASE)
_DEPLOYMENT_COMPLETE = re.compile(
    r"Deployment complete!\s+Take a peek over at\s+(https?://[^\s\"']+)"
)
_SOURCE_PROBLEM = re.compile(r"^source problem:\s*(.+)$", re.IGNORECASE)
_RECEIPT_MARKER = re.compile(r"\[receipt\]|ModelReceipt\(")
_FALLBACK_MODEL = re.compile(
    r"\bmodel\s+([^\s,)]+)\s+fallback_from=(?:claude|ollama|commandcode|opencode):([^\s,)]+)",
    re.IGNORECASE,
)
_SKILL_RUN = re.compile(r"\bskill run\b", re.IGNORECASE)
_SKILL_MODEL = re.compile(r"\bmodel(?:\s*=\s*|\s+)([^\s,)]+)")
_FALLBACK_SECONDS = re.compile(r"\((\d+(?:\.\d+)?)s,")


def log_started_at(path: Path) -> datetime:
    """A log's start time from its filename, else its modified time, in local time."""
    match = _LOG_STAMP.match(path.name)
    if match is not None:
        try:
            return datetime.strptime(f"{match[1]} {match[2]}", "%Y-%m-%d %H%M").astimezone()
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime).astimezone()


@dataclass(frozen=True)
class ModelCall:
    """One model call found in a log receipt."""

    at: datetime
    provider: str
    model: str
    task: str
    seconds: float
    tokens_in: int
    tokens_out: int
    fallback: bool
    source: str

    def to_dict(self) -> dict[str, object]:
        return {
            "at": self.at.isoformat(),
            "provider": self.provider,
            "model": self.model,
            "task": self.task,
            "seconds": self.seconds,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "fallback": self.fallback,
            "source": self.source,
        }


@dataclass(frozen=True)
class LogEvent:
    """A run or deploy event for the activity timeline."""

    at: datetime
    kind: str
    ok: bool
    label: str
    city: str = ""
    detail: str = ""


@dataclass
class LogSummary:
    """What one weekly or publish log says."""

    path: Path | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    weekly_exit_code: int | None = None
    publish_exit_code: int | None = None
    deploy_exit_code: int | None = None
    roundup_status: str = ""
    roundup_detail: str = ""
    roundup_meetings: int | None = None
    check_result: str = ""
    exported: int | None = None
    skipped: int | None = None
    minutes_pending: bool = False
    deploy_url: str = ""
    source_problems: list[str] = field(default_factory=list[str])
    #: The parts of a source that could not be read; the run goes on and is not a failed one.
    partial_problems: list[str] = field(default_factory=list[str])
    #: "<day> <meeting>: <what> could not be fetched: <why>", one for each document.
    document_problems: list[str] = field(default_factory=list[str])
    #: "<day> <meeting>: <how much sound for how long a recording>".
    audio_problems: list[str] = field(default_factory=list[str])
    check_failures: list[str] = field(default_factory=list[str])
    check_evidence: str = ""
    meeting_failures: list[str] = field(default_factory=list[str])
    meeting_evidence: str = ""
    traceback: str = ""
    model_calls: list[ModelCall] = field(default_factory=list[ModelCall])
    events: list[LogEvent] = field(default_factory=list[LogEvent])

    @property
    def run_exit_code(self) -> int | None:
        if self.weekly_exit_code is not None:
            return self.weekly_exit_code
        return self.publish_exit_code

    @property
    def failed(self) -> bool:
        run_code = self.run_exit_code
        return bool(
            (run_code is not None and run_code != 0)
            or (self.deploy_exit_code is not None and self.deploy_exit_code != 0)
            or self.roundup_status == "failed"
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "path": str(self.path) if self.path else None,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "weekly_exit_code": self.weekly_exit_code,
            "publish_exit_code": self.publish_exit_code,
            "deploy_exit_code": self.deploy_exit_code,
            "roundup_status": self.roundup_status,
            "roundup_detail": self.roundup_detail,
            "roundup_meetings": self.roundup_meetings,
            "check_result": self.check_result,
            "exported": self.exported,
            "skipped": self.skipped,
            "minutes_pending": self.minutes_pending,
            "deploy_url": self.deploy_url,
            "source_problems": list(self.source_problems),
            "partial_problems": list(self.partial_problems),
            "document_problems": list(self.document_problems),
            "audio_problems": list(self.audio_problems),
            "check_failures": list(self.check_failures),
            "check_evidence": self.check_evidence,
            "meeting_failures": list(self.meeting_failures),
            "meeting_evidence": self.meeting_evidence,
            "traceback": self.traceback,
            "model_calls": [call.to_dict() for call in self.model_calls],
            "events": [
                {
                    "at": event.at.isoformat(),
                    "kind": event.kind,
                    "ok": event.ok,
                    "label": event.label,
                    "city": event.city,
                    "detail": event.detail,
                }
                for event in self.events
            ],
        }


def _local_moment(text: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment.astimezone() if moment.tzinfo is None else moment


def _field(text: str, name: str) -> str:
    """Read a ``name=value`` or ``name='value'`` field from a receipt line."""
    match = re.search(rf"\b{re.escape(name)}=(?:'([^']*)'|([^\s,)]+))", text)
    if match is None:
        return ""
    return next((part for part in match.groups() if part is not None), "").strip()


def _number(text: str, name: str) -> float | None:
    value = _field(text, name)
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _int(text: str, name: str) -> int:
    match = re.search(rf"\b{re.escape(name)}=(\d+)", text)
    return int(match[1]) if match else 0


def _parse_model_call(message: str, at: datetime, source: str) -> ModelCall | None:
    if not _RECEIPT_MARKER.search(message):
        return None
    provider = _field(message, "provider")
    model = _field(message, "model")
    if not provider or not model:
        return None
    seconds = _number(message, "seconds")
    if seconds is None:
        seconds = _number(message, "secs")
    if seconds is None:
        seconds = 0.0
    task = _field(message, "task")
    tokens_in = _int(message, "in")
    tokens_out = _int(message, "out")
    detail = _field(message, "detail")
    fallback = "fallback_from=" in message.lower() or "fallback" in detail.lower()
    return ModelCall(
        at=at,
        provider=provider.lower(),
        model=model,
        task=task,
        seconds=max(0.0, seconds),
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        fallback=fallback,
        source=source,
    )


def _fallback_provider(message: str, model: str) -> str:
    """The provider that answered, from the line's own provider field or the model name."""
    named = _field(message, "provider").lower()
    if named:
        return named
    low = model.lower()
    if "deepseek/" in low:
        return "commandcode"
    if low == "deepseek-v4.1-flash" or low.startswith("opencode"):
        return "opencode"
    if "deepseek" in low:
        return "ollama"
    return "claude"


def _parse_fallback_call(message: str, at: datetime, source: str) -> ModelCall | None:
    if _SKILL_RUN.search(message):
        match = _SKILL_MODEL.search(message)
        if match is None:
            return None
        model = match[1]
        seconds_match = _FALLBACK_SECONDS.search(message)
        seconds = float(seconds_match[1]) if seconds_match else 0.0
        provider = _field(message, "provider").lower() or _fallback_provider(message, model)
        fallback = "fallback_from=" in message.lower() or "fallback" in message.lower()
        return ModelCall(
            at=at,
            provider=provider,
            model=model,
            task="article",
            seconds=max(0.0, seconds),
            tokens_in=0,
            tokens_out=0,
            fallback=fallback,
            source=source,
        )
    match = _FALLBACK_MODEL.search(message)
    if match is None:
        return None
    model = match[1]
    seconds_match = _FALLBACK_SECONDS.search(message)
    seconds = float(seconds_match[1]) if seconds_match else 0.0
    provider = _fallback_provider(message, model)
    return ModelCall(
        at=at,
        provider=provider,
        model=model,
        task="article" if "skill run" in message.lower() else "",
        seconds=max(0.0, seconds),
        tokens_in=0,
        tokens_out=0,
        fallback=True,
        source=source,
    )


def _parse_check_issue(message: str) -> tuple[str, str] | None:
    """One indented check issue: its summary text and the issue line."""
    line = message.strip()
    error = _CHECK_ERROR.search(line)
    if error is not None:
        return error[2].strip(), line
    if _CHECK_SCRIPT_LINE.match(line):
        return None
    article = _CHECK_ARTICLE_ISSUE.fullmatch(line)
    if article is not None:
        return article["message"].strip(), line
    return None


def _latest_check_failures(
    messages: list[str], *, before: int | None = None
) -> tuple[list[str], str]:
    """The last FAIL check block before ``before``; a later PASS clears an earlier fail."""
    blocks: list[tuple[int, str, list[tuple[str, str]]]] = []
    outcome = ""
    issues: list[tuple[str, str]] = []
    start = 0
    in_block = False
    saw_indented = False

    def finish_block() -> None:
        nonlocal in_block, issues, saw_indented
        if in_block:
            blocks.append((start, outcome, _dedupe_issues(issues)))
        issues = []
        in_block = False
        saw_indented = False

    for index, message in enumerate(messages):
        line = message.strip()
        if not line:
            continue
        result = _CHECK_RESULT.search(line)
        if result is not None:
            finish_block()
            start = index
            outcome = result[1].upper()
            issues = []
            in_block = True
            saw_indented = False
            continue
        if not in_block:
            continue
        if not saw_indented and _CHECK_SUMMARY.match(line):
            continue
        if message[:1].isspace():
            saw_indented = True
            issue = _parse_check_issue(message)
            if issue is not None:
                issues.append(issue)
            continue
        finish_block()
    finish_block()

    chosen: list[tuple[str, str]] | None = None
    for index, block_outcome, block_issues in blocks:
        if before is not None and index >= before:
            break
        if block_outcome == "PASS":
            chosen = None
        elif block_outcome == "FAIL":
            chosen = block_issues
    if not chosen:
        return [], ""
    return [issue for issue, _raw in chosen], chosen[0][1]


def _dedupe_issues(issues: list[tuple[str, str]]) -> list[tuple[str, str]]:
    seen: set[str] = set()
    unique: list[tuple[str, str]] = []
    for message, raw in issues:
        if message in seen:
            continue
        seen.add(message)
        unique.append((message, raw))
    return unique


def _meeting_failures(messages: list[str]) -> tuple[list[str], str]:
    """The first failed-meeting line, with a count of the others and its raw evidence."""
    failed: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for message in messages:
        match = _MEETING_FAILURE.fullmatch(message)
        if match is None or any(pattern.match(message) for pattern in _NOT_FAILURES):
            continue
        title = match[1].strip()
        reason = match[2].strip()
        if not reason or (title, reason) in seen:
            continue
        seen.add((title, reason))
        failed.append((title, reason, message))
    if not failed:
        return [], ""
    first_title, first_reason, raw = failed[0]
    summary = f"{first_title} failed: {first_reason}"
    if len(failed) > 1:
        summary += f" and {len(failed) - 1} more"
    return [summary], raw


def _traceback_line(lines: list[str] | tuple[str, ...]) -> str:
    """The last meaningful line of the final Traceback in a log."""
    active = False
    candidate = ""
    for raw in lines:
        line = raw.rstrip("\r\n").lstrip("\ufeff")
        if not line.strip():
            continue
        stamp = _TIMESTAMP.match(line)
        message = stamp[2] if stamp is not None else line
        stripped = message.strip()
        if _TRACEBACK_START in stripped:
            active = True
            candidate = ""
            continue
        if not active:
            continue
        if (
            _WEEKLY_EXIT.search(stripped)
            or _PUBLISH_EXIT.search(stripped)
            or _DEPLOY_EXIT.search(stripped)
            or _ROUNDUP_FAILED.search(stripped)
            or stripped.lower().startswith(("source problem:", "partial source problem:"))
        ):
            active = False
            continue
        if message.startswith((" ", "\t", "~", "^")) or stripped.startswith('File "'):
            continue
        if stripped.startswith(
            ("During handling of the above exception", "The above exception was the direct cause")
        ):
            continue
        candidate = stripped
    return candidate


def parse_log_lines(
    lines: list[str] | tuple[str, ...], *, path: Path | None = None, now: datetime | None = None
) -> LogSummary:
    """Parse a complete weekly/publish log. ``now`` is used only for missing line times."""
    summary = LogSummary(path=path)
    fallback_time = (now or datetime.now().astimezone()).astimezone()
    if path is not None:
        try:
            summary.started_at = log_started_at(path)
            fallback_time = summary.started_at
        except OSError:
            pass
    last_at = fallback_time
    source = str(path) if path is not None else "log"
    messages: list[str] = []
    check_messages: list[str] = []
    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line:
            continue
        content_line = line.lstrip("\ufeff")
        stamp = _TIMESTAMP.match(content_line)
        if stamp is not None:
            parsed = _local_moment(stamp[1])
            if parsed is not None:
                last_at = parsed
                if summary.started_at is None:
                    summary.started_at = parsed
            message = stamp[2].strip()
            remainder = content_line[len(stamp[1]) :]
            check_message = remainder[1:] if remainder[:1].isspace() else remainder
        else:
            message = content_line.strip()
            check_message = content_line
        if not message:
            continue
        messages.append(message)
        check_messages.append(check_message)

        if code := _WEEKLY_EXIT.search(message):
            summary.weekly_exit_code = int(code[1])
            summary.finished_at = last_at
        elif code := _PUBLISH_EXIT.search(message):
            summary.publish_exit_code = int(code[1])
            summary.finished_at = last_at
        elif code := _DEPLOY_EXIT.search(message):
            summary.deploy_exit_code = int(code[1])
            summary.finished_at = last_at
        elif _UPLOAD_FAILED.search(message):
            summary.deploy_exit_code = 1
            summary.finished_at = last_at
        elif failed := _ROUNDUP_FAILED.search(message):
            summary.roundup_status = "failed"
            summary.roundup_detail = failed[1].strip()
            summary.roundup_meetings = None
        elif done := _ROUNDUP_DONE.search(message):
            summary.roundup_status = "done"
            summary.roundup_meetings = int(done[1])
            summary.roundup_detail = done[0].strip()
        elif not_made := _ROUNDUP_NOT_MADE.search(message):
            summary.roundup_status = "not_made"
            summary.roundup_detail = not_made[1].strip()
            summary.roundup_meetings = None
        elif _ROUNDUP_OFF.search(message):
            summary.roundup_status = "off"
            summary.roundup_detail = ""
            summary.roundup_meetings = None
        elif skipped := _ROUNDUP_SKIPPED.search(message):
            summary.roundup_status = "skipped"
            summary.roundup_detail = skipped[1].strip()
            summary.roundup_meetings = None
        elif check := _CHECK_RESULT.search(message):
            summary.check_result = check[1].upper()
        elif exported := _EXPORT_RESULT.search(message):
            summary.exported = int(exported[1])
            summary.skipped = int(exported[2])
        elif _MINUTES_PENDING.search(message):
            summary.minutes_pending = True
        elif deploy := _DEPLOYMENT_COMPLETE.search(message):
            summary.deploy_url = deploy[1].rstrip(".,)")
        elif problem := _PARTIAL_PROBLEM.search(message):
            summary.partial_problems.append(problem[1].strip())
        elif problem := _SOURCE_PROBLEM.search(message):
            summary.source_problems.append(problem[1].strip())
        elif document := _DOCUMENT_PROBLEM.match(message):
            summary.document_problems.append(f"{document[1]}: {document[2].strip()}")
        elif audio := _AUDIO_PROBLEM.match(message):
            summary.audio_problems.append(f"{audio[1]}: {audio[2].strip()}")

        call = _parse_model_call(message, last_at, source)
        if call is None:
            call = _parse_fallback_call(message, last_at, source)
        if call is not None:
            summary.model_calls.append(call)

    check_before: int | None = None
    if summary.roundup_status == "failed":
        for index, content in enumerate(check_messages):
            if _ROUNDUP_FAILED.search(content.strip()):
                check_before = index
    summary.check_failures, summary.check_evidence = _latest_check_failures(
        check_messages, before=check_before
    )
    summary.meeting_failures, summary.meeting_evidence = _meeting_failures(messages)
    summary.traceback = _traceback_line(lines)

    if (
        summary.started_at is not None
        and summary.finished_at is None
        and (summary.deploy_exit_code is not None or summary.deploy_url)
    ):
        # A log without a wrapper exit is still useful; the last known line marks its finish.
        summary.finished_at = last_at
    _append_events(summary)
    return summary


def _append_events(summary: LogSummary) -> None:
    at = summary.finished_at or summary.started_at
    if at is None:
        return
    path = summary.path
    city = ""
    is_publish = False
    if path is not None:
        is_publish = path.name.startswith("publish-")
        for part in path.parts:
            if part.startswith("weekly-"):
                city = "longmont" if part == "weekly-real" else part.removeprefix("weekly-")
                break
    code = summary.run_exit_code
    if code is not None:
        summary.events.append(
            LogEvent(
                at=summary.started_at or at,
                kind="run",
                ok=code == 0,
                label=f"{'Publish' if is_publish else 'Weekly'} run exit {code}",
                city=city,
                detail=str(path or ""),
            )
        )
    if summary.deploy_exit_code is not None:
        summary.events.append(
            LogEvent(
                at=at,
                kind="deploy",
                ok=summary.deploy_exit_code == 0,
                label=f"Deploy exit {summary.deploy_exit_code}",
                city=city,
                detail=summary.deploy_url,
            )
        )


def parse_log_file(path: Path, *, now: datetime | None = None) -> LogSummary:
    """Read one log file, decoding replacement characters rather than failing."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return LogSummary(path=path, started_at=log_started_at(path) if path.exists() else now)
    return parse_log_lines(text.splitlines(), path=path, now=now)
