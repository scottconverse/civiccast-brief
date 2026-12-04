#!/usr/bin/env bash
# Temporary native-runner Ollama, public local model only; no service/global defaults.
# Usage: bash ops/native/provision-ollama.sh [qwen3.5:2b|qwen3.5:4b]
# After success: source "$RUNNER_TEMP/civiccast-ollama/environment.sh"
# Caller MUST trap: bash "$RUNNER_TEMP/civiccast-ollama/stop-owned-ollama.sh"
set -euo pipefail
: "${RUNNER_TEMP:?Set RUNNER_TEMP to an isolated native-runner scratch directory}"
PYTHON="${PYTHON:-python3}"
MODEL="${1:-qwen3.5:2b}"
case "$MODEL" in qwen3.5:2b|qwen3.5:4b) ;; *) echo 'Only the approved public local model sizes are supported.' >&2; exit 2;; esac
ROOT="$RUNNER_TEMP/civiccast-ollama"
if [ -e "$ROOT" ]; then
  echo 'Refusing to reuse an existing provision directory; preserve its ownership/evidence first.' >&2
  exit 2
fi
mkdir -p "$ROOT/install" "$ROOT/models"
ROOT="$(cd "$ROOT" && pwd -P)"
preserve_evidence() {
  "$PYTHON" - "$ROOT" "$RUNNER_TEMP/evidence/ollama" <<'SAVEPY'
import pathlib, shutil, sys
root, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
for name in ("metadata-http.json", "release.json", "provenance.json", "resource-headroom.json", "client-version.txt",
             "server-version.json", "model-provenance.json", "model-show.json", "tags.json",
             "compatibility-request.json", "compatibility.json", "serve.log", "pull.log",
             "download.log", "cleanup.json", "ollama.pid", "ollama-command.txt", "started-at.txt"):
    source = root / name
    if source.is_file():
        shutil.copy2(source, out / name)
print("Ollama diagnostic evidence preserved: " + str(out))
SAVEPY
}
finish_failure() {
  if [ -f "$ROOT/compatibility.json" ]; then cat "$ROOT/compatibility.json"; fi
  if [ -f "$ROOT/stop-owned-ollama.sh" ]; then bash "$ROOT/stop-owned-ollama.sh" || true; fi
  preserve_evidence || true
}
trap finish_failure EXIT
case "$(uname -s):$(uname -m)" in
  Darwin:arm64) ASSET=ollama-darwin.tgz ;;
  Linux:x86_64) ASSET=ollama-linux-amd64.tar.zst ;;
  *) echo 'Supported temporary targets are Apple Silicon macOS and x86_64 Linux.' >&2; exit 2;;
esac
# Read only this exact official metadata endpoint. The runner's existing short-lived
# token, when provided, stays in process memory and is never placed on argv or disk.
"$PYTHON" - "$ROOT" <<'METAPY'
import json, os, pathlib, sys, time, urllib.error, urllib.request
root = pathlib.Path(sys.argv[1])
url = "https://api.github.com/repos/ollama/ollama/releases/latest"
token = os.environ.get("GITHUB_TOKEN", "").strip()
headers = {"Accept": "application/vnd.github+json", "User-Agent": "CivicCastBrief-native-acceptance",
           "X-GitHub-Api-Version": "2022-11-28"}
if token:
    if not token.isascii() or any(char.isspace() for char in token):
        raise SystemExit("The supplied ephemeral runner token is malformed; no request made.")
    headers["Authorization"] = "Bearer " + token
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, response_headers, newurl):
        return None
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
request = urllib.request.Request(url, headers=headers, method="GET")
started = time.monotonic()
status, response_headers, body, error_type = None, {}, b"", None
try:
    with opener.open(request, timeout=60) as response:
        status = response.status
        response_headers = response.headers
        body = response.read(4_000_001)
        if len(body) > 4_000_000:
            raise ValueError("Metadata response exceeded bounded limit")
except urllib.error.HTTPError as exc:
    status = exc.code
    response_headers = exc.headers
    body = exc.read(8192)
    error_type = type(exc).__name__
