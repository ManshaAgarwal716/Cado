#!/bin/zsh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/frontend"
npm run build
cd "$ROOT"
LAUNCH_LINK="$ROOT/desktop/build/Cado.app"
IDENTITY_FILE="$ROOT/desktop/.signing-identity"
CADO_PINNED_IDENTITY=""
if [[ -f "$IDENTITY_FILE" ]]; then
  CADO_PINNED_IDENTITY="$(cat "$IDENTITY_FILE")"
fi
CADO_SIGN_IDENTITY="${CADO_CODESIGN_IDENTITY:-${CADO_PINNED_IDENTITY:--}}"
if [[ -n "$CADO_PINNED_IDENTITY" && "$CADO_SIGN_IDENTITY" != "$CADO_PINNED_IDENTITY" ]]; then
  print -u2 -- 'A different local Cado signing identity is pinned. Do not change the Accessibility identity during development.'
  exit 1
fi
if [[ "$CADO_SIGN_IDENTITY" != '-' && ! "$CADO_SIGN_IDENTITY" =~ '^[A-Fa-f0-9]{40}$' ]]; then
  print -u2 -- 'Use a signing certificate fingerprint, or run desktop/setup_local_signing.sh --create after authorizing local signing.'
  exit 1
fi
# A synced Desktop can reattach Finder metadata to signed bundles. Keep the
# actual stable developer bundle in the local application support directory.
if [[ "$CADO_SIGN_IDENTITY" != '-' ]]; then
  project_id="$(print -rn -- "$ROOT" | shasum -a 256 | cut -c 1-16)"
  INSTALL_DIRECTORY="$HOME/Library/Application Support/Cado/Development/$project_id"
  DESTINATION="$INSTALL_DIRECTORY/Cado.app"
else
  INSTALL_DIRECTORY="$ROOT/desktop/build"
  DESTINATION="$LAUNCH_LINK"
fi
CADO_BUILD_SDK="${CADO_BUILD_SDK:-$(xcrun --show-sdk-path)}"
if [[ -d /Library/Developer/CommandLineTools/SDKs/MacOSX15.4.sdk ]]; then
  CADO_BUILD_SDK="${CADO_BUILD_SDK_OVERRIDE:-/Library/Developer/CommandLineTools/SDKs/MacOSX15.4.sdk}"
fi
FINGERPRINT_FILE="$ROOT/desktop/build/native-build.sha256"
ensure_launch_link() {
  if [[ "$DESTINATION" != "$LAUNCH_LINK" ]]; then
    mkdir -p "$ROOT/desktop/build"
    if [[ ! -L "$LAUNCH_LINK" || "$(readlink "$LAUNCH_LINK")" != "$DESTINATION" ]]; then
      rm -rf "$LAUNCH_LINK"
      ln -s "$DESTINATION" "$LAUNCH_LINK"
    fi
  fi
}
fingerprint="$({
  shasum -a 256 "$ROOT/desktop/Cado.swift" "$ROOT/desktop/VoiceEngine.swift" "$ROOT/desktop/MacControl.swift" "$ROOT/desktop/make_icon.py" "$ROOT/desktop/build.sh"
  swiftc --version
  print -r -- "$CADO_BUILD_SDK" "$CADO_SIGN_IDENTITY"
} | shasum -a 256 | cut -d ' ' -f 1)"
if [[ "${CADO_FORCE_NATIVE_REBUILD:-0}" != 1 && -x "$DESTINATION/Contents/MacOS/Cado" && -f "$FINGERPRINT_FILE" && "$(cat "$FINGERPRINT_FILE")" == "$fingerprint" ]]; then
  # Frontend and backend updates do not need a new native signing identity.
  if codesign --verify --deep --strict "$DESTINATION"; then
    ensure_launch_link
    printf 'Reusing unchanged native Cado.app at %s\n' "$DESTINATION"
    exit 0
  fi
fi
if [[ "$CADO_SIGN_IDENTITY" == '-' && "${CADO_ALLOW_ADHOC:-0}" != 1 ]]; then
  print -u2 -- 'A new native build requires a stable local signing identity. Run desktop/setup_local_signing.sh --create after authorizing it. CADO_ALLOW_ADHOC=1 is reserved for isolated tests.'
  exit 1
fi
STAGING="$(mktemp -d /private/tmp/cado-bundle.XXXXXXXX)"
ACTIVE_SIGNING_KEYCHAIN=""
INSTALL_STAGE=""
trap '[[ -z "$ACTIVE_SIGNING_KEYCHAIN" ]] || /usr/bin/security lock-keychain "$ACTIVE_SIGNING_KEYCHAIN" >/dev/null 2>&1 || true; rm -rf "$STAGING"; [[ -z "$INSTALL_STAGE" ]] || rm -rf "$INSTALL_STAGE"' EXIT
BUNDLE="$STAGING/Cado.app"
mkdir -p "$BUNDLE/Contents/MacOS"
build_number=1
if [[ -f "$DESTINATION/Contents/Info.plist" ]]; then
  previous_build="$(/usr/bin/plutil -extract CFBundleVersion raw -o - "$DESTINATION/Contents/Info.plist" 2>/dev/null || true)"
  if [[ "$previous_build" =~ '^[1-9][0-9]{0,5}$' ]]; then
    build_number=$((previous_build + 1))
  fi
