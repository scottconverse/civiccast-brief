"""Which model writes each task, set per city in ``models.json`` (the desk's Models screen edits it).

The file sits in the city folder::

    {
      "format": 1,
      "tasks": {
        "recap":   {"default": "ollama:deepseek-v4.1-flash:1214-cloud",
                    "bodies": {"City Council": "claude:claude-opus-5-6"}},
        "judge":   {...}, "article": {...}, "script": {...}, "roundup": {...}
      }
    }

A pick is ``provider:model``. Providers:

- ``ollama``: the local Ollama chat in ``script/llm.py`` (DeepSeek by default).
- ``commandcode``: Command Code's OpenAI-compatible DeepSeek (key file at
  ``%USERPROFILE%\\.local\\share\\opencode\\commandcode.key``, or ``CIVICCAST_COMMANDCODE_KEY_FILE``).
- ``opencode``: OpenCode Go's OpenAI-compatible DeepSeek (key file at
  ``%USERPROFILE%\\.local\\share\\opencode\\opencodego.key``, or ``CIVICCAST_OPENCODE_KEY_FILE``).
- ``claude``: ``claude -p`` on the owner's Claude subscription (OAuth). The child process gets no
  ``ANTHROPIC_API_KEY`` or ``ANTHROPIC_AUTH_TOKEN``, so it can never bill an API key. The prompt
  goes on stdin and ``--output-format json`` returns the text.

Every model step tries the ladder in order: Ollama DeepSeek, Command Code DeepSeek, OpenCode Go
DeepSeek, then Claude (``claude-opus-5-6`` for the story tasks and City Council,
``claude-sonnet-5-6`` for the rest).
With no file, or for a task the file leaves out, the ladder is the pick. A pick in the file is
tried first, then the rest of the ladder. The story agent in ``article/skill.py`` uses the same
ladder.

``complete_for(city_dir, task, body)`` returns a ``Complete``: prompt in, (text, receipt) out,
the shape ``meeting/pipeline.py`` takes. The receipt says provider, model and seconds.
"""

from __future__ import annotations

import http.client
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from civiccast_brief.claude_lock import claude_turn
from civiccast_brief.script import llm
from civiccast_brief.speech.windows_process import run_to_deadline

TASKS: Final = ("recap", "judge", "article", "script", "roundup")
PROVIDERS: Final = ("claude", "ollama", "commandcode", "opencode")
SETTINGS_NAME: Final = "models.json"
FORMAT: Final = 1

