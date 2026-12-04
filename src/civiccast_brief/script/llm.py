"""Streamed chat with the writer model through local Ollama (standard library only).

Streaming keeps bytes moving so long answers do not hit the proxy timeout that a single
non-streamed request hits. The same settings as the bake-off helper ``ds_stream32.py``:
DeepSeek v4.1 flash, thinking at low effort, a 32000-token output cap.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass, replace

DEFAULT_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_MODEL = "deepseek-v4.1-flash:1017-cloud"
DEFAULT_EFFORT = "low"
DEFAULT_OUTPUT_CAP = 32_000
DEFAULT_CONTEXT = 131_072
READ_TIMEOUT_S = 300
TOTAL_TIMEOUT_S = 1800


class ModelError(RuntimeError):
    """The model call failed or returned nothing usable."""


class ModelCutOff(ModelError):
    """The answer hit the output cap and is incomplete."""


@dataclass(frozen=True)
class Receipt:
    prompt_tokens: int
    output_tokens: int
    seconds: float
    done_reason: str
    effort: str | bool = DEFAULT_EFFORT

    def line(self) -> str:
        return (
            f"[receipt] in={self.prompt_tokens} out={self.output_tokens} "
            f"effort={str(self.effort).lower()} secs={self.seconds:.1f} done_reason={self.done_reason}"
        )


def read_stream(
    lines: Iterable[bytes], *, started: float, total_timeout: float = TOTAL_TIMEOUT_S
) -> tuple[str, Receipt]:
    """Join the streamed NDJSON chunks of one chat call into the answer text."""
    parts: list[str] = []
    final: dict = {}
    for raw in lines:
        if time.monotonic() - started > total_timeout:
            raise ModelError(f"model call ran over {total_timeout:.0f}s")
        line = raw.strip()
        if not line:
            continue
        message = json.loads(line)
        if "error" in message:
            raise ModelError(str(message["error"]))
        parts.append(message.get("message", {}).get("content", ""))
        if message.get("done"):
            final = message
    text = "".join(parts)
    receipt = Receipt(
        prompt_tokens=int(final.get("prompt_eval_count", 0)),
        output_tokens=int(final.get("eval_count", 0)),
        seconds=time.monotonic() - started,
        done_reason=str(final.get("done_reason", "none")),
    )
    if receipt.done_reason == "length":
        raise ModelCutOff("model answer hit the output cap")
    if not text.strip():
        raise ModelError("model answer was empty")
    return text, receipt


def _resource_limit(
    explicit: int | None, name: str, default: int, minimum: int, maximum: int
) -> int:
    """Explicit per-call settings take precedence over optional process-scoped limits."""
    if explicit is not None:
        return explicit
    raw = os.environ.get(name)
    if raw is None:
        return default
    # Validate without echoing a potentially mistaken secret supplied as an env value.
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 6:
        raise ModelError(f"{name} must be an integer from {minimum} to {maximum}.")
    value = int(raw)
    if not minimum <= value <= maximum:
        raise ModelError(f"{name} must be an integer from {minimum} to {maximum}.")
    return value


def _thinking(model: str) -> str | bool:
    """Opt in only for an explicitly selected local model; protect DeepSeek 1017 LOW."""
    raw = os.environ.get("CIVICCAST_LLM_THINKING")
    if raw is None:
        return DEFAULT_EFFORT
    if raw not in ("true", "false"):
        raise ModelError("CIVICCAST_LLM_THINKING must be true or false.")
    normalized = model.lower()
    if model == DEFAULT_MODEL or ("deepseek" in normalized and "1017" in normalized):
        raise ModelError(
            "CIVICCAST_LLM_THINKING cannot override DeepSeek 1017; LOW effort is protected."
        )
    if normalized.endswith("-cloud") or "/cloud" in normalized:
        raise ModelError("CIVICCAST_LLM_THINKING is limited to an explicitly selected local model.")
    return raw == "true"


def chat(
    prompt: str,
    *,
    url: str = DEFAULT_URL,
    model: str = DEFAULT_MODEL,
    output_cap: int | None = None,
    context: int | None = None,
) -> tuple[str, Receipt]:
    """Send one user message; optional env limits apply only to omitted resource arguments.

    CIVICCAST_LLM_CONTEXT_TOKENS (1024..131072) and CIVICCAST_LLM_OUTPUT_CAP
    (128..32000) scope small local-model runs without changing the normal defaults,
    selected model or provider. Explicit resource arguments win. Optional
    CIVICCAST_LLM_THINKING=true|false is restricted to a non-default local model;
    DeepSeek 1017 keeps its protected LOW effort.
    """
    context = _resource_limit(
        context, "CIVICCAST_LLM_CONTEXT_TOKENS", DEFAULT_CONTEXT, 1024, 131072
    )
    output_cap = _resource_limit(
        output_cap, "CIVICCAST_LLM_OUTPUT_CAP", DEFAULT_OUTPUT_CAP, 128, 32000
    )
    thinking = _thinking(model)
    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
            "think": thinking,
            "options": {"num_predict": output_cap, "num_ctx": context},
        }
    ).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=READ_TIMEOUT_S) as response:
            answer, receipt = read_stream(response, started=started)
            return answer, replace(receipt, effort=thinking)
    except (OSError, ValueError) as exc:
        raise ModelError(f"model call failed: {exc}") from exc
