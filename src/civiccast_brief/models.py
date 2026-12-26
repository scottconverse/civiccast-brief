"""Which model writes each task, set per city in ``models.json`` (the desk's Models screen edits it).

The file sits in the city folder::

    {
      "format": 1,
      "tasks": {
        "recap":   {"default": "ollama:deepseek-v4.1-flash:1214-cloud",
                    "bodies": {"City Council": "claude:claude-opus-5-5"}},
        "judge":   {...}, "article": {...}, "script": {...}, "roundup": {...}
      }
    }

A pick is ``provider:model``. Providers:

- ``ollama``: the local Ollama chat in ``script/llm.py`` (DeepSeek by default).
- ``claude``: ``claude -p`` on the owner's Claude subscription (OAuth). The child process gets no
  ``ANTHROPIC_API_KEY`` or ``ANTHROPIC_AUTH_TOKEN``, so it can never bill an API key. The prompt
  goes on stdin and ``--output-format json`` returns the text.

With no file, or for a task the file leaves out, the built-in picks apply: Claude for
"City Council", DeepSeek for every other body. For a task the file lists, the file is the whole
answer: a body in its "bodies" gets that pick, every other body gets its "default".

``complete_for(city_dir, task, body)`` returns a ``Complete``: prompt in, (text, receipt) out,
the shape ``meeting/pipeline.py`` takes. The receipt says provider, model and seconds.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from civiccast_brief.claude_lock import claude_turn
from civiccast_brief.script import llm
from civiccast_brief.speech.windows_process import run_to_deadline

TASKS: Final = ("recap", "judge", "article", "script", "roundup")
PROVIDERS: Final = ("claude", "ollama")
SETTINGS_NAME: Final = "models.json"
FORMAT: Final = 1

DEEPSEEK: Final = f"ollama:{llm.DEFAULT_MODEL}"
CLAUDE: Final = "claude:claude-opus-5-5"
#: The built-in pick for a body when models.json says nothing about it.
BODY_DEFAULTS: Final = {"City Council": CLAUDE}
#: Picks the Models screen offers; a pick already in the file is offered too.
CHOICES: Final = (
    "claude:claude-opus-5-5",
    "claude:claude-sonnet-5-5",
    "claude:claude-haiku-5-5",
    DEEPSEEK,
)
CLAUDE_TIMEOUT_S: Final = 1800
#: Credentials that would make ``claude`` bill an API key instead of the subscription.
API_KEY_VARS: Final = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
#: DeepSeek v4.1 Flash's real context window; the CLI would otherwise assume 200,000.
DEEPSEEK_CONTEXT_WINDOW: Final = 1_048_576
#: The subscription's long-lived sign-in (``claude setup-token``), when the PC uses one.
SIGN_IN_TOKEN: Final = "CLAUDE_CODE_OAUTH_TOKEN"
#: All the story writer's child gets of this PC's environment: what Windows and the CLI need to
#: start, find the sign-in and reach the network. A name not listed here is not passed on.
AGENT_ENV_VARS: Final = frozenset(
    (
        # Where programs, the user's folders and temporary files are.
        "PATH", "PATHEXT", "COMSPEC", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "OS",
        "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA", "APPDATA",
        "LOCALAPPDATA", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "USERNAME", "USERDOMAIN",
        "TEMP", "TMP", "TMPDIR", "HOME", "USER", "SHELL", "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS", "LANG", "LC_ALL", "TZ", "PYTHONUTF8", "PYTHONIOENCODING",
        # The CLI's own sign-in, and a network that needs a proxy or its own certificate.
        SIGN_IN_TOKEN, "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_GIT_BASH_PATH",
        "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "NODE_EXTRA_CA_CERTS",
    )
)  # fmt: skip
#: No MCP servers for an agent run (TownReporter D174): their tool lists cost ~165k tokens a
#: turn, no desk prompt uses an MCP tool, and each one is a way out of the run folder.
NO_MCP_ARGS: Final = (
    "--strict-mcp-config",
    "--mcp-config",
    json.dumps({"mcpServers": {}}),
)
#: A usage limit on the subscription that should send the rest of the run to DeepSeek.
#: Only anchored phrases: council text says "Ordinance 429", "water quota" and "rate limit"
#: all the time, and a JSON envelope carries a run time such as ``"duration_ms":429``.
USAGE_LIMIT_RE: Final = re.compile(
    r"hit your .{0,40}?limit"
    r"|usage limit"
    r"|out of usage credits"
    r"|rate limit\s+(?:reached|exceeded)"
    r"|429 Too Many Requests"
    r"|quota exceeded",
    re.IGNORECASE,
)
#: The ``claude`` CLI's sign-in failures. Narrow phrases, judged on ``error_text`` only.
SIGNED_OUT_RE: Final = re.compile(
    r"failed to authenticate"
    r"|oauth session expired"
    r"|oauth token (?:has )?(?:been )?(?:expired|revoked)"
    r"|not logged in"
    r"|(?<!\S)run /login\b"
    r"|invalid authentication credentials",
    re.IGNORECASE,
)
#: ``resets 11:10am`` (or a whole hour, ``resets 3pm``); the local clock, as the CLI prints it.
RESET_RE: Final = re.compile(r"resets\s+(\d{1,2})(?::(\d{2}))?\s*([ap]m)", re.IGNORECASE)
#: The longest a usage limit may keep Claude skipped without a closer reset time.
MAX_SKIP_S: Final = 6 * 3600

#: When Claude may be tried again, as a ``time.time()`` stamp. 0 means "now".
_claude_skip_until: float = 0.0

Complete = Callable[[str], tuple[str, Any]]
#: Runs one command with stdin text; returns (exit code, stdout, stderr). Tests pass a stand-in.
Runner = Callable[[list[str], str, Mapping[str, str]], tuple[int, str, str]]
#: The Ollama chat; tests pass a stand-in.
Chat = Callable[..., tuple[str, Any]]


class ModelSettingsError(ValueError):
    """models.json is unreadable or holds a pick that is not ``provider:model``."""


class ModelCallError(RuntimeError):
    """The model ran but gave no usable answer."""


class ModelCallTimeout(ModelCallError):
    """Claude ran past its time and was stopped. Each such call costs up to 45 minutes, so a
    caller with many calls to make ends its meeting instead of trying the next one."""


class BackupCutOff(ModelCallError, llm.ModelCutOff):
    """The backup for Claude hit its output cap. It is a cut-off too, so a caller that asks again
    for less does so whichever model answered."""


@dataclass(frozen=True)
class ModelReceipt:
    provider: str
    model: str
    seconds: float
    task: str = ""
    body: str = ""
    detail: str = ""

    def line(self) -> str:
        extra = f" {self.detail}" if self.detail else ""
        return (
            f"[receipt] task={self.task} body={self.body!r} provider={self.provider} "
            f"model={self.model} secs={self.seconds:.1f}{extra}"
        )


@dataclass
class TaskPicks:
    default: str = ""
    bodies: dict[str, str] = field(default_factory=dict)


def default_picks() -> TaskPicks:
    """DeepSeek for every body, Claude for the bodies in BODY_DEFAULTS."""
    return TaskPicks(default=DEEPSEEK, bodies=dict(BODY_DEFAULTS))


@dataclass
class ModelSettings:
    tasks: dict[str, TaskPicks] = field(default_factory=dict)

    def pick(self, task: str, body: str) -> str:
        """The pick for one task and body: the body's override, else the task's default."""
        if task not in TASKS:
            raise ModelSettingsError(f"unknown task {task!r}; tasks are {', '.join(TASKS)}")
        picks = self.tasks.get(task) or default_picks()
        return picks.bodies.get(" ".join(body.split()), picks.default or DEEPSEEK)

    def to_json(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "tasks": {
                task: {"default": p.default or DEEPSEEK, "bodies": dict(sorted(p.bodies.items()))}
                for task in TASKS
                for p in [self.tasks.get(task) or default_picks()]
            },
        }


def split_pick(pick: str) -> tuple[str, str]:
    """``"claude:claude-opus-5-5"`` -> ("claude", "claude-opus-5-5"). Refuses anything else."""
    provider, sep, model = str(pick).strip().partition(":")
    if not sep or provider not in PROVIDERS or not model.strip() or any(c.isspace() for c in model):
        raise ModelSettingsError(
            f"{pick!r} is not a model pick; write provider:model, for example {CLAUDE!r} or "
            f"{DEEPSEEK!r} (providers: {', '.join(PROVIDERS)})"
        )
    return provider, model


def parse_settings(data: Any) -> ModelSettings:
    if not isinstance(data, dict) or not isinstance(data.get("tasks", {}), dict):
        raise ModelSettingsError('models.json must be an object with a "tasks" object')
    settings = ModelSettings()
    for task, raw in data.get("tasks", {}).items():
        if task not in TASKS:
            raise ModelSettingsError(f"unknown task {task!r}; tasks are {', '.join(TASKS)}")
        if not isinstance(raw, dict):
            raise ModelSettingsError(f"task {task!r} must be an object")
        default = str(raw.get("default", DEEPSEEK))
        split_pick(default)
        bodies_raw = raw.get("bodies") or {}
        if not isinstance(bodies_raw, dict):
            raise ModelSettingsError(f'"bodies" of task {task!r} must be an object')
        bodies: dict[str, str] = {}
        for body, pick in bodies_raw.items():
            name = " ".join(str(body).split())
            if not name:
                raise ModelSettingsError(f"task {task!r} has a blank body name")
            split_pick(str(pick))
            bodies[name] = str(pick)
        settings.tasks[task] = TaskPicks(default=default, bodies=bodies)
    return settings


def load_settings(city_dir: str | Path) -> ModelSettings:
    path = Path(city_dir) / SETTINGS_NAME
    if not path.exists():
        return ModelSettings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ModelSettingsError(f"{path} is not readable JSON: {exc}") from exc
    return parse_settings(data)


def save_settings(city_dir: str | Path, settings: ModelSettings) -> Path:
    """Write models.json (through a temporary file, so a crash never leaves half a file)."""
    path = Path(city_dir) / SETTINGS_NAME
    text = json.dumps(settings.to_json(), indent=2, ensure_ascii=False) + "\n"
    parse_settings(json.loads(text))
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    return path


def child_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for ``claude -p``: everything but API-key credentials."""
    env = dict(os.environ if base is None else base)
    for name in API_KEY_VARS:
        env.pop(name, None)
    return env