except (OSError, ValueError) as exc:
    # Never stringify an exception that could include request authorization.
    error_type = type(exc).__name__
safe_names = {"date", "content-type", "x-ratelimit-limit", "x-ratelimit-remaining",
              "x-ratelimit-reset", "x-ratelimit-used", "x-ratelimit-resource", "retry-after",
              "x-github-request-id", "x-accepted-github-permissions", "x-accepted-oauth-scopes"}
safe_headers = {name.lower(): value for name, value in response_headers.items() if name.lower() in safe_names}
def redact(value):
    return value.replace(token, "[REDACTED]") if token else value
result = {"url": url, "method": "GET", "http_status": status,
          "ephemeral_runner_token_supplied": bool(token), "redirects_allowed": False,
          "safe_response_headers": {name: redact(value) for name, value in safe_headers.items()},
          "latency_seconds": time.monotonic() - started, "error_type": error_type}
if status != 200 or error_type:
    result["safe_response_body"] = redact(body.decode("utf-8", errors="replace")[:8192])
    result["limit"] = "No fallback credentials, provider or permissions were attempted; inspect actual response before retrying."
(root / "metadata-http.json").write_text(json.dumps(result, indent=2))
if status != 200 or error_type:
    print(json.dumps(result, indent=2))
    raise SystemExit("Official release metadata request failed; stopped before download or model trial.")
# Public release metadata only; this endpoint cannot legitimately contain our token.
text = body.decode("utf-8")
if token and token in text:
    raise SystemExit("Unexpected credential reflection in metadata response; response not persisted.")
json.loads(text)
(root / "release.json").write_text(text)
print(json.dumps(result, indent=2))
METAPY
"$PYTHON" - "$ROOT" "$ASSET" <<'PY'
import json, pathlib, shutil, sys
root, asset_name = pathlib.Path(sys.argv[1]), sys.argv[2]
release = json.loads((root / 'release.json').read_text())
asset = next(a for a in release['assets'] if a['name'] == asset_name)
url, digest, version = asset['browser_download_url'], asset.get('digest', ''), release['tag_name']
if not url.startswith(f'https://github.com/ollama/ollama/releases/download/{version}/'):
    raise SystemExit('Official resolved release asset URL failed provenance validation.')
if not digest.startswith('sha256:') or len(digest) != 71:
    raise SystemExit('Official release metadata is missing a SHA256 asset digest; refusing unchecked install.')
free = shutil.disk_usage(root).free
(root / 'resource-headroom.json').write_text(json.dumps({'free_bytes': free, 'asset_bytes': asset['size'], 'platform': sys.platform}, indent=2))
# Archive plus extracted runtime and public model; fail before a doomed download.
if free < asset['size'] * 2 + 3_000_000_000:
    raise SystemExit('Insufficient temporary disk headroom for archive, runtime and small model.')
(root / 'asset-url.txt').write_text(url)
(root / 'expected-sha256.txt').write_text(digest[7:])
(root / 'provenance.json').write_text(json.dumps({
    'repository': 'https://github.com/ollama/ollama', 'resolved_version': version,
    'release': release['html_url'], 'asset': asset_name, 'asset_url': url,
    'expected_sha256': digest[7:], 'github_asset_id': asset['id'],
    'release_published_at': release['published_at'],
}, indent=2))
PY
# The public archive and model processes need no GitHub credential.
unset GITHUB_TOKEN
curl -fsSL --retry 1 --connect-timeout 30 --max-time 1200 \
  "$(cat "$ROOT/asset-url.txt")" -o "$ROOT/$ASSET" > "$ROOT/download.log" 2>&1
"$PYTHON" - "$ROOT" "$ASSET" <<'PY'
import hashlib, json, pathlib, sys
root = pathlib.Path(sys.argv[1])
p = root / sys.argv[2]
h = hashlib.sha256()
with p.open('rb') as f:
    for block in iter(lambda: f.read(1024*1024), b''): h.update(block)
