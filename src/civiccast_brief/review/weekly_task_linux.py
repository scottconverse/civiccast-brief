"""Current-user systemd timer; no root, password, linger or system units."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

UNIT = "civiccast-brief-weekly"


def _run(argv):
    result = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=30)
    return result.returncode, result.stdout, result.stderr


def _call(runner, *args):
    from .weekly_task import WeeklyTaskError

    try:
        code, out, err = runner(["systemctl", "--user", *args])
    except (OSError, subprocess.SubprocessError) as exc:
        raise WeeklyTaskError(f"Could not contact your systemd user session: {exc}") from exc
    if code:
        raise WeeklyTaskError(
            "Could not configure your systemd user timer: " + (err or out).strip()[:300]
        )
    return out


def _folder():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd/user"


def _quoted(value):
    # systemd expands percent specifiers and dollars even inside quoted arguments.
    value = str(value)
    if any(c in value for c in "\n\r\0"):
        raise ValueError("A scheduled path cannot contain line breaks or NUL")
    return (
        '"'
        + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
        + '"'
    )


def _tool_path_environment():
    """Capture this operator's tools without depending on a login shell in systemd."""
    current = os.environ.get("PATH", "")
    entries = ["/opt/civiccast-brief/bin", str(Path.home() / ".local/bin")]
    entries.extend(current.split(":"))
    entries.extend(("/usr/local/bin", "/usr/bin", "/bin"))
    value = "PATH=" + ":".join(dict.fromkeys(entry for entry in entries if entry))
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("The scheduled tool PATH cannot contain control characters")
    # Environment= performs specifier expansion, but no dollar expansion. It uses
    # systemd string quoting, not shell quoting; retain a literal $ once.
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def install(python, cities_dir, runner=_run):
    """Catch up hourly and after login; the desk retains each city's weekly due time."""
    # Probe before creating configuration: a headless account may have no user bus.
    _call(runner, "show-environment")
    command = " ".join(
        _quoted(part)
        for part in (
            Path(python).absolute(),
            "-m",
            "civiccast_brief.review",
            "run-due",
            "--cities",
            Path(cities_dir).absolute(),
        )
    )
    service = (
        "[Unit]\nDescription=CivicCast Brief weekly city runs\n"
        "[Service]\nType=oneshot\nUMask=0077\n"
        f"Environment={_tool_path_environment()}\n"
        f"ExecStart={command}\nTimeoutStartSec=infinity\n"
    )
    timer = (
        "[Unit]\nDescription=Check CivicCast Brief weekly city schedules\n"
        "[Timer]\nOnCalendar=hourly\nOnStartupSec=2min\nPersistent=true\n"
        f"Unit={UNIT}.service\n[Install]\nWantedBy=timers.target\n"
    )
    folder = _folder()
    folder.mkdir(parents=True, exist_ok=True)
    for suffix, text in (("service", service), ("timer", timer)):
        path = folder / f"{UNIT}.{suffix}"
        path.write_text(text, encoding="utf-8")
        path.chmod(0o600)
    settings = folder / f"{UNIT}.json"
    settings.write_text(json.dumps({"cities": str(Path(cities_dir).absolute())}), encoding="utf-8")
    settings.chmod(0o600)
    _call(runner, "daemon-reload")
    _call(runner, "enable", "--now", f"{UNIT}.timer")


def _moment(value):
    if not value or value == "n/a":
        return None
    try:
        # systemd emits e.g. Thu 2026-12-03 20:00:00 UTC.
        return datetime.strptime(value, "%a %Y-%m-%d %H:%M:%S %Z").astimezone()
    except ValueError:
        return None


def status(runner=_run):
    from .weekly_task import TaskStatus

    text = _call(
        runner,
        "show",
        f"{UNIT}.timer",
        f"{UNIT}.service",
        "--property=LoadState,ActiveState,NextElapseUSecRealtime,"
        "LastTriggerUSec,ExecMainStatus,ExecMainStartTimestamp",
    )
    records = [
        dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        for block in text.strip().split("\n\n")
    ]
    timer = records[0] if records else {}
    service = records[1] if len(records) > 1 else {}
    installed = timer.get("LoadState") == "loaded"
    cities = ""
    try:
        cities = json.loads((_folder() / f"{UNIT}.json").read_text(encoding="utf-8"))["cities"]
    except (OSError, ValueError, KeyError):
        pass
    last = _moment(service.get("ExecMainStartTimestamp"))
    return TaskStatus(
        installed=installed,
        state=timer.get("ActiveState", ""),
        cities=cities,
        next_run=_moment(timer.get("NextElapseUSecRealtime")),
        last_run=last,
        last_result=int(service.get("ExecMainStatus", "0")) if last else None,
    )


def remove(runner=_run):
    installed = (_folder() / f"{UNIT}.timer").is_file()
    if not installed:
        return False
    _call(runner, "disable", "--now", f"{UNIT}.timer")
    # Do not kill a meeting in progress; removal prevents future invocations.
    for suffix in ("timer", "service", "json"):
        (_folder() / f"{UNIT}.{suffix}").unlink(missing_ok=True)
    _call(runner, "daemon-reload")
    return True