fi
cat > "$BUNDLE/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>CFBundleIdentifier</key><string>app.cado.desktop</string><key>CFBundleName</key><string>Cado</string><key>CFBundleDisplayName</key><string>Cado</string><key>CFBundleVersion</key><string>1</string><key>CFBundleShortVersionString</key><string>0.6.0</string><key>CFBundleExecutable</key><string>Cado</string><key>CFBundleIconFile</key><string>Cado.png</string><key>CFBundlePackageType</key><string>APPL</string><key>LSMinimumSystemVersion</key><string>13.0</string><key>NSHighResolutionCapable</key><true/><key>NSMicrophoneUsageDescription</key><string>Cado uses the microphone only when you start voice input.</string><key>NSSpeechRecognitionUsageDescription</key><string>Cado transcribes speech only when you start voice input.</string></dict></plist>
PLIST
/usr/bin/plutil -replace CFBundleVersion -string "$build_number" "$BUNDLE/Contents/Info.plist"
/usr/bin/plutil -insert CadoProjectRoot -string "$ROOT" "$BUNDLE/Contents/Info.plist"
printf 'APPL????' > "$BUNDLE/Contents/PkgInfo"
"$ROOT/.venv/bin/python" "$ROOT/desktop/make_icon.py" "$BUNDLE"
mkdir -p /private/tmp/cado-swift-cache
CLANG_MODULE_CACHE_PATH=/private/tmp/cado-swift-cache swiftc -swift-version 5 -target arm64-apple-macosx13.0 -sdk "$CADO_BUILD_SDK" "$ROOT/desktop/Cado.swift" "$ROOT/desktop/VoiceEngine.swift" "$ROOT/desktop/MacControl.swift" -o "$BUNDLE/Contents/MacOS/Cado" -framework AppKit -framework WebKit -framework UserNotifications -framework AVFoundation -framework Speech -framework ApplicationServices -framework CoreGraphics -framework Security
if [[ "$CADO_SIGN_IDENTITY" == '-' ]]; then
  codesign --force --sign - "$BUNDLE"
else
  CADO_REQUIREMENT="designated => identifier \"app.cado.desktop\" and certificate leaf = H\"$CADO_SIGN_IDENTITY\""
  SIGNING_DIRECTORY="$HOME/Library/Application Support/Cado/Signing"
  sign_keychain_args=()
  if [[ -f "$SIGNING_DIRECTORY/certificate-fingerprint" && "$(cat "$SIGNING_DIRECTORY/certificate-fingerprint")" == "$CADO_SIGN_IDENTITY" ]]; then
    ACTIVE_SIGNING_KEYCHAIN="$SIGNING_DIRECTORY/cado-signing.keychain-db"
    if [[ ! -f "$ACTIVE_SIGNING_KEYCHAIN" || ! -f "$SIGNING_DIRECTORY/keychain-password" ]]; then
      print -u2 -- 'The dedicated Cado signing keychain or credential is missing. Preserve the existing application and recover the keychain.'
      exit 1
    fi
    /usr/bin/security unlock-keychain -p "$(cat "$SIGNING_DIRECTORY/keychain-password")" "$ACTIVE_SIGNING_KEYCHAIN"
    sign_keychain_args=(--keychain "$ACTIVE_SIGNING_KEYCHAIN")
  fi
  codesign --force --timestamp=none "${sign_keychain_args[@]}" --sign "$CADO_SIGN_IDENTITY" --identifier app.cado.desktop --requirements "=$CADO_REQUIREMENT" "$BUNDLE"
fi
codesign --verify --deep --strict "$BUNDLE"
mkdir -p "$INSTALL_DIRECTORY" "$ROOT/desktop/build"
INSTALL_STAGE="$(mktemp -d "$INSTALL_DIRECTORY/.cado-install.XXXXXXXX")"
ditto --norsrc --noextattr "$BUNDLE" "$INSTALL_STAGE/Cado.app"
codesign --verify --deep --strict "$INSTALL_STAGE/Cado.app"
if [[ -e "$DESTINATION" || -L "$DESTINATION" ]]; then
  mv "$DESTINATION" "$INSTALL_STAGE/previous.app"
fi
if ! mv "$INSTALL_STAGE/Cado.app" "$DESTINATION" || ! codesign --verify --deep --strict "$DESTINATION"; then
  rm -rf "$DESTINATION"
  if [[ -e "$INSTALL_STAGE/previous.app" || -L "$INSTALL_STAGE/previous.app" ]]; then
    if ! mv "$INSTALL_STAGE/previous.app" "$DESTINATION"; then
      print -u2 -- "Previous bundle preserved at $INSTALL_STAGE/previous.app"
      INSTALL_STAGE=""
    fi
  fi
  exit 1
fi
ensure_launch_link
printf '%s\n' "$fingerprint" > "$FINGERPRINT_FILE"
printf 'Built %s\n' "$DESTINATION"
