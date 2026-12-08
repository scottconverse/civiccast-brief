"""A Windows child is started with no console of its own (Boulder, 26 November 2026)."""

from civiccast_brief.speech import windows_process as W


def test_a_windows_child_never_gets_its_own_console(monkeypatch):
    monkeypatch.setattr(W.sys, "platform", "win32")
    monkeypatch.setattr(W.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    # Even with stdout and stderr open, as under the scheduled task's log pipe.
    assert W.hidden_process_kwargs() == {"creationflags": 0x08000000}


def test_other_systems_are_unchanged(monkeypatch):
    monkeypatch.setattr(W.sys, "platform", "linux")
    assert W.hidden_process_kwargs() == {}
