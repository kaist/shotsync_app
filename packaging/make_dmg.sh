#!/usr/bin/env bash
# Build a drag-to-Applications .dmg from the installer-mode .app bundle.
# The .dmg is the macOS counterpart of the Windows Inno Setup installer:
# the user opens it and drags ShotSync.app onto the Applications shortcut.
#
# Usage:
#   packaging/make_dmg.sh <version> [app_path] [output_dir]
# Defaults:
#   app_path   = dist_installer/ShotSync.app
#   output_dir = output
set -euo pipefail

VERSION="${1:-1.0.0}"
APP_PATH="${2:-dist_installer/ShotSync.app}"
OUTPUT_DIR="${3:-output}"
VOL_NAME="ShotSync"
DMG_PATH="${OUTPUT_DIR}/ShotSync-${VERSION}-installer-macos.dmg"

if [ ! -d "$APP_PATH" ]; then
  echo "error: app bundle not found at $APP_PATH" >&2
  exit 1
fi

mkdir -p "$OUTPUT_DIR"

STAGING="$(mktemp -d)"
trap 'rm -rf "$STAGING"' EXIT

cp -R "$APP_PATH" "$STAGING/ShotSync.app"
ln -s /Applications "$STAGING/Applications"

rm -f "$DMG_PATH"
hdiutil create \
  -volname "$VOL_NAME" \
  -srcfolder "$STAGING" \
  -fs HFS+ \
  -format UDZO \
  -ov \
  "$DMG_PATH"

echo "created $DMG_PATH"
