#!/usr/bin/env bash
set -euo pipefail
export PATH="/opt/civiccast-brief/bin:$PATH"
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
sudo systemctl start "user@$(id -u).service"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
# Only the ephemeral runner's own keyring is created/unlocked; never a plaintext fallback.
password=$(head -c 24 /dev/urandom | base64)
printf '%s' "$password" | gnome-keyring-daemon --unlock --components=secrets > "$RUNNER_TEMP/evidence/keyring-session.txt"
unset password
py=/opt/civiccast-brief/python/bin/python3.12
status=0
"$py" ops/native/acceptance.py --out "$RUNNER_TEMP/evidence/operator" --source ops/native/meeting-source --published-source ops/native/published-source --credentials > "$RUNNER_TEMP/evidence/operator.log" 2>&1 || status=1
"$py" ops/native/scheduler-acceptance.py --out "$RUNNER_TEMP/evidence/scheduler.json" || status=1
"$py" ops/native/transcribe-acceptance.py --out "$RUNNER_TEMP/evidence/transcription" || status=1
"$py" ops/native/full-meeting-acceptance.py --out "$RUNNER_TEMP/evidence/full-meeting" || status=1
exit "$status"
