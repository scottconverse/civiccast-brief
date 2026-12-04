"""Per-user launchd agent: run due cities hourly and at user login.

No root privileges, passwords, or system daemon are involved. launchd never
starts a second instance of the same agent while its previous run is active.
"""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

LABEL = "org.civiccastbrief.weekly"
TaskRunner = Callable[[Sequence[str]], tuple[int, str, str]]


def run_launchctl(argv: Sequence[str]) -> tuple[int, str, str]:
    result = subprocess.run(list(argv), capture_output=True, text=True, check=False)
    return result.returncode, result.stdout, result.stderr


def agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _error(message: str) -> Exception:
    from civiccast_brief.review.weekly_task import WeeklyTaskError

    return WeeklyTaskError(message)


def install(python: str | Path, cities_dir: str | Path, runner: TaskRunner = run_launchctl) -> None:
    cities = Path(cities_dir).expanduser().resolve()
    if not cities.is_dir():
        raise _error(f"The cities folder does not exist: {cities}")
    path = agent_path()
    logs = Path.home() / "Library" / "Logs" / "CivicCast Brief"
    logs.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Preserve the package's tool PATH; Finder/launchd normally have a minimal PATH.
    data = {
        "Label": LABEL,
        "ProgramArguments": [
            str(python),
            "-m",
            "civiccast_brief.review",
            "run-due",
            "--cities",
            str(cities),
        ],
        "WorkingDirectory": str(cities.parent),
        "EnvironmentVariables": {"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        "RunAtLoad": True,
        "StartInterval": 3600,
        "StandardOutPath": str(logs / "weekly.log"),
        "StandardErrorPath": str(logs / "weekly-error.log"),
        "ProcessType": "Background",
    }
    # Unload only our exact label; a missing job is an ordinary first install.
    runner(["/bin/launchctl", "bootout", f"{_domain()}/{LABEL}"])
    temporary = path.with_suffix(".plist.tmp")
    temporary.write_bytes(plistlib.dumps(data))
    temporary.chmod(0o600)
    temporary.replace(path)
    code, out, err = runner(["/bin/launchctl", "bootstrap", _domain(), str(path)])
    if code:
        raise _error(
            f"launchd could not register weekly work (code {code}): "
            f"{' '.join((err or out).split())[:300]}"
        )


def status(runner: TaskRunner = run_launchctl):
    from civiccast_brief.review.weekly_task import TaskStatus

    path = agent_path()
    if not path.is_file():
        return TaskStatus(installed=False)
    try:
        data = plistlib.loads(path.read_bytes())
        arguments = data["ProgramArguments"]
        cities = arguments[arguments.index("--cities") + 1]
    except (OSError, ValueError, KeyError, IndexError, plistlib.InvalidFileException) as exc:
        raise _error(f"The weekly launch agent is not readable: {exc}") from exc
    code, out, _err = runner(["/bin/launchctl", "print", f"{_domain()}/{LABEL}"])
    if code:
        return TaskStatus(installed=True, state="not loaded", cities=cities)
    state = re.search(r"^\s*state = (.+)$", out, re.MULTILINE)
    result = re.search(r"^\s*last exit code = (\d+)$", out, re.MULTILINE)
    return TaskStatus(
        installed=True,
        state=state.group(1) if state else "loaded",
        last_result=int(result.group(1)) if result else None,
        cities=cities,
    )


def remove(runner: TaskRunner = run_launchctl) -> bool:
    path = agent_path()
    if not path.is_file():
        return False
    code, out, err = runner(["/bin/launchctl", "bootout", f"{_domain()}/{LABEL}"])
    if code:
        # Refuse to hide an unload error unless launchd confirms the job is absent.
        check, _, _ = runner(["/bin/launchctl", "print", f"{_domain()}/{LABEL}"])
        if check == 0:
            raise _error(f"launchd could not stop weekly work: {(err or out)[:300]}")
    path.unlink()
    return True
