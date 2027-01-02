#!/usr/bin/env bash
# installer/linux/build-deb.sh
#
# Build the Revoluzen Flow Debian package (.deb).
#
# Output target distros: Ubuntu 22.04+, Debian 12+.
#
# Prereqs (one-time):
#   sudo apt install dpkg-dev fakeroot python3-venv nodejs npm
#   And a Python 3.12+ venv at <repo>/.venv with pyinstaller installed.
#
# Usage:
#   ./build-deb.sh
#
# Output:
#   installer/linux/output/revoluzen_flow_<version>_amd64.deb

set -euo pipefail

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
REPO_ROOT="$( cd "$SCRIPT_DIR/../.." && pwd )"
# Read the version from pyproject.toml rather than hardcoding it — a stale
# literal here silently ships a package whose filename and metadata disagree
# with the code inside it.
VERSION="$(grep -m1 -E '^version = "' "$REPO_ROOT/pyproject.toml" | tr -d '\r' | sed -E 's/^version = "([^"]+)"/\1/')"
[[ -n "$VERSION" ]] || { echo "could not read version from pyproject.toml"; exit 1; }
ARCH="amd64"
PKG_NAME="revoluzen-flow"

echo
echo "  Revoluzen Flow .deb build"
echo "  Repo:    $REPO_ROOT"
echo "  Version: $VERSION"
echo

STAGING="$SCRIPT_DIR/build/deb-staging"
OUTPUT_DIR="$SCRIPT_DIR/output"

rm -rf "$STAGING" "$OUTPUT_DIR"
mkdir -p "$OUTPUT_DIR" \
         "$STAGING/DEBIAN" \
         "$STAGING/usr/lib/$PKG_NAME" \
         "$STAGING/usr/bin" \
         "$STAGING/usr/share/applications" \
         "$STAGING/usr/share/icons/hicolor/256x256/apps" \
         "$STAGING/usr/share/doc/$PKG_NAME"

# ── 1. Frontend ──
echo "  [1/4] Building frontend..."
( cd "$REPO_ROOT/frontend" && npm install --silent && npm run build )

# ── 2. Freeze backend ──
# The shared spec (installer/windows/revoluzen-flow.spec), the one the Windows
# and macOS builds use. This used to be an inline `--collect-all revoluzen-flow`:
# a hyphen is not an importable name, so PyInstaller collected nothing of the
# app itself, and the bundle had no UI, connector manifests or seed data. The
# v1.0.1 tag's release run stopped here. The spec collects the whole app plus
# the dynamically imported modules the old four-package command never reached.
echo "  [2/4] Freezing backend with PyInstaller..."
PYTHON="$REPO_ROOT/.venv/bin/python"
[[ -x "$PYTHON" ]] || { echo "Python venv not found at $PYTHON"; exit 1; }

( cd "$REPO_ROOT" && \
  "$PYTHON" scripts/stage_frontend.py && \
  "$PYTHON" scripts/stage_docs.py && \
  "$PYTHON" tools/package_preflight.py --strict && \
  "$PYTHON" -m PyInstaller installer/windows/revoluzen-flow.spec \
    --noconfirm --clean \
    --distpath "$STAGING/usr/lib/$PKG_NAME/runtime" \
    --workpath "$SCRIPT_DIR/build/pyi-deb" )

# The spec names the executable `revoluzen` inside a `revoluzen-flow` folder,
# matching the console script in pyproject.toml. Prove it runs before packaging.
FROZEN="$STAGING/usr/lib/$PKG_NAME/runtime/revoluzen-flow/revoluzen"
[[ -x "$FROZEN" ]] || { echo "freeze did not produce $FROZEN"; exit 1; }
"$FROZEN" selftest || { echo "frozen binary failed selftest"; exit 1; }

# NOTE: no separate frontend copy here. Older revisions copied frontend/dist
# to /usr/lib/revoluzen-flow/frontend-dist, which main.py never looks for — the
# package installed cleanly and served a blank page. The UI now travels
# inside the PyInstaller bundle via the staging step above.