DEEPSEEK: Final = f"ollama:{llm.DEFAULT_MODEL}"
COMMANDCODE_MODEL: Final = "deepseek/deepseek-v4.1-flash"
COMMANDCODE: Final = f"commandcode:{COMMANDCODE_MODEL}"
OPENCODE_MODEL: Final = "deepseek-v4.1-flash"
OPENCODE: Final = f"opencode:{OPENCODE_MODEL}"
CLAUDE: Final = "claude:claude-opus-5-6"
CLAUDE_SONNET: Final = "claude:claude-sonnet-5-6"
#: The story tasks always use Claude Opus when the Claude rung is reached.
STORY_TASKS: Final = ("article", "roundup")
#: The body that uses Claude Opus for every task.
COUNCIL_BODY: Final = "City Council"
#: Picks the Models screen offers; a pick already in the file is offered too.
CHOICES: Final = (
    "claude:claude-opus-5-6",
    "claude:claude-sonnet-5-6",
    "claude:claude-haiku-5-5",
    DEEPSEEK,
    COMMANDCODE,
    OPENCODE,
)
CLAUDE_TIMEOUT_S: Final = 1800
#: Command Code's OpenAI-compatible endpoint.
COMMANDCODE_URL: Final = "https://api.commandcode.ai/provider/v1/chat/completions"
#: The Anthropic-style base the ``claude`` CLI uses for Command Code.
COMMANDCODE_ANTHROPIC_BASE_URL: Final = "https://api.commandcode.ai/provider"
COMMANDCODE_USER_AGENT: Final = "civiccast-brief"
COMMANDCODE_TIMEOUT_S: Final = llm.TOTAL_TIMEOUT_S
#: The env variable that names another key file.
COMMANDCODE_KEY_FILE_ENV: Final = "CIVICCAST_COMMANDCODE_KEY_FILE"
#: The default key file, under the user's profile.
COMMANDCODE_KEY_RELATIVE: Final = Path(".local") / "share" / "opencode" / "commandcode.key"
#: OpenCode Go's OpenAI-compatible endpoint.
OPENCODE_URL: Final = "https://opencode.ai/inference/go/openai/v1/chat/completions"
#: The Anthropic-style base the ``claude`` CLI uses for OpenCode Go.
OPENCODE_ANTHROPIC_BASE_URL: Final = "https://opencode.ai/inference/go/anthropic"
OPENCODE_USER_AGENT: Final = "civiccast-brief"
OPENCODE_TIMEOUT_S: Final = llm.TOTAL_TIMEOUT_S
#: The env variable that names another OpenCode Go key file.
OPENCODE_KEY_FILE_ENV: Final = "CIVICCAST_OPENCODE_KEY_FILE"
#: The default OpenCode Go key file, under the user's profile.
OPENCODE_KEY_RELATIVE: Final = Path(".local") / "share" / "opencode" / "opencodego.key"
#: OpenCode asks each client for one steady id per conversation or run.
OPENCODE_SESSION_HEADER: Final = "x-opencode-session"
#: Credentials that would make ``claude`` bill an API key instead of the subscription.
API_KEY_VARS: Final = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
#: DeepSeek v4.1 Flash's real context window; the CLI would otherwise assume 200,000.
DEEPSEEK_CONTEXT_WINDOW: Final = 1_048_576
#: The CLI stops one answer at 32,000 tokens for a model it does not know. DeepSeek's thinking
#: counts toward that, and a story went over it (Jan 2 2027). The model allows 384,000.
DEEPSEEK_MAX_OUTPUT: Final = 128_000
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
#: A failed call's text can carry a Claude API-shaped key from a CLI's output.
_ANTHROPIC_KEY_RE: Final = re.compile(r"sk-ant-[A-Za-z0-9._-]+")
#: A usage limit on the subscription that should send the rest of the run to DeepSeek.
#: Only anchored phrases: council text says "Ordinance 429", "water quota" and "rate limit"
#: all the time, and a JSON envelope carries a run time such as ``"duration_ms":429``.
USAGE_LIMIT_RE: Final = re.compile(
    r"hit your .{0,40}?limit"
    r"|reached your .{0,40}?limit"
    r"|usage limit"
    r"|out of usage credits"
    r"|out of (?:usage )?credits?\b"
    r"|run out of (?:usage )?credits?\b"
    r"|no (?:more |remaining |usage )?credits?\b"
    r"|add usage credits"
    r"|credits spent"
    r"|credits?\s+(?:have been|has been|are|is|were)?\s*(?:used up|exhausted|depleted|spent)"
    r"|credit balance is too low"
    r"|insufficient (?:credits?|credit|balance|funds|quota)\b"
    r"|payment required"
    r"|rate limit\s+(?:reached|exceeded)"
    r"|too many requests"
    r"|429 Too Many Requests"
    r"|\bapi\s+error\s*[:=]?\s*429\b"
    r"|\brejected\s*\(429\)"
    r"|\bHTTP(?:\s+Error)?\s+429\b"
    r"|\bstatus\s*[:=]?\s*429\b"
    r"|\bcode\s*[:=]?\s*429\b"
    r"|\bHTTP(?:\s+Error)?\s+402\b"
    r"|\bstatus\s*[:=]?\s*402\b"
    r"|\bcode\s*[:=]?\s*402\b"
    r"|\b402\s+(?:payment required|insufficient credits)\b"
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
    r"|invalid authentication credentials"
    r"|\b(?:401|403)\b",
    re.IGNORECASE,
)
#: An HTTP 5xx error in the failure text.
SERVER_ERROR_RE: Final = re.compile(
    r"\b(?:http(?:\s+error)?|status(?:\s+code)?|server error|api error|upstream error"
    r"|error code|code|error)\s*[:=]?\s*5\d\d\b"
    r"|\b5\d\d\s+(?:internal server error|bad gateway|service unavailable|gateway time-?out"
    r"|overloaded)\b"
    r"|\b(?:internal server error|bad gateway|service unavailable|gateway time-?out"
    r"|overloaded)\b",
    re.IGNORECASE,
)
#: A failure that says the server itself could not be reached.
UNREACHABLE_RE: Final = re.compile(
    r"unreachable|connection\s*refused|connection reset|connection\s*error|failed to connect"
    r"|no connection could be made|fetch failed|econnrefused|connectionrefused|not running",
    re.IGNORECASE,
)
#: A failure that says the server timed out (the process timeouts are exceptions of their own).
TIMEOUT_RE: Final = re.compile(r"\btimed out\b|\btimeout\b|time-?out", re.IGNORECASE)
#: ``resets 11:10am`` (or a whole hour, ``resets 3pm``); the local clock, as the CLI prints it.
RESET_RE: Final = re.compile(r"resets\s+(\d{1,2})(?::(\d{2}))?\s*([ap]m)", re.IGNORECASE)
#: The longest a usage limit may keep Claude skipped without a closer reset time.
MAX_SKIP_S: Final = 6 * 3600
#: How long a DeepSeek provider is skipped after a usage limit (Claude uses the reset time).
DEEPSEEK_SKIP_S: Final = 15 * 60
#: How long a provider that timed out is skipped before it is tried again.
TIMEOUT_SKIP_S: Final = 30 * 60
#: Retired Claude model names read as their replacement (haiku-5-5 stays).
RETIRED_CLAUDE_MODELS: Final = {
    "claude-opus-5-5": "claude-opus-5-6",
    "claude-sonnet-5-5": "claude-sonnet-5-6",
}

#: When each provider may be tried again, as a ``time.time()`` stamp. No entry means "now".
_skip_until: dict[str, float] = {}
#: Providers that timed out, and when they may be tried again.
_timeout_until: dict[str, float] = {}

