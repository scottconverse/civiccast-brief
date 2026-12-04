#!/usr/bin/env bash
# Build natively on Ubuntu 24.04 x86_64. Install does not download Python or pip packages.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
out=${1:?usage: build-deb.sh OUTPUT_DIRECTORY}
mkdir -p "$out"
out=$(cd "$out" && pwd)
test "$(uname -s)" = Linux
test "$(uname -m)" = x86_64
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export UV_PYTHON_INSTALL_DIR="$work/managed-python"
uv python install 3.12
python=$(uv python find --managed-python 3.12)
runtime=$("$python" -c 'import os,sys; print(os.path.realpath(sys.base_prefix))')
package="$work/package"
app="$package/opt/civiccast-brief"
mkdir -p "$app/bin" "$package/DEBIAN" "$package/usr/bin" \
  "$package/usr/share/applications" "$package/usr/share/doc/civiccast-brief"
cp -a "$runtime" "$app/python"
test ! -L "$app/python"
test -x "$app/python/bin/python3.12"
# uv's version alias is a symlink into its build cache. Only the resolved standalone
# distribution belongs in the package; no link may point into the temporary tree.
if find "$app/python" -type l -lname "$work/*" -print -quit | grep -q .; then
  echo 'A packaged runtime symlink still points to the build directory' >&2
  exit 1
fi
cp "$(command -v uv)" "$app/bin/uv"
cd "$repo"
uv export --frozen --no-dev --extra browser --no-emit-project > "$work/requirements.txt"
uv pip install --python "$python" --target "$app/python/lib/python3.12/site-packages" \
  -r "$work/requirements.txt"
uv build --wheel --out-dir "$work/wheels"
uv pip install --python "$python" --target "$app/python/lib/python3.12/site-packages" \
  --no-deps "$work"/wheels/*.whl
cp -a report-local-news "$app/python/lib/python3.12/report-local-news"
cp LICENSE NOTICE "$package/usr/share/doc/civiccast-brief/"
cp docs/ubuntu-operator.md "$package/usr/share/doc/civiccast-brief/README.md"
cp installer/linux/civiccast-brief "$package/usr/bin/"
cp installer/linux/civiccast-brief.desktop "$package/usr/share/applications/"
chmod 755 "$package/usr/bin/civiccast-brief" "$app/bin/uv"
version=$("$python" -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
commit=$(git rev-parse HEAD)
printf '%s\n' "$commit" > "$app/CANDIDATE"
cat > "$package/DEBIAN/control" <<EOF
Package: civiccast-brief
Version: ${version}+native1
Architecture: amd64
Maintainer: CivicCast Brief contributors
Section: news
Priority: optional
Depends: libc6 (>= 2.39), libgcc-s1, libstdc++6, zlib1g, libsecret-tools, gnome-keyring, dbus-user-session, ffmpeg (>= 6.1), espeak-ng, xdg-utils, ca-certificates
Description: Local meeting journalism and publisher editor desk
 Self-contained Python application with an editor-curated newsletter desk.
 Uses the current user's Linux secret service and optional systemd user timer.
EOF
# No postinstall scripts run a desk, open browsers, change user timers or touch credentials.
dpkg-deb --root-owner-group --build "$package" "$out/civiccast-brief_${version}+native1_amd64.deb"
(cd "$out" && sha256sum ./*.deb > SHA256SUMS)
printf 'Built candidate %s\n' "$commit"