def agent_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for the story writer, which reads text from the internet and has tools.

    Only the listed variables, and the CLI is told to keep credentials from the commands it runs,
    so the sign-in token cannot be printed into a story."""
    values = os.environ if base is None else base
    env = {name: value for name, value in values.items() if name.upper() in AGENT_ENV_VARS}
    env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] = "1"
    return env


def deepseek_child_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment that points the same ``claude`` CLI at local Ollama's DeepSeek.

    TownReporter's ``applyDeepSeekRelayEnv``: every Anthropic-shaped variable the CLI reads is
    set to the DeepSeek model, so the CLI never asks for a Claude model name. No API key is
    kept; the local server ignores the token.
    """
    env = child_env(base)
    # A DeepSeek model name is not one the CLI recognizes, so it would assume a 200,000-token
    # window; DeepSeek's real window is larger. TownReporter measured this thrash (Oct 20 2026).
    model = llm.DEFAULT_MODEL
    env.update(
        {
            "ANTHROPIC_BASE_URL": llm.DEFAULT_BASE_URL,
            "ANTHROPIC_AUTH_TOKEN": "ollama",
            "ANTHROPIC_API_KEY": "",
            "ANTHROPIC_MODEL": model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
            "ANTHROPIC_SMALL_FAST_MODEL": model,
            "CLAUDE_CODE_SUBAGENT_MODEL": model,
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(DEEPSEEK_CONTEXT_WINDOW),
        }
    )
    return env


