"""An unset CIVICCAST_CF_ACCOUNT_ID must not clear an account id already in the environment."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

OPS = Path(__file__).resolve().parents[1] / "ops"
SCRIPTS = ["publish-city.ps1", "live-check.ps1", "weekly-city.ps1"]
READ = "GetEnvironmentVariable('CIVICCAST_CF_ACCOUNT_ID', 'User')"


def _account_lines(name: str) -> str:
    """The lines of a script that read the saved account id and set wrangler's variable."""
    lines = (OPS / name).read_text(encoding="utf-8").splitlines()
    picked = [
        line
        for line in lines
        if not line.lstrip().startswith("#")
        and (READ in line or re.search(r"\$env:CLOUDFLARE_ACCOUNT_ID\s*=", line))
    ]
    assert picked, f"{name} no longer sets the account id here"
    return "\n".join(picked)


@pytest.mark.skipif(not shutil.which("pwsh"), reason="needs pwsh")
@pytest.mark.parametrize("name", SCRIPTS)
@pytest.mark.parametrize(("saved", "expected"), [("", "from-caller"), ("from-user", "from-user")])
def test_account_id_is_only_replaced_by_a_saved_one(name: str, saved: str, expected: str) -> None:
    # Stand in for the User-scope read so the test does not depend on this machine's settings.
    block = _account_lines(name).replace(f"[Environment]::{READ}", "$env:FAKE_SAVED")
    script = block + "\nWrite-Output $env:CLOUDFLARE_ACCOUNT_ID"
    env = {**os.environ, "FAKE_SAVED": saved, "CLOUDFLARE_ACCOUNT_ID": "from-caller"}
    done = subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert done.stdout.strip() == expected
