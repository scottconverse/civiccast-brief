from __future__ import annotations

import plistlib

import pytest

from civiccast_brief.review import weekly_task_macos as mac
from civiccast_brief.review.weekly_task import WeeklyTaskError


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(mac.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(mac.os, "getuid", lambda: 501, raising=False)
    return tmp_path


def test_install_uses_absolute_arguments_and_user_launch_agent(home):
    cities = home / "City's data" / "cities"
    cities.mkdir(parents=True)
    calls = []
    mac.install(
        "/Applications/CivicCast Brief.app/python",
        cities,
        lambda argv: calls.append(list(argv)) or (0, "", ""),
    )
    data = plistlib.loads(mac.agent_path().read_bytes())
    assert data["ProgramArguments"] == [
        "/Applications/CivicCast Brief.app/python",
        "-m",
        "civiccast_brief.review",
        "run-due",
        "--cities",
        str(cities.resolve()),
    ]
    assert data["StartInterval"] == 3600
    assert data["RunAtLoad"] is True
    assert data["WorkingDirectory"] == str(cities.parent.resolve())
    assert "PATH" in data["EnvironmentVariables"]
    assert calls == [
        ["/bin/launchctl", "bootout", "gui/501/org.civiccastbrief.weekly"],
        ["/bin/launchctl", "bootstrap", "gui/501", str(mac.agent_path())],
    ]


def test_install_reports_bootstrap_error(home):
    with pytest.raises(WeeklyTaskError, match="not permitted"):
        mac.install("python", home, lambda _: (1, "", "not permitted"))


def test_status_never_confuses_file_with_loaded_agent(home):
    assert not mac.status(lambda _: (0, "", "")).installed
    mac.install("python", home, lambda _: (0, "", ""))
    unloaded = mac.status(lambda _: (113, "", "not found"))
    assert unloaded.installed and unloaded.state == "not loaded"
    loaded = mac.status(lambda _: (0, "state = waiting\nlast exit code = 0\n", ""))
    assert loaded.state == "waiting"
    assert loaded.last_result == 0
    assert loaded.cities == str(home.resolve())


def test_remove_stops_only_owned_label_and_preserves_file_if_stop_fails(home):
    mac.install("python", home, lambda _: (0, "", ""))
    calls = []

    def fail(argv):
        calls.append(list(argv))
        return (1, "", "denied") if "bootout" in argv else (0, "state = running", "")

    with pytest.raises(WeeklyTaskError, match="denied"):
        mac.remove(fail)
    assert mac.agent_path().exists()
    assert mac.remove(lambda _: (0, "", ""))
    assert not mac.agent_path().exists()
    assert not mac.remove(lambda _: (0, "", ""))


def test_install_refuses_missing_city_folder(home):
    with pytest.raises(WeeklyTaskError, match="does not exist"):
        mac.install("python", home / "absent", lambda _: (0, "", ""))