Complete = Callable[[str], tuple[str, Any]]
#: Runs one command with stdin text; returns (exit code, stdout, stderr). Tests pass a stand-in.
Runner = Callable[[list[str], str, Mapping[str, str]], tuple[int, str, str]]
#: The Ollama chat; tests pass a stand-in.
Chat = Callable[..., tuple[str, Any]]
#: Command Code's chat; tests pass a stand-in with the same (prompt, *, model, key) shape.
CommandCodeChat = Callable[..., tuple[str, Any]]
#: OpenCode Go's chat; tests pass a stand-in with the same (prompt, *, model, key) shape.
OpenCodeChat = Callable[..., tuple[str, Any]]


class ModelSettingsError(ValueError):
    """models.json is unreadable or holds a pick that is not ``provider:model``."""


class ModelCallError(RuntimeError):
    """The model ran but gave no usable answer."""


class ModelCallTimeout(ModelCallError):
    """Claude ran past its time and was stopped. A caller with many calls to make ends its
    meeting instead of trying the next one."""


class BackupCutOff(ModelCallError, llm.ModelCutOff):
    """A model hit its output cap on a rung. It is a cut-off too, so a caller that asks again
    for less does so whichever model answered."""


class BadAnswer(ModelCallError, llm.BadAnswer):
    """The call succeeded but its content was empty or unusable; do not step down."""


class AllModelsOut(ModelCallError, llm.ModelUnreachable):
    """Every rung is out. It is still a ``ModelUnreachable`` so a caller never calls an empty
    meeting "incomplete" or holds a story as "unsupported" because no model answered."""

    def __init__(self, message: str, failures: tuple[Any, ...] = ()) -> None:
        super().__init__(message)
        self.failures = tuple(failures)

    @property
    def all_timeout(self) -> bool:
        """True when every rung was out because it timed out."""
        return bool(self.failures) and all(
            getattr(failure, "reason", "") == "timeout" for failure in self.failures
        )


class RungOut(ModelCallError):
    """One rung is out for this step: go to the next rung."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class Rung:
    """One provider and model the ladder can try."""

    provider: str
    model: str

    def pick(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass(frozen=True)
class RungFailure:
    """Why one rung did not answer."""

    rung: Rung
    reason: str
    detail: str = ""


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
    """The ladder is the pick: its first rung is Ollama DeepSeek for every body."""
    return TaskPicks(default=DEEPSEEK)


@dataclass
class ModelSettings:
    tasks: dict[str, TaskPicks] = field(default_factory=dict)

    def pick(self, task: str, body: str) -> str:
        """The pick for one task and body: the body's override, else the task's default."""
        if task not in TASKS:
            raise ModelSettingsError(f"unknown task {task!r}; tasks are {', '.join(TASKS)}")
        picks = self.tasks.get(task) or default_picks()
        return picks.bodies.get(" ".join(body.split()), picks.default or DEEPSEEK)

    def configured_pick(self, task: str, body: str) -> str | None:
        """The pick models.json gives this task and body, or None when it leaves them out."""
        if task not in TASKS:
            raise ModelSettingsError(f"unknown task {task!r}; tasks are {', '.join(TASKS)}")
        if task not in self.tasks:
            return None
        picks = self.tasks[task]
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


def normalize_model(model: str) -> str:
    """A retired Claude 5.5 pick is read as its 5.6 replacement."""
    cleaned = str(model).strip()
    return RETIRED_CLAUDE_MODELS.get(cleaned, cleaned)


def split_pick(pick: str) -> tuple[str, str]:
    """``"claude:claude-opus-5-6"`` -> ("claude", "claude-opus-5-6"). Refuses anything else."""
    provider, sep, raw = str(pick).strip().partition(":")
    model = raw.strip()
    if not sep or provider not in PROVIDERS or not model or any(c.isspace() for c in raw):
        raise ModelSettingsError(
            f"{pick!r} is not a model pick; write provider:model, for example {CLAUDE!r} or "
            f"{DEEPSEEK!r} (providers: {', '.join(PROVIDERS)})"
        )
    return provider, normalize_model(model)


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
        default_provider, default_model = split_pick(default)
        default = f"{default_provider}:{default_model}"
        bodies_raw = raw.get("bodies") or {}
        if not isinstance(bodies_raw, dict):
            raise ModelSettingsError(f'"bodies" of task {task!r} must be an object')
        bodies: dict[str, str] = {}
        for body, pick in bodies_raw.items():
            name = " ".join(str(body).split())
            if not name:
                raise ModelSettingsError(f"task {task!r} has a blank body name")
            provider, model = split_pick(str(pick))
            bodies[name] = f"{provider}:{model}"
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


def deepseek_child_env(
    base: Mapping[str, str] | None = None, *, model: str = llm.DEFAULT_MODEL
) -> dict[str, str]:
    """The environment that points the same ``claude`` CLI at local Ollama's DeepSeek.

    TownReporter's ``applyDeepSeekRelayEnv``: every Anthropic-shaped variable the CLI reads is
    set to the DeepSeek model, so the CLI never asks for a Claude model name. No API key is
    kept; the local server ignores the token. The Claude sign-in token is removed too.
    """
    env = child_env(base)
    env.pop(SIGN_IN_TOKEN, None)
    # A DeepSeek model name is not one the CLI recognizes, so it would assume a 200,000-token
    # window; DeepSeek's real window is larger. TownReporter measured this thrash (Oct 20 2026).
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
            "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(DEEPSEEK_MAX_OUTPUT),
        }
    )
    return env


def commandcode_key_file(environ: Mapping[str, str] | None = None) -> Path:
    """The Command Code key file: the env override, else the user's default file."""
    env = os.environ if environ is None else environ
    named = env.get(COMMANDCODE_KEY_FILE_ENV, "").strip()
    if named:
        return Path(named)
    profile = env.get("USERPROFILE")
    home = Path(profile) if profile else Path.home()
    return home / COMMANDCODE_KEY_RELATIVE


