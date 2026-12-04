"""Linux timer quoting, user-session safety and status without touching systemd."""

import json

import pytest

from civiccast_brief.review import weekly_task_linux as task
from civiccast_brief.review.weekly_task import WeeklyTaskError


def test_user_timer_preserves_paths_and_catches_up(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    calls = []

    def runner(argv):
        calls.append(argv)
        return 0, "", ""

    task.install(tmp_path / 'app $x%"/python', tmp_path / "city data", runner)
    service = (tmp_path / f"systemd/user/{task.UNIT}.service").read_text()
    timer = (tmp_path / f"systemd/user/{task.UNIT}.timer").read_text()
    assert '$$x%%\\"' in service
    assert '"--cities" ' + task._quoted(tmp_path / "city data") in service
    assert "UMask=0077" in service
    assert "Persistent=true" in timer
    assert "OnCalendar=hourly" in timer
    assert calls == [
        ["systemctl", "--user", "show-environment"],
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", f"{task.UNIT}.timer"],
    ]
    assert task.remove(runner)
    assert not task.remove(runner)
    assert not any("--system" in call for call in calls)
    assert not any("stop" in call for call in calls)


def test_no_user_bus_does_not_create_units(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    with pytest.raises(WeeklyTaskError, match="Failed to connect"):
        task.install("/opt/python", "/data", lambda argv: (1, "", "Failed to connect to bus"))
    assert not (tmp_path / "systemd").exists()


def test_status_reports_installed_and_last_result(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    folder = tmp_path / "systemd/user"
    folder.mkdir(parents=True)
    (folder / f"{task.UNIT}.json").write_text(json.dumps({"cities": "/home/publisher/cities"}))
    text = (
        "LoadState=loaded\nActiveState=active\n"
        "NextElapseUSecRealtime=Thu 2026-12-03 20:00:00 UTC\n\n"
        "ExecMainStatus=7\nExecMainStartTimestamp=Thu 2026-12-03 19:00:00 UTC\n"
    )
    result = task.status(lambda argv: (0, text, ""))
    assert result.installed
    assert result.state == "active"
    assert result.cities == "/home/publisher/cities"
    assert result.last_result == 7
    assert result.next_run is not None


def test_status_missing_timer():
    assert not task.status(lambda argv: (0, "LoadState=not-found\n", "")).installed


def test_rejects_path_with_newline():
    with pytest.raises(ValueError):
        task._quoted("/tmp/bad\nExecStart=another")
