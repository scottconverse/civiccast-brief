"""Launch the installed native command, independently of the checkout's imports.

Writes bounded HTTP, writable-private-data, tool provenance and process cleanup
evidence. No accounts, city jobs, emails or browser windows are opened.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def installed_paths() -> tuple[Path, Path, Path]:
    if sys.platform == "darwin":
        app = Path("/Applications/CivicCast Brief.app")
        return (
            app / "Contents/MacOS/civiccast-brief",
            app,
            app / "Contents/Resources/CANDIDATE.txt",
        )
    if sys.platform.startswith("linux"):
        cli = shutil.which("civiccast-brief")
        if not cli:
            raise RuntimeError("Installed civiccast-brief command was not found")
        root = Path("/opt/civiccast-brief")
        return Path(cli), root, root / "CANDIDATE"
    raise RuntimeError("This acceptance targets macOS and Linux installations")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=True)
    data = output / "operator-data"
    if data.exists():
        raise RuntimeError("Use a fresh output folder; operator-data already exists")
    cli, root, candidate = installed_paths()
    assert cli.is_file() and os.access(cli, os.X_OK), cli
    env = os.environ.copy()
    for variable in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        env.pop(variable, None)
    env["PYTHONNOUSERSITE"] = "1"
    doctor = json.loads(
        subprocess.check_output(
            [str(cli), "--data", str(data), "doctor"], cwd=output, env=env, text=True, timeout=30
        )
    )
    python = Path(doctor["python"]).resolve(strict=True)
    assert python.is_relative_to(root.resolve()), doctor
    tools = doctor["tools"]
    for name in ("uv", "ffmpeg", "ffprobe"):
        assert tools.get(name), f"Installed command cannot discover {name}"
        tool = Path(tools[name]).resolve(strict=True)
        assert os.access(tool, os.X_OK), tool
        # Linux media tools come from explicit distribution package dependencies.
        # macOS promises a self-contained tool closure inside the app.
        if sys.platform == "darwin" or name == "uv":
            assert tool.is_relative_to(root.resolve()), f"Unbundled {name}: {tool}"
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    result = {
        "passed": False,
        "candidate": candidate.read_text().strip(),
        "uname": list(platform.uname()),
        "installed_command": str(cli),
        "doctor": doctor,
        "source_pythonpath_removed": True,
    }
    # Logs contain only a fresh, unconfigured desk; retain failures for diagnosis.
    with (output / "installed-desk.log").open("w") as log:
        process = subprocess.Popen(
            [str(cli), "--data", str(data), "desk", "--no-browser", "--port", str(port)],
            cwd=output,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            url = f"http://127.0.0.1:{port}/sign-in"
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                assert process.poll() is None, "Installed desk exited; see installed-desk.log"
                try:
                    with urllib.request.urlopen(url, timeout=1) as response:
                        html = response.read().decode("utf-8")
                        assert response.status == 200
                        assert "<form" in html and "password" in html.lower()
                        result["http"] = {"url": url, "status": response.status, "login_form": True}
                        break
                except (urllib.error.URLError, ConnectionError):
                    time.sleep(0.2)
            else:
                raise AssertionError("Installed desk did not serve its login form in 45 seconds")
            database = data / "desk.db"
            assert database.is_file() and not database.is_symlink(), database
            assert database.resolve().is_relative_to(data.resolve())
            mode = stat.S_IMODE(data.stat().st_mode)
            assert mode & 0o077 == 0, f"Operator folder is accessible to other users: {mode:o}"
            with sqlite3.connect(f"{database.as_uri()}?mode=rw", uri=True, timeout=5) as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE _native_launch_probe (value TEXT)")
                db.execute("INSERT INTO _native_launch_probe VALUES ('writable')")
                assert db.execute("SELECT value FROM _native_launch_probe").fetchone() == (
                    "writable",
                )
                db.execute("DROP TABLE _native_launch_probe")
            result["operator_data"] = {
                "path": str(data),
                "directory_mode": f"{mode:04o}",
                "database_mode": f"{stat.S_IMODE(database.stat().st_mode):04o}",
                "database_write_transaction": "passed",
                "private_by_parent_directory": True,
            }
            result["passed"] = True
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            result["owned_process"] = {
                "pid": process.pid,
                "stopped": process.poll() is not None,
                "returncode": process.returncode,
            }
            (output / "launch-acceptance.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