def opencode_key_file(environ: Mapping[str, str] | None = None) -> Path:
    """The OpenCode Go key file: the env override, else the user's default file."""
    env = os.environ if environ is None else environ
    named = env.get(OPENCODE_KEY_FILE_ENV, "").strip()
    if named:
        return Path(named)
    profile = env.get("USERPROFILE")
    home = Path(profile) if profile else Path.home()
    return home / OPENCODE_KEY_RELATIVE


def _read_key(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return ""
    lines = text.splitlines()
    return lines[0].strip() if lines else ""


def commandcode_key(environ: Mapping[str, str] | None = None) -> str:
    """The key read from its file at call time; "" when the file is missing or empty."""
    return _read_key(commandcode_key_file(environ))


def opencode_key(environ: Mapping[str, str] | None = None) -> str:
    """The OpenCode Go key read from its file at call time; "" when missing or empty."""
    return _read_key(opencode_key_file(environ))


def commandcode_child_env(
    base: Mapping[str, str] | None = None,
    *,
    model: str = COMMANDCODE_MODEL,
    key: str | None = None,
) -> dict[str, str]:
    """The environment that points the ``claude`` CLI at Command Code's DeepSeek.

    Every Anthropic-shaped model variable is set to the DeepSeek model, as for Ollama. The key
    goes only this child's ``ANTHROPIC_AUTH_TOKEN``; the Claude sign-in token is removed.
    """
    env = child_env(base)
    env.pop(SIGN_IN_TOKEN, None)
    token = commandcode_key() if key is None else key
    env.update(
        {
            "ANTHROPIC_BASE_URL": COMMANDCODE_ANTHROPIC_BASE_URL,
            "ANTHROPIC_AUTH_TOKEN": token,
            "ANTHROPIC_API_KEY": "",
            "ANTHROPIC_MODEL": model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
            "ANTHROPIC_SMALL_FAST_MODEL": model,
            "CLAUDE_CODE_SUBAGENT_MODEL": model,
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(DEEPSEEK_CONTEXT_WINDOW),
            "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(DEEPSEEK_MAX_OUTPUT),
        }
    )
    return env


def opencode_child_env(
    base: Mapping[str, str] | None = None,
    *,
    model: str = OPENCODE_MODEL,
    key: str | None = None,
    session: str | None = None,
) -> dict[str, str]:
    """The environment that points the ``claude`` CLI at OpenCode Go's DeepSeek.

    Every Anthropic-shaped model variable is set to the DeepSeek model, as for Ollama. The key
    goes only this child's ``ANTHROPIC_AUTH_TOKEN``; the Claude sign-in token is removed. The
    OpenCode session id and our User-Agent go in ``ANTHROPIC_CUSTOM_HEADERS``, one steady id for
    this run.
    """
    env = child_env(base)
    env.pop(SIGN_IN_TOKEN, None)
    token = opencode_key() if key is None else key
    session_id = session or str(uuid.uuid4())
    env.update(
        {
            "ANTHROPIC_BASE_URL": OPENCODE_ANTHROPIC_BASE_URL,
            "ANTHROPIC_AUTH_TOKEN": token,
            "ANTHROPIC_API_KEY": "",
            "ANTHROPIC_MODEL": model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
            "ANTHROPIC_SMALL_FAST_MODEL": model,
            "CLAUDE_CODE_SUBAGENT_MODEL": model,
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(DEEPSEEK_CONTEXT_WINDOW),
            "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(DEEPSEEK_MAX_OUTPUT),
            "ANTHROPIC_CUSTOM_HEADERS": (
                f"{OPENCODE_SESSION_HEADER}: {session_id}\nUser-Agent: {OPENCODE_USER_AGENT}"
            ),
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


def out_reason_text(text: str | None) -> str:
    """Why failure text says its rung is out, or "". Never reads a successful answer."""
    if not text:
        return ""
    if is_usage_limit(text):
        return "usage_limit"
    if TIMEOUT_RE.search(str(text)):
        return "timeout"
    if is_signed_out(text):
        return "signed_out"
    if SERVER_ERROR_RE.search(str(text)):
        return "server_error"
    if UNREACHABLE_RE.search(str(text)):
        return "unreachable"
    return "error"


def _is_bad_answer(exc: BaseException) -> bool:
    if isinstance(exc, (BadAnswer, llm.BadAnswer)):
        return True
    text = str(exc).lower()
    return isinstance(exc, (ModelCallError, llm.ModelError)) and (
        "empty answer" in text or "model answer was empty" in text
    )


def out_reason(exc: BaseException) -> str:
    """Why an exception sends the step on, or "" for a cut-off or empty/bad answer."""
    if isinstance(exc, RungOut):
        return exc.reason
    if isinstance(exc, llm.ModelCutOff):
        return ""
    if _is_bad_answer(exc):
        return ""
    if isinstance(exc, (ModelCallTimeout, llm.ModelTimeout, TimeoutError)):
        return "timeout"
    status = getattr(exc, "status", None)
    text = str(exc)
    if status in (429, 402) or is_usage_limit(text):
        return "usage_limit"
    if TIMEOUT_RE.search(text):
        return "timeout"
    if status in (401, 403) or is_signed_out(text):
        return "signed_out"
    if (isinstance(status, int) and 500 <= status <= 599) or SERVER_ERROR_RE.search(text):
        return "server_error"
    if isinstance(exc, (llm.ModelUnreachable, ConnectionError)) or UNREACHABLE_RE.search(text):
        return "unreachable"
    return "error"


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
        return _redact(f"{out}\n{err}")
    if isinstance(data, dict) and data.get("is_error"):
        return _redact(f"{data.get('result') or data.get('subtype') or ''}\n{err}")
    return _redact(err)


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


def note_usage_limit(text: str, provider: str = "claude") -> None:
    """Remember that a provider is out of allowance, so later steps skip it for a while."""
    now = time.time()
    if provider == "claude":
        until = _reset_deadline(text, now=now)
    else:
        until = now + DEEPSEEK_SKIP_S
    _skip_until[provider] = max(_skip_until.get(provider, 0.0), until)


def note_timeout(provider: str) -> None:
    """A provider that timed out is skipped for a while, then tried again."""
    until = time.time() + TIMEOUT_SKIP_S
    _timeout_until[provider] = max(_timeout_until.get(provider, 0.0), until)


def skipped_reason(provider: str) -> str:
    """Why this provider is skipped right now, or "" when it may be tried."""
    now = time.time()
    if now < _timeout_until.get(provider, 0.0):
        return "timeout"
    if now < _skip_until.get(provider, 0.0):
        return "usage_limit"
    return ""


def claude_skipped() -> bool:
    """True while a usage limit or timeout seen earlier in this process skips Claude."""
    return bool(skipped_reason("claude"))


def reset_usage_limit() -> None:
    """Forget every skip window and timeout (tests and a new process)."""
    _skip_until.clear()
    _timeout_until.clear()


def log_fallback(
    reason: str,
    *,
    from_rung: Rung | None = None,
    to_rung: Rung | None = None,
    detail: str = "",
) -> None:
    """The one line every step down prints, the same for a one-shot call and an agent run."""
    if from_rung is None or to_rung is None:
        why = (
            "claude is signed out (run `claude auth login` to fix it)"
            if reason == "signed_out"
            else "claude usage limit"
        )
        print(
            f"model: {why}; this step falls back to DeepSeek ({llm.DEFAULT_MODEL}) reason={reason}",
            file=sys.stderr,
        )
        return
    why_detail = ""
    if reason == "error":
        short = _short_detail(detail)
        if short:
            why_detail = f" detail={short}"
    print(
        f"model: {_out_why(from_rung, reason)}{why_detail}; this step falls back to "
        f"{to_rung.provider} ({to_rung.model}) "
        f"fallback_from={from_rung.provider}:{from_rung.model} reason={reason}",
        file=sys.stderr,
    )


def _short_detail(text: str, limit: int = 240) -> str:
    """A failure detail made one short redacted line for a log."""
    cleaned = " ".join(_redact(str(text or "")).split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3] + "..."


def _out_why(rung: Rung, reason: str) -> str:
    if reason == "signed_out":
        if rung.provider == "claude":
            return "claude is signed out (run `claude auth login` to fix it)"
        return f"{rung.provider} is signed out"
    if reason == "usage_limit":
        return f"{rung.provider} usage limit"
    if reason == "no_key":
        return f"{rung.provider} has no key file"
    if reason == "timeout":
        return f"{rung.provider} timed out"
    if reason == "unreachable":
        return f"{rung.provider} server unreachable"
    if reason == "server_error":
        return f"{rung.provider} server error"
    if reason == "error":
        return f"{rung.provider} call failed"
    return f"{rung.provider} is out ({reason})"


def _redact(text: str, secret: str = "") -> str:
    """Remove secrets from CLI output before it is logged or raised.

    Covers the given secret, the Command Code and OpenCode Go keys, the Claude sign-in token's
    value, and any API-key-shaped ``sk-ant-...`` value a CLI printed.
    """
    if not text:
        return text
    for value in (
        secret,
        commandcode_key(),
        opencode_key(),
        os.environ.get(SIGN_IN_TOKEN, ""),
    ):
        if value:
            text = text.replace(value, "***")
    return _ANTHROPIC_KEY_RE.sub("***", text)


def claude_model(task: str, body: str = "") -> str:
    """The Claude model for one task and body."""
    if task in STORY_TASKS or " ".join(body.split()) == COUNCIL_BODY:
        return "claude-opus-5-6"
    return "claude-sonnet-5-6"


def ladder(task: str, body: str = "", pick: str | None = None) -> tuple[Rung, ...]:
    """The rungs every model step tries in order. A pick from models.json goes first."""
    base = (
        Rung("ollama", llm.DEFAULT_MODEL),
        Rung("commandcode", COMMANDCODE_MODEL),
        Rung("opencode", OPENCODE_MODEL),
        Rung("claude", claude_model(task, body)),
    )
    if not pick:
        return base
    provider, model = split_pick(pick)
    first = Rung(provider, model)
    return (first, *(rung for rung in base if rung.provider != provider))


def _outage_message(failures: list[RungFailure]) -> str:
    parts = []
    for failure in failures:
        text = f"{failure.rung.provider}:{failure.rung.model} reason={failure.reason}"
        detail = _short_detail(failure.detail, limit=300)
        if detail and not detail.startswith("already skipped"):
            parts.append(f"{text}: {detail}")
        else:
            parts.append(text)
    return "no model answered: " + "; ".join(parts)


def _missing_key(rung: Rung) -> str:
    """The no-key detail for a provider with no key file, or "" when it has one."""
    if rung.provider == "commandcode" and not commandcode_key():
        return "no Command Code key file"
    if rung.provider == "opencode" and not opencode_key():
        return "no OpenCode Go key file"
    return ""


def run_rungs(
    rungs: tuple[Rung, ...], call: Callable[[Rung], Any]
) -> tuple[Any, Rung, list[RungFailure]]:
    """Try each rung in order; return the answer, the rung that gave it, and the failures."""
    failures: list[RungFailure] = []
    for index, rung in enumerate(rungs):
        reason = skipped_reason(rung.provider)
        detail = f"already skipped ({reason})" if reason else ""
        if not reason:
            missing = _missing_key(rung)
            if missing:
                reason, detail = "no_key", missing
        if reason:
            failures.append(RungFailure(rung, reason, detail))
        else:
            try:
                value = call(rung)
            except RungOut as exc:
                reason = exc.reason
                detail = exc.detail
                if reason == "usage_limit":
                    note_usage_limit(detail, provider=rung.provider)
                elif reason == "timeout":
                    note_timeout(rung.provider)
                failures.append(RungFailure(rung, reason, detail))
            except Exception as exc:
                reason = out_reason(exc)
                if not reason:
                    if isinstance(exc, llm.ModelCutOff) and not isinstance(exc, ModelCallError):
                        raise BackupCutOff(str(exc)) from exc
                    raise
                detail = _redact(str(exc))
                if reason == "usage_limit":
                    note_usage_limit(detail, provider=rung.provider)
                elif reason == "timeout":
                    note_timeout(rung.provider)
                failures.append(RungFailure(rung, reason, detail))
            else:
                return value, rung, failures
        if index + 1 < len(rungs):
            log_fallback(reason, from_rung=rung, to_rung=rungs[index + 1], detail=detail)
    raise AllModelsOut(_outage_message(failures), tuple(failures))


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


def claude_complete(
    model: str, *, runner: Runner = run_process, task: str = "", body: str = ""
) -> Complete:
    def complete(prompt: str) -> tuple[str, ModelReceipt]:
        started = time.monotonic()
        code, out, err = runner(claude_command(model), prompt, child_env())
        seconds = time.monotonic() - started
        try:
            data = json.loads(out)
        except ValueError as exc:
            failure = error_text(out, err)
            tail = _redact(failure or out or err, commandcode_key()).strip()[-300:]
            message = f"claude -p exited {code} without JSON: {tail}"
            if code == 0 and out_reason_text(failure) == "error":
                raise BadAnswer(message) from exc
            raise ModelCallError(message) from exc
        if not isinstance(data, dict):
            raise ModelCallError(f"claude -p exited {code} without a result envelope")
        if code != 0 or data.get("is_error") or data.get("subtype") not in (None, "success"):
            message = _redact(
                str(data.get("result") or data.get("subtype") or ""), commandcode_key()
            )
            detail = "\n".join(
                _redact(part, commandcode_key()) for part in (message.strip(), err.strip()) if part
            )
            if not detail:
                detail = error_text(out, err).strip()[-300:]
            raise ModelCallError(f"claude -p failed (exit {code}): {detail[-500:]}")
        text = data.get("result")
        if not isinstance(text, str) or not text.strip():
            raise BadAnswer("claude -p returned an empty answer")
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


def _http_error_body(exc: urllib.error.HTTPError) -> str:
    """The HTTP error's response body as text (Ollama's limit message lives here)."""
    try:
        raw = exc.read()
    except Exception:  # noqa: BLE001 - a body that cannot be read must not hide the status
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", "replace").strip()
    return str(raw).strip()


def _openai_chat(
    prompt: str,
    *,
    provider: str,
    target: str,
    token: str,
    headers: dict[str, str],
    model: str,
    timeout_s: float,
) -> tuple[str, llm.Receipt]:
    """One OpenAI-compatible chat call (Command Code or OpenCode Go); returns (answer, receipt)."""
    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": llm.DEFAULT_OUTPUT_CAP,
            "reasoning_effort": llm.DEFAULT_EFFORT,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        target,
        data=body,
        headers={"Content-Type": "application/json", **headers},
    )
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = _redact(_http_error_body(exc), token)
        message = f"{provider} call failed: HTTP {exc.code} {exc.reason}"
        if detail:
            message += f": {detail}"
        raise llm.ModelHttpError(message, exc.code) from exc
    except urllib.error.URLError as exc:
        reason = _redact(str(getattr(exc, "reason", exc)), token)
        if isinstance(getattr(exc, "reason", exc), TimeoutError) or "timed out" in reason.lower():
            raise llm.ModelTimeout(f"{provider} call timed out: {reason}") from exc
        if llm._is_unreachable(exc):
            raise llm.ModelUnreachable(
                f"{provider} server unreachable at {target} (model {model}): {reason}"
            ) from exc
        raise llm.ModelError(f"{provider} call failed: {reason}") from exc
    except TimeoutError as exc:
        raise llm.ModelTimeout(f"{provider} call timed out: {_redact(str(exc), token)}") from exc
    except (OSError, ValueError, http.client.HTTPException) as exc:
        message = _redact(str(exc), token)
        if llm._is_unreachable(exc):
            raise llm.ModelUnreachable(
                f"{provider} server unreachable at {target} (model {model}): {message}"
            ) from exc
        raise llm.ModelError(f"{provider} call failed: {message}") from exc
    seconds = time.monotonic() - started
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise llm.ModelError(f"{provider} returned an unreadable answer: {exc}") from exc
    if not isinstance(data, dict):
        raise llm.ModelError(f"{provider} returned an unreadable answer: not a JSON object")
    if data.get("error"):
        error = data["error"]
        message = _redact(str(error), token)
        status: int | None = None
        if isinstance(error, dict):
            for name in ("code", "status"):
                value = error.get(name)
                if isinstance(value, int):
                    status = value
                    break
                if isinstance(value, str) and value.strip().isdigit():
                    status = int(value.strip())
                    break
        if status is not None:
            raise llm.ModelHttpError(f"{provider} call failed: {message}", status)
        raise llm.ModelError(f"{provider} call failed: {message}")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise llm.ModelError(f"{provider} call failed: the answer had no choices")
    choice = choices[0]
    finish = str(choice.get("finish_reason") or "none")
    message = choice.get("message")
    if not isinstance(message, dict):
        raise llm.ModelError(f"{provider} call failed: the choice had no message")
    content = message.get("content")
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    receipt = llm.Receipt(
        prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
        output_tokens=int(usage.get("completion_tokens", 0) or 0),
        seconds=seconds,
        done_reason=finish,
    )
    if finish == "length":
        raise llm.ModelCutOff("model answer hit the output cap")
    if not isinstance(content, str):
        raise llm.ModelError(f"{provider} call failed: the message had no content")
    if not content.strip():
        raise BadAnswer("model answer was empty")
    return content, receipt


def commandcode_chat(
    prompt: str,
    *,
    model: str = COMMANDCODE_MODEL,
    key: str | None = None,
    url: str | None = None,
) -> tuple[str, llm.Receipt]:
    """One Command Code chat call, OpenAI-compatible; returns (answer, receipt)."""
    token = commandcode_key() if key is None else key
    if not token:
        raise RungOut("no_key", "no Command Code key file")
    return _openai_chat(
        prompt,
        provider="commandcode",
        target=url or COMMANDCODE_URL,
        token=token,
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": COMMANDCODE_USER_AGENT,
        },
        model=model,
        timeout_s=COMMANDCODE_TIMEOUT_S,
    )


def opencode_chat(
    prompt: str,
    *,
    model: str = OPENCODE_MODEL,
    key: str | None = None,
    url: str | None = None,
    session: str | None = None,
) -> tuple[str, llm.Receipt]:
    """One OpenCode Go chat call, OpenAI-compatible; returns (answer, receipt)."""
    token = opencode_key() if key is None else key
    if not token:
        raise RungOut("no_key", "no OpenCode Go key file")
    return _openai_chat(
        prompt,
        provider="opencode",
        target=url or OPENCODE_URL,
        token=token,
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": OPENCODE_USER_AGENT,
            OPENCODE_SESSION_HEADER: session or str(uuid.uuid4()),
        },
        model=model,
        timeout_s=OPENCODE_TIMEOUT_S,
    )