def is_usage_limit(text: str | None) -> bool:
    """Whether model output says Claude's subscription allowance is spent."""
    return bool(text) and bool(USAGE_LIMIT_RE.search(str(text)))


def is_signed_out(text: str | None) -> bool:
    """Whether a failure says the ``claude`` CLI is not signed in."""
    return bool(text) and bool(SIGNED_OUT_RE.search(str(text)))


def backup_reason(text: str | None) -> str:
    """Why this failure sends the step to DeepSeek: usage_limit, signed_out, or "" (it does not)."""
    if is_usage_limit(text):
        return "usage_limit"
    if is_signed_out(text):
        return "signed_out"
    return ""


def error_text(out: str, err: str) -> str:
    """The failure text to judge for a usage limit or a sign-in failure.

    Only an ``is_error`` envelope's ``result`` plus stderr. Never the raw stdout JSON, whose
    ``duration_ms`` or other fields would look like a limit, and never an agent's final prose
    from a successful envelope.
    """
    try:
        data = json.loads(out)
    except (TypeError, ValueError):
        # Plain-text output: the message itself is the only error text there is.
        return f"{out}\n{err}"
    if isinstance(data, dict) and data.get("is_error"):
        return f"{data.get('result') or data.get('subtype') or ''}\n{err}"
    return err


