"""Run after apt installs the real .deb, as its ordinary (non-root) operator.

This is installation smoke evidence only; the shared native acceptance exercises
the real meeting, story, speech and newsletter. No provider secrets are required.
"""

import json
import os
import platform
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


def main():
    assert os.geteuid() != 0, "Run operator acceptance as an ordinary user"
    assert platform.machine() == "x86_64"
    python = "/opt/civiccast-brief/python/bin/python3.12"
    for program in (python, "civiccast-brief", "ffmpeg", "ffprobe", "espeak-ng", "secret-tool"):
        assert shutil.which(program), f"Missing installed program: {program}"
    subprocess.run(["civiccast-brief", "doctor"], check=True)
    subprocess.run([python, "-m", "civiccast_brief.speech", "--version"], check=True)
    subprocess.run(["/opt/civiccast-brief/bin/uv", "--version"], check=True)
    with tempfile.TemporaryDirectory(prefix="civiccast-installed-") as folder:
        data = Path(folder)
        log = (data / "desk.log").open("w")
        # Invoke the installed desktop entry's command, with isolated writable data.
        proc = subprocess.Popen(
            [
                "civiccast-brief",
                "--data",
                str(data / "data"),
                "desk",
                "--no-browser",
                "--port",
                "18765",
            ],
            stdout=log,
            stderr=log,
        )
        try:
            for attempt in range(100):
                if proc.poll() is not None:
                    raise AssertionError((data / "desk.log").read_text())
                try:
                    response = urllib.request.urlopen("http://127.0.0.1:18765/", timeout=1)
                    html = response.read().decode()
                    assert response.status == 200
                    assert "CivicCast" in html or "Create" in html or "Sign" in html
                    break
                except (urllib.error.URLError, ConnectionError):
                    time.sleep(0.1)
            else:
                raise AssertionError("Installed desk did not answer")
            assert (data / "data/desk.db").is_file()
        finally:
            proc.terminate()
            proc.wait(timeout=20)
            log.close()
    print(
        json.dumps(
            {
                "installed_desk": "passed",
                "architecture": platform.machine(),
                "os": Path("/etc/os-release").read_text(),
                "candidate": Path("/opt/civiccast-brief/CANDIDATE").read_text().strip(),
            }
        )
    )


if __name__ == "__main__":
    main()
