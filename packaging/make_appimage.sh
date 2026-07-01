#!/usr/bin/env bash
# Build an AppImage from the installer-mode PyInstaller binary.
#
# Usage:
#   packaging/make_appimage.sh <version> [binary_path] [output_dir]
# Defaults:
#   binary_path = dist_installer/ShotSync
#   output_dir  = output
#
# Requires: wget (to fetch appimagetool if not present)
set -euo pipefail

VERSION="${1:-1.0.0}"
BINARY="${2:-dist_installer/ShotSync}"
OUTPUT_DIR="${3:-output}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ICONS_DIR="${SCRIPT_DIR}/icons"

if [ ! -f "$BINARY" ]; then
  echo "error: binary not found at $BINARY" >&2
  exit 1
fi

mkdir -p "$OUTPUT_DIR"

# --- Fetch appimagetool if not on PATH ---
APPIMAGETOOL="$(command -v appimagetool 2>/dev/null || true)"
if [ -z "$APPIMAGETOOL" ]; then
  APPIMAGETOOL="/tmp/appimagetool"
  if [ ! -x "$APPIMAGETOOL" ]; then
    echo "downloading appimagetool..."
    wget -q -O "$APPIMAGETOOL" \
      "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
    chmod +x "$APPIMAGETOOL"
  fi
fi

# --- Build AppDir structure ---
APPDIR="$(mktemp -d)/ShotSync.AppDir"
trap 'rm -rf "$(dirname "$APPDIR")"' EXIT

mkdir -p "$APPDIR/usr/bin"
mkdir -p "$APPDIR/usr/share/icons/hicolor/256x256/apps"

cp "$BINARY" "$APPDIR/usr/bin/ShotSync"
chmod +x "$APPDIR/usr/bin/ShotSync"

# Icon
if [ -f "$ICONS_DIR/icon.png" ]; then
  cp "$ICONS_DIR/icon.png" "$APPDIR/shotsync.png"
  cp "$ICONS_DIR/icon.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/shotsync.png"
fi

# Desktop entry
cat > "$APPDIR/shotsync.desktop" <<EOF
[Desktop Entry]
Name=ShotSync
Exec=ShotSync
Icon=shotsync
Type=Application
Categories=Utility;Photography;
Comment=Photo transfer companion
EOF

# AppRun entry point
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/bash
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/ShotSync" "$@"
EOF
chmod +x "$APPDIR/AppRun"

# --- Build the AppImage ---
ARCH=x86_64 "$APPIMAGETOOL" --no-appstream "$APPDIR" \
  "$OUTPUT_DIR/ShotSync-${VERSION}-x86_64.AppImage"

echo "created $OUTPUT_DIR/ShotSync-${VERSION}-x86_64.AppImage"
