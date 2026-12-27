"""Streamed chat with the writer model through local Ollama (standard library only).

Streaming keeps bytes moving so long answers do not hit the proxy timeout that a single
non-streamed request hits. The same settings as the bake-off helper ``ds_stream32.py``:
DeepSeek v4.1 flash, thinking at low effort, a 32000-token output cap.
"""

from __future__ import annotations

import http.client
import json
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass

DEFAULT_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_URL = DEFAULT_BASE_URL + "/api/chat"
DEFAULT_MODEL = "deepseek-v4.1-flash:1214-cloud"
DEFAULT_EFFORT = "low"
DEFAULT_OUTPUT_CAP = 32_000
DEFAULT_CONTEXT = 131_072
READ_TIMEOUT_S = 300
TOTAL_TIMEOUT_S = 1800


class ModelError(RuntimeError):
    """The model call failed or returned nothing usable."""


class BadAnswer(ModelError):
    """The call succeeded but its content was empty or unusable; not a missing rung."""


class ModelCutOff(ModelError):
    """The answer hit the output cap and is incomplete."""


class ModelTimeout(ModelError):
    """The server took the call and did not answer in time."""


class ModelHttpError(ModelError):
    """The server answered with an HTTP error status (its body, when there is one, is kept)."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class ModelUnreachable(ModelError):
    """No model server answered: Ollama is not running or the address is wrong.

    Kept apart from the other model errors so a meeting run can name the real cause instead of
    reporting the empty draft as "recap coverage incomplete" (Nederland, Dec 6 2026)."""


def _is_unreachable(exc: BaseException) -> bool:
    """Whether a urllib error means the server cannot be reached (not a slow or bad answer)."""
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, (ConnectionRefusedError, ConnectionResetError, socket.gaierror)):
        return True
    text = str(reason).lower()
    return "refused" in text or "unreachable" in text or "no connection could be made" in text


def _failed(exc: BaseException) -> ModelError:
    slow = isinstance(getattr(exc, "reason", exc), TimeoutError)
    return (ModelTimeout if slow else ModelError)(f"model call failed: {exc}")


@dataclass(frozen=True)
class Receipt:
    prompt_tokens: int
    output_tokens: int
    seconds: float
    done_reason: str

    def line(self) -> str:
        return (
            f"[receipt] in={self.prompt_tokens} out={self.output_tokens} "
            f"effort={DEFAULT_EFFORT} secs={self.seconds:.1f} done_reason={self.done_reason}"
        )


def read_stream(
    lines: Iterable[bytes], *, started: float, total_timeout: float = TOTAL_TIMEOUT_S
) -> tuple[str, Receipt]:
    """Join the streamed NDJSON chunks of one chat call into the answer text."""
    parts: list[str] = []
    final: dict = {}
    for raw in lines:
        if time.monotonic() - started > total_timeout:
            raise ModelTimeout(f"model call ran over {total_timeout:.0f}s")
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
        raise BadAnswer("model answer was empty")
    return text, receipt


def _http_error_body(exc: urllib.error.HTTPError) -> str:
    """The HTTP error's response body as text (Ollama's limit message lives here)."""
    try:
        raw = exc.read()
    except Exception:  # noqa: BLE001 - a body that cannot be read must not hide the status
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", "replace").strip()
    return str(raw).strip()


def chat(
    prompt: str,
    *,
    url: str = DEFAULT_URL,
    model: str = DEFAULT_MODEL,
    output_cap: int = DEFAULT_OUTPUT_CAP,
    context: int = DEFAULT_CONTEXT,
) -> tuple[str, Receipt]:
    """Send one user message to the model and return (answer text, receipt)."""
    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
            "think": DEFAULT_EFFORT,
            "options": {"num_predict": output_cap, "num_ctx": context},
        }
    ).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=READ_TIMEOUT_S) as response:
            return read_stream(response, started=started)
    except urllib.error.HTTPError as exc:
        body = _http_error_body(exc)
        message = f"model call failed: HTTP {exc.code} {exc.reason}"
        if body:
            message += f": {body}"
        raise ModelHttpError(message, exc.code) from exc
    except urllib.error.URLError as exc:
        if _is_unreachable(exc):
            raise ModelUnreachable(
                f"model server unreachable at {url} (ollama, model {model}): {exc.reason}"
            ) from exc
        raise _failed(exc) from exc
    except (OSError, ValueError, http.client.HTTPException) as exc:
        if _is_unreachable(exc):
            raise ModelUnreachable(
                f"model server unreachable at {url} (ollama, model {model}): {exc}"
            ) from exc
        raise _failed(exc) from exc
