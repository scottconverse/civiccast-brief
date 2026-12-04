"""Exercise real per-user launchd/systemd invocation and remove the test schedule."""

import argparse
import json
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

from civiccast_brief.review import weekly_task


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    assert not weekly_task.status().installed, "Refuse to replace an existing operator schedule"
    evidence = {"platform": sys.platform, "python": sys.executable}
    with tempfile.TemporaryDirectory(prefix="brief-scheduler-") as folder:
        cities = Path(folder) / "cities"
        city = cities / "native-acceptance" / "city"
        city.mkdir(parents=True)
        (city / "city.json").write_text(
            json.dumps({"slug": "native-acceptance", "name": "Native acceptance"})
        )
        override = None
        service_override = None
        scheduled_log = Path(folder) / "scheduled-command.log"
        try:
            weekly_task.install(sys.executable, cities)
            if sys.platform == "linux":
                # Accelerate only this ephemeral test timer, retaining the installed service.
                override = (
                    Path.home()
                    / ".config/systemd/user/civiccast-brief-weekly.timer.d/acceptance.conf"
                )
                override.parent.mkdir(parents=True)
                override.write_text("[Timer]\nOnActiveSec=2s\n")
                service_override = (
                    override.parent.parent / "civiccast-brief-weekly.service.d/acceptance.conf"
                )
                service_override.parent.mkdir(parents=True)
                service_override.write_text(
                    f"[Service]\nStandardOutput=append:{scheduled_log}\nStandardError=append:{scheduled_log}\n"
                )
                subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
                subprocess.run(
                    ["systemctl", "--user", "restart", "civiccast-brief-weekly.timer"], check=True
                )
                evidence["trigger"] = "real systemd timer, test-only OnActiveSec=2s"
            else:
                evidence["trigger"] = "real launchd RunAtLoad"
            for _ in range(60):
                status = weekly_task.status()
                captured = (
                    scheduled_log.exists()
                    and "native-acceptance: schedule off" in scheduled_log.read_text()
                )
                if status.last_result == 0 and (sys.platform != "linux" or captured):
                    break
                time.sleep(0.5)
            else:
                raise AssertionError(
                    f"Scheduler did not complete the installed run-due command: {status}"
                )
            evidence["completed"] = asdict(status)
            if sys.platform == "linux":
                evidence["output"] = scheduled_log.read_text()
            else:
                evidence["output"] = (
                    Path.home() / "Library/Logs/CivicCast Brief/weekly.log"
                ).read_text()
            assert "native-acceptance: schedule off" in evidence["output"]
        finally:
            weekly_task.remove()
            if override:
                override.unlink(missing_ok=True)
                override.parent.rmdir()
                service_override.unlink(missing_ok=True)
                service_override.parent.rmdir()
                subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
        assert not weekly_task.status().installed
        evidence["cleanup"] = "test schedule removed"
    args.out.write_text(json.dumps(evidence, indent=2, default=str))
    print("Native scheduler invocation and cleanup passed")


if __name__ == "__main__":
    main()
