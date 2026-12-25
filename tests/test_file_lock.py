"""One holder at a time across processes, and a dead holder's lock does not block for ever."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from civiccast_brief.file_lock import held

SRC = Path(__file__).resolve().parents[1] / "src"
HOLDER = """
import sys, time
from pathlib import Path
from civiccast_brief.file_lock import held
with held(Path(sys.argv[1]), who="other", waiting="waiting"):
    print("held", flush=True)
    time.sleep(600)
"""


def test_a_second_holder_waits_and_says_so(tmp_path):
    path = tmp_path / "deep" / "publish.lock"
    said: list[str] = []
    order: list[str] = []

    def second() -> None:
        with held(path, who="desk", waiting="desk: waiting", say=said.append, poll_s=0.01):
            order.append("second")

    with held(path, who="weekly", waiting="weekly: waiting"):
        thread = threading.Thread(target=second)
        thread.start()
        deadline = time.monotonic() + 10
        while not said and time.monotonic() < deadline:
            time.sleep(0.01)
        order.append("first")
    thread.join(10)
    assert order == ["first", "second"]
    assert said[0] == "desk: waiting" and said[1].startswith("desk: waited ")


def test_a_dead_holder_s_lock_is_free_again(tmp_path):
    path = tmp_path / "publish.lock"
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(path)],
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": str(SRC)},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        holder.kill()
        holder.wait(10)
        taken: list[bool] = []

        def take() -> None:
            with held(path, who="desk", waiting="waiting", say=lambda _: None, poll_s=0.01):
                taken.append(True)

        thread = threading.Thread(target=take, daemon=True)
        thread.start()
        thread.join(10)
        assert taken == [True]
    finally:
        holder.kill()
        holder.stdout.close()