# Verify the frozen bundle actually carries the UI, rather than discovering it
# after the .deb is on someone's machine.
if ! find "$STAGING/usr/lib/$PKG_NAME/runtime" -path '*/revoluzen_flow/frontend_dist/index.html' -print -quit | grep -q .; then
  echo "ERROR: the PyInstaller bundle has no revoluzen_flow/frontend_dist/index.html."
  echo "       The package would install and serve a blank page. Refusing to build."
  exit 1
fi

# Symlink revoluzen-flow onto PATH
ln -sf "/usr/lib/$PKG_NAME/runtime/revoluzen-flow/revoluzen" "$STAGING/usr/bin/revoluzen"

# Desktop launcher (opens the localhost UI in default browser)
cat > "$STAGING/usr/share/applications/revoluzen-flow.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Revoluzen Flow
GenericName=Data Pipeline Studio
Comment=Build, run, and schedule data pipelines locally
Exec=xdg-open http://localhost:8001
Icon=revoluzen-flow
Terminal=false
Categories=Development;Database;
StartupNotify=true
EOF

# Optional icon — only copy if it exists, the .deb is valid either way
if [[ -f "$SCRIPT_DIR/../windows/icons/revoluzen-flow.png" ]]; then
  cp "$SCRIPT_DIR/../windows/icons/revoluzen-flow.png" \
     "$STAGING/usr/share/icons/hicolor/256x256/apps/revoluzen-flow.png"
fi

# Docs
cp "$REPO_ROOT/README.md"  "$STAGING/usr/share/doc/$PKG_NAME/"
cp "$REPO_ROOT/LICENSE"    "$STAGING/usr/share/doc/$PKG_NAME/copyright"
[[ -f "$REPO_ROOT/NOTICE" ]] && cp "$REPO_ROOT/NOTICE" "$STAGING/usr/share/doc/$PKG_NAME/"

# ── 3. DEBIAN/ control files ──
echo "  [3/4] Generating DEBIAN/ metadata..."

# Compute the installed size (in KB) for the control file
INSTALLED_SIZE_KB="$(du -sk "$STAGING" | cut -f1)"

cp "$SCRIPT_DIR/debian/control"  "$STAGING/DEBIAN/control"
cp "$SCRIPT_DIR/debian/postinst" "$STAGING/DEBIAN/postinst"
cp "$SCRIPT_DIR/debian/prerm"    "$STAGING/DEBIAN/prerm"

# Fill in templated fields
sed -i "s|@@VERSION@@|$VERSION|g"               "$STAGING/DEBIAN/control"
sed -i "s|@@ARCH@@|$ARCH|g"                     "$STAGING/DEBIAN/control"
sed -i "s|@@INSTALLED_SIZE_KB@@|$INSTALLED_SIZE_KB|g" "$STAGING/DEBIAN/control"

chmod 0755 "$STAGING/DEBIAN/postinst" "$STAGING/DEBIAN/prerm"

# ── 4. Build the .deb ──
echo "  [4/4] dpkg-deb --build..."
# The package is named revoluzen-flow (Debian names cannot hold '_'), but the
# file is revoluzen_flow_<version>_amd64.deb: the name the README, the
# installer docs and the release workflow's install check all use.
DEB_FILE="$OUTPUT_DIR/revoluzen_flow_${VERSION}_${ARCH}.deb"
fakeroot dpkg-deb --build --root-owner-group "$STAGING" "$DEB_FILE"

# Optional GPG sign (uses REVOLUZEN_FLOW_GPG_KEY_ID env var)
if [[ -n "${REVOLUZEN_FLOW_GPG_KEY_ID:-}" ]] && command -v dpkg-sig >/dev/null 2>&1; then
  echo "  Signing with GPG key $REVOLUZEN_FLOW_GPG_KEY_ID..."
  dpkg-sig --sign builder -k "$REVOLUZEN_FLOW_GPG_KEY_ID" "$DEB_FILE"
fi

echo
echo "  Done. Output: $DEB_FILE"
echo "  Install with: sudo apt install $DEB_FILE"
echo