def _redact_call_error(exc: Exception, token: str) -> Exception | None:
    """The same exception with the key redacted, or None when its message did not change."""
    message = _redact(str(exc), token)
    if message == str(exc):
        return None
    if isinstance(exc, RungOut):
        return RungOut(exc.reason, message)
    if isinstance(exc, llm.BadAnswer):
        return BadAnswer(message)
    if isinstance(exc, llm.ModelHttpError):
        return llm.ModelHttpError(message, exc.status)
    if isinstance(exc, llm.ModelCutOff):
        return llm.ModelCutOff(message)
    if isinstance(exc, llm.ModelUnreachable):
        return llm.ModelUnreachable(message)
    if isinstance(exc, llm.ModelTimeout):
        return llm.ModelTimeout(message)
    if isinstance(exc, llm.ModelError):
        return llm.ModelError(message)
    return ModelCallError(message)


def commandcode_complete(
    model: str,
    *,
    chat: CommandCodeChat | None = None,
    key: str | None = None,
    task: str = "",
    body: str = "",
) -> Complete:
    def complete(prompt: str) -> tuple[str, ModelReceipt]:
        started = time.monotonic()
        token = commandcode_key() if key is None else key
        if not token:
            raise RungOut("no_key", "no Command Code key file")
        try:
            text, inner = (chat or commandcode_chat)(prompt, model=model, key=token)
        except Exception as exc:
            redacted = _redact_call_error(exc, token)
            if redacted is None:
                raise
            raise redacted from exc
        detail = inner.line().removeprefix("[receipt] ") if hasattr(inner, "line") else ""
        detail = _redact(detail, token)
        return text, ModelReceipt(
            "commandcode", model, time.monotonic() - started, task, body, detail
        )

    return complete


