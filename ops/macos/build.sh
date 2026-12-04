#!/bin/bash
# Native arm64 builder. Run on macOS 14/15 Apple Silicon with uv and Homebrew.
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd)"
out="${1:?usage: build.sh OUTPUT_DIR}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
test "$(uname -s)" = Darwin
test "$(uname -m)" = arm64
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
app="$stage/root/Applications/CivicCast Brief.app"
resources="$app/Contents/Resources"
mkdir -p "$resources" "$app/Contents/MacOS" "$stage/wheels"
uv python install 3.12
python="$(uv python find --managed-python 3.12)"
runtime="$(cd "$(dirname "$python")/.." && pwd)"
ditto "$runtime" "$resources/runtime"
uv export --project "$repo" --frozen --no-dev --extra browser --no-emit-project > "$stage/requirements.txt"
uv pip install --python "$resources/runtime/bin/python3.12" --target "$resources/runtime/lib/python3.12/site-packages" -r "$stage/requirements.txt"
uv build --project "$repo" --wheel --out-dir "$stage/wheels"
uv pip install --python "$resources/runtime/bin/python3.12" --target "$resources/runtime/lib/python3.12/site-packages" --no-deps "$stage"/wheels/*.whl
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
cp "$repo/LICENSE" "$resources/LICENSE"
git -C "$repo" rev-parse HEAD > "$resources/CANDIDATE.txt"
chmod +x "$app/Contents/MacOS/civiccast-brief"
# Ad-hoc signing makes modified Mach-O images executable on Apple Silicon.
# It provides neither Developer ID identity nor notarization/Gatekeeper approval.
find "$resources" -type f -print0 | while IFS= read -r -d '' item; do
  if file "$item" | grep -q 'Mach-O'; then codesign --force --sign - "$item"; fi
done
codesign --force --deep --sign - "$app"
codesign --verify --deep --strict "$app"
"$app/Contents/MacOS/civiccast-brief" --version
pkgbuild --root "$stage/root" --identifier org.civiccastbrief.operator --version 1.0.0 --install-location / "$out/CivicCast-Brief-macOS-arm64.pkg"
ditto -c -k --keepParent "$app" "$out/CivicCast-Brief-macOS-arm64.app.zip"
cd "$out"
shasum -a 256 CivicCast-Brief-macOS-arm64.pkg CivicCast-Brief-macOS-arm64.app.zip > SHA256SUMS-macOS.txt
