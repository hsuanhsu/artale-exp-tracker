#!/bin/zsh
# Build and sign "Artale EXP Tracker.app" with the stable local signing identity,
# so macOS keeps Screen Recording / Accessibility permissions across rebuilds.
set -e
cd "$(dirname "$0")"
IDENTITY="Artale Tracker Local Signing"
APP="dist/Artale EXP Tracker.app"

# Finder/Spotlight can briefly hold files in dist/, so retry the cleanup once
rm -rf build dist 2>/dev/null || { sleep 2; rm -rf build dist; }
.venv/bin/pyinstaller --noconfirm artale_tracker.spec
codesign --force --deep --sign "$IDENTITY" --identifier com.artale.exptracker "$APP"
codesign -v --deep "$APP"
echo "Built: $APP"
echo "Install: rm -rf \"/Applications/Artale EXP Tracker.app\" && cp -R \"$APP\" /Applications/"