actual = h.hexdigest()
if actual != (root / 'expected-sha256.txt').read_text().strip():
    raise SystemExit('Official archive checksum verification failed; archive will not be executed.')
provenance = json.loads((root / 'provenance.json').read_text())
provenance['actual_sha256'] = actual
provenance['checksum_verified'] = True
(root / 'provenance.json').write_text(json.dumps(provenance, indent=2))
PY
case "$ASSET" in
  *.tar.zst) tar --zstd -xf "$ROOT/$ASSET" -C "$ROOT/install" ;;
  *.tgz) tar -xzf "$ROOT/$ASSET" -C "$ROOT/install" ;;
esac
BIN="$ROOT/install/bin/ollama"
if [ ! -x "$BIN" ]; then BIN="$ROOT/install/ollama"; fi
if [ ! -x "$BIN" ]; then echo 'Official archive has no expected executable.' >&2; exit 2; fi
printf '%s\n' "$BIN" > "$ROOT/ollama-bin.txt"
"$BIN" --version > "$ROOT/client-version.txt" 2>&1 || true
if curl -fsS --max-time 2 http://127.0.0.1:11434/api/version >/dev/null 2>&1; then
  echo 'An existing Ollama owns the loopback port; refusing to replace or reuse it.' >&2
  exit 2
fi
# Scope all settings to this child and environment file; do not touch global config.
export OLLAMA_HOST=127.0.0.1:11434
export OLLAMA_MODELS="$ROOT/models"
export OLLAMA_CONTEXT_LENGTH=16384
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_MAX_LOADED_MODELS=1
export OLLAMA_NO_CLOUD=1
export CIVICCAST_LLM_CONTEXT_TOKENS=16384
export CIVICCAST_LLM_OUTPUT_CAP=4096
# Scoped only to this explicitly selected temporary local model; DeepSeek LOW is protected.
export CIVICCAST_LLM_THINKING=false
nohup "$BIN" serve > "$ROOT/serve.log" 2>&1 < /dev/null &
OWNED_PID=$!
printf '%s\n' "$OWNED_PID" > "$ROOT/ollama.pid"
ps -p "$OWNED_PID" -o command= > "$ROOT/ollama-command.txt" || true
date -u '+%Y-%m-%dT%H:%M:%SZ' > "$ROOT/started-at.txt"
cat > "$ROOT/stop-owned-ollama.py" <<'CLEANPY'
"""Signal only snapshotted process identities under this unique temporary install."""
import json
import os
import pathlib
import shlex
import shutil
import signal
import subprocess
import sys
import time

root = pathlib.Path(__file__).resolve().parent
server_pid = int((root / "ollama.pid").read_text())
binary = (root / "ollama-bin.txt").read_text().strip()
install = str(root / "install") + "/"

def snapshot():
    output = subprocess.check_output(["ps", "-ww", "-axo", "pid=,ppid=,stat=,command="], text=True)
    rows = {}
    for line in output.splitlines():
        fields = line.strip().split(None, 3)
        if len(fields) == 4:
            pid, parent, status, command = fields
            rows[int(pid)] = {"pid": int(pid), "parent": int(parent), "status": status, "command": command}
    return rows

def unique_install(row):
    try:
        return shlex.split(row["command"])[0].startswith(install)
    except (ValueError, IndexError):
        return False

initial = snapshot()
# Include reparented runners under the unique install, as well as the recorded server.
owned = {pid: row for pid, row in initial.items() if unique_install(row)}
server = initial.get(server_pid)
refused = []
if server and not server["status"].startswith("Z"):
    if server["command"] != binary + " serve":
        refused.append({"pid": server_pid, "reason": "Recorded server PID identity changed; not signaled."})
    else:
        owned[server_pid] = server
report = {"started_at_epoch": time.time(), "install_root": str(root / "install"),
          "initial_owned_processes": list(owned.values()), "refused": refused, "actions": []}