def _reset_deadline(text: str, now: float | None = None) -> float:
    """The ``time.time()`` Claude may be tried again: the ``resets`` time, else an hour.

    ``now`` is a ``time.time()`` stamp for tests; production calls it with the real clock.
    Never raises: anything unparseable falls back to the 60-minute default.
    """
    now = time.time() if now is None else now
    match = RESET_RE.search(text or "")
    if not match:
        return now + 3600
    try:
        hour12 = int(match.group(1))
        minute = int(match.group(2)) if match.group(2) is not None else 0
        if not 1 <= hour12 <= 12 or not 0 <= minute <= 59:
            return now + 3600
        hour = hour12 % 12 + (12 if match.group(3).lower() == "pm" else 0)
        current = datetime.fromtimestamp(now).astimezone()
        target = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    except (TypeError, ValueError, OverflowError):
        return now + 3600
    delta = target.timestamp() - now
    if delta < -300:
        # More than five minutes ago: the same clock time tomorrow.
        target += timedelta(days=1)
    elif delta < 0:
        # The limit just reset: try Claude again soon, not tomorrow.
        return now + 60
    return min(target.timestamp(), now + MAX_SKIP_S)


def note_usage_limit(text: str) -> None:
    """Remember that Claude is out of allowance, so later calls skip straight to DeepSeek."""
    global _claude_skip_until
    _claude_skip_until = max(_claude_skip_until, _reset_deadline(text))


def claude_skipped() -> bool:
    """True while a usage limit seen earlier in this process is still in force."""
    return time.time() < _claude_skip_until


def reset_usage_limit() -> None:
    """Forget the skip window (tests and a new process)."""
    global _claude_skip_until
    _claude_skip_until = 0.0


def log_fallback(reason: str) -> None:
    """The one line every fallback prints, the same for a one-shot call and an agent run."""
    why = (
        "claude is signed out (run `claude auth login` to fix it)"
        if reason == "signed_out"
        else "claude usage limit"
    )
    print(
        f"model: {why}; this step falls back to DeepSeek ({llm.DEFAULT_MODEL}) reason={reason}",
        file=sys.stderr,
    )


def claude_command(model: str) -> list[str]:
    # No tools, no MCP servers, no saved session: a plain completion.
    return [
        "claude",
        "-p",
        "--output-format",
        "json",
        "--model",
        model,
        "--tools",
        "",
        "--strict-mcp-config",
        "--no-session-persistence",
    ]


def run_claude(
    args: list[str], stdin: str, env: Mapping[str, str], cwd: Path, timeout_s: float
) -> tuple[int, str, str]:
    """Run ``claude`` with these arguments in this PC's turn. One that hangs is stopped with
    everything it started, so it holds the turn no longer than ``timeout_s``."""
    # On Windows the npm install is claude.CMD, which subprocess finds only by its full path.
    program = shutil.which("claude")
    if program is None:
        raise ModelCallError("'claude' is not on PATH; install Claude Code and sign in")
    with claude_turn():
        try:
            done = run_to_deadline([program, *args], stdin, timeout_s, cwd=cwd, env=env)
        except subprocess.TimeoutExpired as exc:
            raise ModelCallTimeout(
                f"claude did not finish in {timeout_s / 60:g} minutes and was stopped"
            ) from exc
    return done.returncode, done.stdout, done.stderr


def run_process(cmd: list[str], stdin: str, env: Mapping[str, str]) -> tuple[int, str, str]:
    """Run one ``claude`` command in an empty folder, so the model sees no project files."""
    # A stopped program can hold the folder for a moment more; that must not hide its timeout.
    with tempfile.TemporaryDirectory(prefix="civiccast-model-", ignore_cleanup_errors=True) as cwd:
        return run_claude(cmd[1:], stdin, env, Path(cwd), CLAUDE_TIMEOUT_S)


