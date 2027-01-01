#!/bin/bash
# Install a locally signed copy of the standalone distribution on this Mac.
# The downloadable ZIP remains unchanged; local signing is not notarization.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ARCHIVE="${1:-$ROOT/desktop/release/Cado-0.10.0-alpha.1-macos-arm64.zip}"
DEST="$HOME/Applications/Cado Alpha.app"
SIGNING="$HOME/Library/Application Support/Cado/Signing"
KEYCHAIN="$SIGNING/cado-signing.keychain-db"
IDENTITY=$(cat "$ROOT/desktop/.signing-identity")
[[ "$IDENTITY" =~ ^[A-Fa-f0-9]{40}$ && "$(cat "$SIGNING/certificate-fingerprint")" == "$IDENTITY" ]]
[[ -f "$KEYCHAIN" && -f "$SIGNING/keychain-password" ]]
(cd "$(dirname "$ARCHIVE")" && shasum -a 256 -c "$(basename "$ARCHIVE").sha256")
STAGE=$(mktemp -d /private/tmp/cado-local-alpha.XXXXXXXX)
UNLOCKED=0
trap 'if [[ "$UNLOCKED" == 1 ]]; then security lock-keychain "$KEYCHAIN" >/dev/null 2>&1 || true; fi; rm -rf "$STAGE"' EXIT
/usr/bin/ditto -x -k "$ARCHIVE" "$STAGE"
APP="$STAGE/Cado-0.10.0-alpha.1-macos-arm64/Cado.app"
[[ $(/usr/bin/plutil -extract CFBundleIdentifier raw -o - "$APP/Contents/Info.plist") == app.cado.desktop.alpha ]]
/usr/bin/codesign --verify --deep --strict "$APP"
/usr/bin/security unlock-keychain -p "$(cat "$SIGNING/keychain-password")" "$KEYCHAIN"
UNLOCKED=1
REQUIREMENT="designated => identifier \"app.cado.desktop.alpha\" and certificate leaf = H\"$IDENTITY\""
# Nested code is already signed in the verified distribution. Change only the
# outer application's signature to preserve a stable TCC designated requirement.
/usr/bin/codesign --force --timestamp=none --keychain "$KEYCHAIN" --sign "$IDENTITY" --identifier app.cado.desktop.alpha --requirements "=$REQUIREMENT" "$APP"
/usr/bin/codesign --verify --deep --strict "$APP"
mkdir -p "$HOME/Applications"
if [[ -e "$DEST" ]]; then
  [[ $(/usr/bin/plutil -extract CFBundleIdentifier raw -o - "$DEST/Contents/Info.plist") == app.cado.desktop.alpha ]] || { echo 'Existing destination is another application; no changes made.' >&2; exit 1; }
  CURRENT_BUILD=$(/usr/bin/plutil -extract CFBundleVersion raw -o - "$DEST/Contents/Info.plist")
  NEW_BUILD=$(/usr/bin/plutil -extract CFBundleVersion raw -o - "$APP/Contents/Info.plist")
  [[ "$CURRENT_BUILD" =~ ^[1-9][0-9]{0,5}$ && "$NEW_BUILD" =~ ^[1-9][0-9]{0,5}$ && "$NEW_BUILD" -ge "$CURRENT_BUILD" ]] || { echo 'The selected archive would downgrade the installed app. No changes made.' >&2; exit 1; }
  if /usr/bin/pgrep -fx "$DEST/Contents/MacOS/Cado" >/dev/null; then echo 'Quit Cado Alpha before upgrading.' >&2; exit 1; fi
  BACKUP_DIR="$HOME/Library/Application Support/Cado Alpha/previous-builds"
  mkdir -p "$BACKUP_DIR"
  BACKUP="$BACKUP_DIR/Cado-Alpha-$(date +%Y%m%d-%H%M%S).backup"
  mv "$DEST" "$BACKUP"
fi
if ! /usr/bin/ditto --norsrc --noextattr "$APP" "$DEST" || ! /usr/bin/codesign --verify --deep --strict "$DEST"; then
  if [[ -n "${BACKUP:-}" ]]; then mv "$DEST" "$STAGE/failed-install.app" 2>/dev/null || true; mv "$BACKUP" "$DEST"; fi
  exit 1
fi
printf 'Installed locally signed Cado Alpha: %s\n' "$DEST"