def signal_same(pid, before, sig):
    current = snapshot().get(pid)
    if not current or current["status"].startswith("Z"):
        return
    if current["command"] != before["command"]:
        report["actions"].append({"pid": pid, "action": "not_signaled_identity_changed"})
        return
    try:
        os.kill(pid, sig)
        report["actions"].append({"pid": pid, "action": signal.Signals(sig).name, "command": before["command"]})
    except ProcessLookupError:
        pass

# Give the server the first opportunity to shut down its runners normally.
if server_pid in owned:
    signal_same(server_pid, owned[server_pid], signal.SIGTERM)
for _ in range(5):
    current = snapshot()
    active = {pid: before for pid, before in owned.items()
              if pid in current and current[pid]["command"] == before["command"]
              and not current[pid]["status"].startswith("Z")}
    if not active:
        break
    time.sleep(1)
# Runners still alive are signaled only while their snapshotted identity matches.
for pid, before in active.items():
    signal_same(pid, before, signal.SIGTERM)
for _ in range(5):
    current = snapshot()
    active = {pid: before for pid, before in owned.items()
              if pid in current and current[pid]["command"] == before["command"]
              and not current[pid]["status"].startswith("Z")}
    if not active:
        break
    time.sleep(1)
for pid, before in active.items():
    signal_same(pid, before, signal.SIGKILL)
if active:
    time.sleep(1)
final = snapshot()
# Also report any unexpected new runner under this install; never claim terminal while it runs.
remaining = [row for row in final.values() if unique_install(row) and not row["status"].startswith("Z")]
report["final_owned_process_states"] = [
    {"pid": pid, "state": "absent" if pid not in final else
     "zombie_terminal" if final[pid]["status"].startswith("Z") else
     "identity_changed_not_owned" if final[pid]["command"] != before["command"] else "running"}
    for pid, before in owned.items()
]
report["remaining_install_processes"] = remaining
report["terminal_verified"] = not remaining and not refused
report["finished_at_epoch"] = time.time()
(root / "cleanup.json").write_text(json.dumps(report, indent=2))
evidence = root.parent / "evidence" / "ollama"
evidence.mkdir(parents=True, exist_ok=True)
shutil.copy2(root / "cleanup.json", evidence / "cleanup.json")
print(json.dumps({"owned_process_count": len(owned), "terminal_verified": report["terminal_verified"],
                  "remaining_count": len(remaining), "refused_count": len(refused)}))
raise SystemExit(0 if report["terminal_verified"] else 1)
CLEANPY
cat > "$ROOT/stop-owned-ollama.sh" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd -P)"
"${PYTHON:-python3}" "$root/stop-owned-ollama.py"
SH
chmod 700 "$ROOT/stop-owned-ollama.sh"
ready=0
for attempt in $(seq 1 30); do
  if ! kill -0 "$OWNED_PID" 2>/dev/null; then echo 'Owned Ollama exited during startup; see serve.log.' >&2; exit 1; fi
  if curl -fsS --max-time 2 http://127.0.0.1:11434/api/version -o "$ROOT/server-version.json"; then ready=1; break; fi
  sleep 2
done
if [ "$ready" -ne 1 ]; then echo 'Owned Ollama did not become ready in the bounded startup window.' >&2; finish_failure; exit 1; fi
# Run pull as a child with a finite timeout and complete output in a log, never auth.
"$PYTHON" - "$BIN" "$MODEL" "$ROOT/pull.log" <<'PY'
import subprocess, sys
with open(sys.argv[3], 'w') as log:
    subprocess.run([sys.argv[1], 'pull', sys.argv[2]], stdout=log, stderr=subprocess.STDOUT, timeout=1800, check=True)
PY
curl -fsS --max-time 10 http://127.0.0.1:11434/api/tags -o "$ROOT/tags.json"
"$PYTHON" - "$ROOT" "$MODEL" <<'PY'
import json, pathlib, sys, urllib.request
root, model = pathlib.Path(sys.argv[1]), sys.argv[2]
tags = json.loads((root / 'tags.json').read_text())
item = next((item for item in tags['models'] if item['name'] == model), None)
if not item or not item.get('digest'):
    raise SystemExit('Pulled model is absent from tags or has no digest.')