def _deepseek_fallback(
    prompt: str,
    model: str,
    chat: Chat | None,
    task: str,
    body: str,
    original: str,
    reason: str,
) -> tuple[str, ModelReceipt]:
    """Run the same prompt on DeepSeek and mark the receipt as a fallback from Claude.

    If DeepSeek fails too, the error still carries why Claude was skipped.
    """
    try:
        text, receipt = ollama_complete(llm.DEFAULT_MODEL, chat=chat, task=task, body=body)(prompt)
    except Exception as exc:
        cause = f" (Claude said: {original.strip()[-300:]})" if original.strip() else ""
        error = BackupCutOff if isinstance(exc, llm.ModelCutOff) else ModelCallError
        raise error(
            f"the DeepSeek fallback from Claude (reason={reason}) also failed{cause}: {exc}"
        ) from exc
    detail = f"fallback_from=claude:{model} reason={reason}"
    if receipt.detail:
        detail = f"{detail} {receipt.detail}"
    return text, replace(receipt, detail=detail)


def claude_complete(
    model: str,
    *,
    runner: Runner = run_process,
    chat: Chat | None = None,
    task: str = "",
    body: str = "",
) -> Complete:
    def back_up(prompt: str, failure: str, why: str) -> tuple[str, ModelReceipt]:
        # Only a usage limit keeps Claude skipped: a sign-in can happen during the run.
        if why == "usage_limit":
            note_usage_limit(failure)
        log_fallback(why)
        return _deepseek_fallback(prompt, model, chat, task, body, failure, why)

    def complete(prompt: str) -> tuple[str, ModelReceipt]:
        if claude_skipped():
            log_fallback("usage_limit")
            return _deepseek_fallback(
                prompt,
                model,
                chat,
                task,
                body,
                "Claude usage limit still in force",
                "usage_limit",
            )
        started = time.monotonic()
        code, out, err = runner(claude_command(model), prompt, child_env())
        seconds = time.monotonic() - started
        try:
            data = json.loads(out)
        except ValueError as exc:
            failure = error_text(out, err)
            if why := backup_reason(failure):
                return back_up(prompt, failure, why)
            tail = (err or out).strip()[-300:]
            raise ModelCallError(f"claude -p exited {code} without JSON: {tail}") from exc
        if code != 0 or data.get("is_error") or data.get("subtype") not in (None, "success"):
            message = data.get("result") or data.get("subtype") or err.strip()[-300:]
            failure = error_text(out, err)
            if why := backup_reason(failure):
                return back_up(prompt, failure, why)
            raise ModelCallError(f"claude -p failed (exit {code}): {message}")
        text = data.get("result")
        if not isinstance(text, str) or not text.strip():
            raise ModelCallError("claude -p returned an empty answer")
        used = sorted((data.get("modelUsage") or {}).keys())
        detail = f"used={','.join(used)}" if used else ""
        if data.get("duration_ms") is not None:
            detail = f"{detail} duration_ms={data['duration_ms']}".strip()
        return text, ModelReceipt("claude", model, seconds, task, body, detail)

    return complete


def ollama_complete(
    model: str, *, chat: Chat | None = None, task: str = "", body: str = ""
) -> Complete:
    def complete(prompt: str) -> tuple[str, ModelReceipt]:
        started = time.monotonic()
        text, inner = (chat or llm.chat)(prompt, model=model)
        detail = inner.line().removeprefix("[receipt] ") if hasattr(inner, "line") else ""
        return text, ModelReceipt("ollama", model, time.monotonic() - started, task, body, detail)

    return complete


def complete_for(
    city_dir: str | Path,
    task: str,
    body: str,
    *,
    runner: Runner = run_process,
    chat: Chat | None = None,
) -> Complete:
    """The writer for one task and body, as models.json picks it."""
    provider, model = split_pick(load_settings(city_dir).pick(task, body))
    if provider == "claude":
        return claude_complete(model, runner=runner, chat=chat, task=task, body=body)
    return ollama_complete(model, chat=chat, task=task, body=body)