def _accepts_session(chat: Callable[..., Any]) -> bool:
    try:
        params = inspect.signature(chat).parameters
    except (TypeError, ValueError):
        return False
    return "session" in params or any(
        param.kind is inspect.Parameter.VAR_KEYWORD for param in params.values()
    )


def opencode_complete(
    model: str,
    *,
    chat: OpenCodeChat | None = None,
    key: str | None = None,
    task: str = "",
    body: str = "",
    session: str | None = None,
) -> Complete:
    session_id = session or str(uuid.uuid4())

    def complete(prompt: str) -> tuple[str, ModelReceipt]:
        started = time.monotonic()
        token = opencode_key() if key is None else key
        if not token:
            raise RungOut("no_key", "no OpenCode Go key file")
        try:
            if chat is None:
                text, inner = opencode_chat(prompt, model=model, key=token, session=session_id)
            elif _accepts_session(chat):
                text, inner = chat(prompt, model=model, key=token, session=session_id)
            else:
                text, inner = chat(prompt, model=model, key=token)
        except Exception as exc:
            redacted = _redact_call_error(exc, token)
            if redacted is None:
                raise
            raise redacted from exc
        detail = inner.line().removeprefix("[receipt] ") if hasattr(inner, "line") else ""
        detail = _redact(detail, token)
        return text, ModelReceipt("opencode", model, time.monotonic() - started, task, body, detail)

    return complete