request = urllib.request.Request('http://127.0.0.1:11434/api/show', data=json.dumps({'model': model}).encode(), headers={'Content-Type': 'application/json'})
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with opener.open(request, timeout=15) as response:
    show = json.load(response)
(root / 'model-show.json').write_text(json.dumps(show, indent=2))
(root / 'model-provenance.json').write_text(json.dumps({'name': model, 'digest': item['digest'], 'size': item.get('size'), 'runtime_context': 16384, 'output_cap': 4096, 'cloud_disabled': True, 'local_public_pull': True, 'thinking': False, 'parallel': 1, 'max_loaded_models': 1}, indent=2))
PY
# Probe the explicit temporary local-model false-thinking profile before the full workflow.
# A 64-token cutoff is acceptable here: this tests API compatibility, not editorial quality.
"$PYTHON" - "$ROOT" "$MODEL" <<'COMPATPY'
import json, pathlib, signal, sys, time, urllib.error, urllib.request
root, model = pathlib.Path(sys.argv[1]), sys.argv[2]
body = {"model": model, "messages": [{"role": "user", "content": "Reply with only OK."}],
        "stream": True, "think": False, "options": {"num_ctx": 16384, "num_predict": 64}}
(root / "compatibility-request.json").write_text(json.dumps(body, indent=2))
request = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
started = time.monotonic()
status, chunks, error_type = None, [], None
def deadline(*_):
    raise TimeoutError("Compatibility probe exceeded total 300-second budget")
signal.signal(signal.SIGALRM, deadline)
signal.alarm(300)
try:
    with opener.open(request, timeout=300) as response:
        status = response.status
        for raw in response:
            if time.monotonic() - started > 300:
                raise TimeoutError("Compatibility probe exceeded total 300-second budget")
            if raw.strip():
                chunks.append(json.loads(raw))
except urllib.error.HTTPError as exc:
    status = exc.code
    chunks.append({"http_error_body": exc.read(8192).decode("utf-8", errors="replace")})
    error_type = type(exc).__name__
except (OSError, ValueError) as exc:
    error_type = type(exc).__name__
finally:
    signal.alarm(0)
errors = [chunk.get("error") for chunk in chunks if chunk.get("error")]
done = next((chunk for chunk in reversed(chunks) if chunk.get("done")), None)
result = {"model": model, "think": False, "context": 16384, "output_cap": 64,
          "http_status": status, "latency_seconds": time.monotonic() - started,
          "error_type": error_type, "api_errors": errors,
          "completed_stream": done is not None, "done_reason": (done or {}).get("done_reason"),
          "response_tail": chunks[-3:],
          "compatible": status == 200 and not errors and error_type is None and done is not None,
          "scope": "Tiny API compatibility probe only; cutoff/response quality is not editorial acceptance."}
(root / "compatibility.json").write_text(json.dumps(result, indent=2))
if not result["compatible"]:
    raise SystemExit("Actual scoped local-model API compatibility probe failed; see compatibility.json before changing any settings.")
COMPATPY

{
  printf 'export PATH=%q:"$PATH"\n' "$(dirname "$BIN")"
  for name in OLLAMA_HOST OLLAMA_MODELS OLLAMA_CONTEXT_LENGTH OLLAMA_NUM_PARALLEL OLLAMA_MAX_LOADED_MODELS OLLAMA_NO_CLOUD CIVICCAST_LLM_CONTEXT_TOKENS CIVICCAST_LLM_OUTPUT_CAP CIVICCAST_LLM_THINKING; do
    printf 'export %s=%q\n' "$name" "${!name}"
  done
} > "$ROOT/environment.sh"
preserve_evidence
trap - EXIT
printf 'Verified temporary Ollama and public %s are ready. Ownership/provenance: %s\n' "$MODEL" "$ROOT"
printf 'Next: source %q; run scoped native workflow; cleanup with bash %q.\n' "$ROOT/environment.sh" "$ROOT/stop-owned-ollama.sh"
