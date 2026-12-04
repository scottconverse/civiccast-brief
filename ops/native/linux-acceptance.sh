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
if [ "${NATIVE_FULL_FLOW:-1}" = 1 ]; then
  export PYTHON="$py"
  if bash ops/native/provision-ollama.sh qwen3.5:2b > "$RUNNER_TEMP/evidence/ollama-provision.log" 2>&1; then
    source "$RUNNER_TEMP/civiccast-ollama/environment.sh"
    trap 'bash "$RUNNER_TEMP/civiccast-ollama/stop-owned-ollama.sh" > "$RUNNER_TEMP/evidence/ollama-cleanup.log" 2>&1' EXIT
    "$py" ops/native/full-meeting-acceptance.py --model qwen3.5:2b --out "$RUNNER_TEMP/evidence/full-meeting" > "$RUNNER_TEMP/evidence/full-meeting.log" 2>&1 || status=1
    if [ -d "$RUNNER_TEMP/evidence/full-meeting/published-source" ]; then
      "$py" ops/native/scheduled-newsletter.py --source "$RUNNER_TEMP/evidence/full-meeting/published-source" --out "$RUNNER_TEMP/evidence/scheduled-newsletter" --city denver > "$RUNNER_TEMP/evidence/scheduled-newsletter.log" 2>&1 || status=1
    fi
    mkdir -p "$RUNNER_TEMP/evidence/ollama"
    cp "$RUNNER_TEMP/civiccast-ollama/"*.json "$RUNNER_TEMP/evidence/ollama/"
  else
    status=1
  fi
fi
exit "$status"