def _call_rung(
    rung: Rung,
    prompt: str,
    *,
    runner: Runner,
    chat: Chat | None,
    commandcode: CommandCodeChat | None,
    opencode: OpenCodeChat | None,
    opencode_session: str,
    task: str,
    body: str,
) -> tuple[str, ModelReceipt]:
    if rung.provider == "ollama":
        if chat is None:
            return ollama_complete(rung.model, task=task, body=body)(prompt)
        return ollama_complete(rung.model, chat=chat, task=task, body=body)(prompt)
    if rung.provider == "commandcode":
        if commandcode is None:
            return commandcode_complete(rung.model, task=task, body=body)(prompt)
        return commandcode_complete(rung.model, chat=commandcode, task=task, body=body)(prompt)
    if rung.provider == "opencode":
        if opencode is None:
            return opencode_complete(rung.model, task=task, body=body, session=opencode_session)(
                prompt
            )
        return opencode_complete(
            rung.model, chat=opencode, task=task, body=body, session=opencode_session
        )(prompt)
    if runner is run_process:
        return claude_complete(rung.model, task=task, body=body)(prompt)
    return claude_complete(rung.model, runner=runner, task=task, body=body)(prompt)


def ladder_complete(
    task: str,
    body: str = "",
    *,
    pick: str | None = None,
    runner: Runner = run_process,
    chat: Chat | None = None,
    commandcode: CommandCodeChat | None = None,
    opencode: OpenCodeChat | None = None,
) -> Complete:
    """The writer for one task and body through the ladder (a given pick goes first)."""
    rungs = ladder(task, body, pick)
    opencode_session = str(uuid.uuid4())

    def complete(prompt: str) -> tuple[str, ModelReceipt]:
        def call_rung(rung: Rung) -> tuple[str, ModelReceipt]:
            try:
                return _call_rung(
                    rung,
                    prompt,
                    runner=runner,
                    chat=chat,
                    commandcode=commandcode,
                    opencode=opencode,
                    opencode_session=opencode_session,
                    task=task,
                    body=body,
                )
            except Exception as exc:
                # An empty answer is still a failed call for the judge: a batch of them must not
                # end as "0 claims kept" and a finished meeting. Other tasks keep their retry.
                if task == "judge" and _is_bad_answer(exc):
                    detail = _redact(str(exc))
                    raise RungOut("error", detail) from exc
                raise

        (text, receipt), _answered, failures = run_rungs(rungs, call_rung)
        if failures and hasattr(receipt, "detail"):
            last = failures[-1]
            detail = f"fallback_from={last.rung.provider}:{last.rung.model} reason={last.reason}"
            if receipt.detail:
                detail = f"{detail} {receipt.detail}"
            receipt = replace(receipt, detail=detail)
        return text, receipt

    return complete


def complete_for(
    city_dir: str | Path,
    task: str,
    body: str,
    *,
    runner: Runner = run_process,
    chat: Chat | None = None,
    commandcode: CommandCodeChat | None = None,
    opencode: OpenCodeChat | None = None,
) -> Complete:
    """The writer for one task and body, as models.json picks it then the rest of the ladder."""
    pick = load_settings(city_dir).configured_pick(task, body)
    return ladder_complete(
        task,
        body,
        pick=pick,
        runner=runner,
        chat=chat,
        commandcode=commandcode,
        opencode=opencode,
    )
