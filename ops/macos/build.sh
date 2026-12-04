#!/bin/bash
# Native arm64 builder. Run on macOS 15 Apple Silicon with uv and Homebrew.
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd)"
source "$repo/ops/macos/macho.sh"
out="${1:?usage: build.sh OUTPUT_DIR}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
test "$(uname -s)" = Darwin
test "$(uname -m)" = arm64
stage="$(mktemp -d)"
trap 'chmod -R u+w "$stage"; rm -rf "$stage"' EXIT
app="$stage/root/Applications/CivicCast Brief.app"
resources="$app/Contents/Resources"
mkdir -p "$resources" "$app/Contents/MacOS" "$stage/wheels"
uv python install 3.12
python="$(uv python find --managed-python 3.12)"
runtime="$("$python" -c 'import os, sys; print(os.path.realpath(sys.base_prefix))')"
ditto "$runtime" "$resources/runtime"
test ! -L "$resources/runtime"
test -x "$resources/runtime/bin/python3.12"
"$resources/runtime/bin/python3.12" - "$resources/runtime" <<'PY'
import os
import sys
from pathlib import Path

runtime = Path(sys.argv[1]).resolve(strict=True)
executable = Path(sys.executable).resolve(strict=True)
assert executable.is_file() and os.access(executable, os.X_OK), executable
assert executable.is_relative_to(runtime), f"Python escapes packaged runtime: {executable}"
assert Path(sys.base_prefix).resolve() == runtime, sys.base_prefix
for path in runtime.rglob("*"):
    if path.is_symlink():
        target = path.resolve(strict=True)
        assert target.is_relative_to(runtime), f"Runtime symlink escapes package: {path}"
print(f"Relocated Python verified: {executable}")
PY
uv export --project "$repo" --frozen --no-dev --extra browser --no-emit-project > "$stage/requirements.txt"
uv pip install --python "$resources/runtime/bin/python3.12" --target "$resources/runtime/lib/python3.12/site-packages" -r "$stage/requirements.txt"
uv build --project "$repo" --wheel --out-dir "$stage/wheels"
uv pip install --python "$resources/runtime/bin/python3.12" --target "$resources/runtime/lib/python3.12/site-packages" --no-deps "$stage"/wheels/*.whl
version="${CIVICCAST_BUILD_VERSION:-$("$resources/runtime/bin/python3.12" -c 'import importlib.metadata; print(importlib.metadata.version("civiccast-brief"))')}"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || { echo 'Invalid numeric package version' >&2; exit 1; }
app_version="$("$resources/runtime/bin/python3.12" -c 'import importlib.metadata; print(importlib.metadata.version("civiccast-brief"))')"
[ "$version" = "$app_version" ] || { echo 'Requested package version differs from application version' >&2; exit 1; }
# The pinned editorial skill intentionally lives outside the import package.
ditto "$repo/report-local-news" "$resources/runtime/lib/python3.12/report-local-news"
mkdir -p "$resources/tools"
cp "$(command -v uv)" "$resources/tools/uv"
if ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
  HOMEBREW_NO_AUTO_UPDATE=1 brew install ffmpeg
fi
"$resources/runtime/bin/python3.12" "$repo/ops/macos/bundle_tools.py" "$resources/tools" "$(command -v ffmpeg)" "$(command -v ffprobe)"
cp "$repo/ops/macos/civiccast-brief" "$app/Contents/MacOS/civiccast-brief"
cp "$repo/ops/macos/Info.plist" "$app/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $version" "$app/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion $version" "$app/Contents/Info.plist"
cp "$repo/LICENSE" "$resources/LICENSE"
cp "$repo/NOTICE" "$resources/NOTICE"
git -C "$repo" rev-parse HEAD > "$resources/CANDIDATE.txt"
chmod +x "$app/Contents/MacOS/civiccast-brief"
# Ad-hoc signing makes modified Mach-O images executable on Apple Silicon.
# It provides neither Developer ID identity nor notarization/Gatekeeper approval.
find "$resources" -type f -print0 | while IFS= read -r -d '' item; do
  if is_macho_runtime "$item"; then codesign --force --sign - "$item"; fi
done
while IFS= read -r -d '' bundle; do
  codesign --force --sign - "$bundle"
done < <(find "$resources" -depth -type d \( -name '*.framework' -o -name '*.bundle' -o -name '*.xpc' -o -name '*.app' \) -print0)
codesign --force --sign - "$app"
"$app/Contents/MacOS/civiccast-brief" --version
# Protect the resource seal from Python cache writes and accidental runtime edits,
# including when invoking the bundled interpreter directly. Cache/tool/model data
# belongs in the operator's writable data folders, outside this app.
chmod -R a-w "$app"
codesign --verify --deep --strict --verbose=4 "$app"
pkgbuild --root "$stage/root" --identifier org.civiccastbrief.operator --version "$version" --install-location / "$out/CivicCast-Brief-macOS-arm64.pkg"
ditto -c -k --keepParent "$app" "$out/CivicCast-Brief-macOS-arm64.app.zip"
cd "$out"
shasum -a 256 CivicCast-Brief-macOS-arm64.pkg CivicCast-Brief-macOS-arm64.app.zip > SHA256SUMS-macOS.txt
