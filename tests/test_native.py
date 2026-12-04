"""Native entrypoint behavior without launching browsers or OS schedulers."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from civiccast_brief import native
from civiccast_brief.review import weekly_task


@pytest.mark.parametrize(
    "platform,variable,value,suffix",
    [
        ("darwin", "XDG_DATA_HOME", "ignored", "Library/Application Support/CivicCast Brief"),
        ("linux", "XDG_DATA_HOME", "custom-data", "civiccast-brief"),
        ("win32", "LOCALAPPDATA", "local-data", "CivicCastBrief"),
    ],
)
def test_data_directory_obeys_platform_conventions(
    tmp_path, monkeypatch, platform, variable, value, suffix
):
    monkeypatch.setattr(native.sys, "platform", platform)
    monkeypatch.setattr(native.Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv(variable, str(tmp_path / value))
    base = tmp_path / "home" if platform == "darwin" else tmp_path / value
    assert native.data_dir() == base / suffix


def test_linux_data_directory_has_a_home_default(tmp_path, monkeypatch):
    monkeypatch.setattr(native.sys, "platform", "linux")
    monkeypatch.setattr(native.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    assert native.data_dir() == tmp_path / ".local/share/civiccast-brief"


@pytest.mark.parametrize("browser", [False, True])
def test_desk_uses_private_data_and_nonblocking_browser(tmp_path, monkeypatch, browser):
    from civiccast_brief.review import cli

    served, threads = [], []
    monkeypatch.setattr(cli, "main", lambda argv: served.append(argv) or 17)

    class Thread:
        def __init__(self, **kwargs):
            threads.append(kwargs)

        def start(self):
            threads[-1]["started"] = True

    monkeypatch.setattr(native.threading, "Thread", Thread)
    data = tmp_path / "Publisher's work"
    argv = ["--data", str(data), "desk", "--port", "8769"]
    if not browser:
        argv.append("--no-browser")
    assert native.main(argv) == 17
    assert served == [
        ["serve", "--db", str(data / "desk.db"), "--cities", str(data / "cities"), "--port", "8769"]
    ]
    assert (data / "cities").is_dir()
    assert len(threads) == int(browser)
    if browser:
        assert threads[0] == {
            "target": native.open_when_ready,
            "args": ("http://127.0.0.1:8769/",),
            "daemon": True,
            "started": True,
        }


def test_browser_opens_only_after_desk_is_ready(monkeypatch):
    calls, opened = [], []

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fetch(url, timeout):
        calls.append((url, timeout))
        if len(calls) == 1:
            raise OSError("not listening yet")
        return Response()

    monkeypatch.setattr(native.urllib.request, "urlopen", fetch)
    monkeypatch.setattr(native.time, "sleep", lambda _: None)
    monkeypatch.setattr(native.webbrowser, "open", opened.append)
    native.open_when_ready("http://127.0.0.1:8765/")
    assert len(calls) == 2
    assert opened == ["http://127.0.0.1:8765/"]


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_default_scheduler_uses_native_backend_while_injected_windows_runner_stays_fake(
    monkeypatch, platform
):
    monkeypatch.setattr(weekly_task.sys, "platform", platform)
    calls = []
    backend = SimpleNamespace(
        install=lambda *args: calls.append(("install", args)),
        status=lambda: weekly_task.TaskStatus(True, state="native"),
        remove=lambda: True,
    )
    monkeypatch.setattr(weekly_task, "_native", lambda: backend)
    weekly_task.install("package/python", "publisher/cities")
    assert calls == [("install", ("package/python", "publisher/cities"))]
    assert weekly_task.status().state == "native"
    assert weekly_task.remove() is True
    # Existing Windows tests inject a runner on Linux CI: never call a real OS scheduler.
    assert not weekly_task.status(lambda _: (0, '{"installed": false}', "")).installed


@pytest.mark.parametrize("action", ["install", "status", "remove"])
def test_schedule_cli_uses_operator_cities(tmp_path, monkeypatch, action):
    calls = []
    monkeypatch.setattr(weekly_task, "install", lambda *a: calls.append(("install", a)))
    monkeypatch.setattr(weekly_task, "status", lambda: calls.append(("status", ())))
    monkeypatch.setattr(weekly_task, "remove", lambda: calls.append(("remove", ())))
    assert native.main(["--data", str(tmp_path), "schedule", action]) == 0
    expected = (native.sys.executable, tmp_path / "cities") if action == "install" else ()
    assert calls == [(action, expected)]
