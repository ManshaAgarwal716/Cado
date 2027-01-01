#!/bin/bash
# Build a separate, relocatable Apple Silicon alpha. Never replaces the dev app.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CACHE="$ROOT/desktop/release-cache"
OUTPUT="${CADO_ALPHA_OUTPUT_DIR:-$ROOT/desktop/release}"
VERSION="0.10.0-alpha.1"
BUILD_NUMBER="${CADO_ALPHA_BUILD_NUMBER:-18}"
[[ "$BUILD_NUMBER" =~ ^[1-9][0-9]{0,5}$ ]] || { echo 'Invalid alpha build number.' >&2; exit 1; }
IDENTITY="${CADO_ALPHA_SIGN_IDENTITY:--}"
mkdir -p "$CACHE" "$OUTPUT"
command -v uv >/dev/null || { echo 'Install uv on the build Mac.' >&2; exit 1; }
[[ $(uname -m) == arm64 ]] || { echo 'This release target is Apple silicon only.' >&2; exit 1; }
if [[ "$IDENTITY" != '-' ]]; then
  security find-identity -v -p codesigning | grep -F "$IDENTITY" | grep -q 'Developer ID Application:' || { echo 'Set CADO_ALPHA_SIGN_IDENTITY to an available Developer ID Application certificate fingerprint.' >&2; exit 1; }
fi
uv --no-config python install 3.13.15 --no-bin --install-dir "$CACHE/python" --cache-dir "$CACHE/uv"
PYTHON_ROOT="$CACHE/python/cpython-3.13.15-macos-aarch64-none"
[[ -x "$PYTHON_ROOT/bin/python3.13" ]] || { echo 'Pinned Python runtime missing.' >&2; exit 1; }
(cd "$ROOT/frontend" && npm run build)
STAGE=$(mktemp -d /private/tmp/cado-alpha-package.XXXXXXXX)
trap 'rm -rf "$STAGE"' EXIT
APP="$STAGE/Cado.app"
RES="$APP/Contents/Resources"
mkdir -p "$APP/Contents/MacOS" "$RES/app/backend" "$RES/app/frontend" "$RES/app/search/searxng" "$RES/app/search/engines" "$RES/licenses"
# Copy only explicitly selected runtime/source assets; never copy a checkout,
# developer credentials, databases, workspace, browser profile, or task evidence.
ditto --norsrc --noextattr "$PYTHON_ROOT" "$RES/runtime"
uv --no-config pip install --python "$RES/runtime/bin/python3.13" --target "$RES/runtime/lib/python3.13/site-packages" --require-hashes --only-binary :all: --cache-dir "$CACHE/uv" -r "$ROOT/backend/requirements-alpha.lock"
# uv relocates linking metadata to its installation cache. Make the copied
# runtime's library identity and extension-build configuration relocatable
# before signing, so the distribution never exposes the maintainer's checkout.
/usr/bin/install_name_tool -id '@rpath/libpython3.13.dylib' "$RES/runtime/lib/libpython3.13.dylib"
"$RES/runtime/bin/python3.13" -B -I - "$PYTHON_ROOT" "$RES/runtime" <<'PY'
from pathlib import Path
import sys

source_prefix, runtime = sys.argv[1:]
config_file = Path(runtime) / 'lib/python3.13/_sysconfigdata__darwin_darwin.py'
content = config_file.read_text()
marker = '__CADO_RELOCATABLE_PYTHON_PREFIX__'
if source_prefix in content:
    content = content.replace(source_prefix, marker)
    content += f'''\n# Resolve linking metadata relative to this packaged runtime.\nimport os as _os\n_cado_prefix = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))\nfor _key, _value in build_time_vars.items():\n    if isinstance(_value, str):\n        build_time_vars[_key] = _value.replace({marker!r}, _cado_prefix)\n'''
    config_file.write_text(content)
PY
mkdir -p "$RES/app/backend/app"
find "$ROOT/backend/app" -maxdepth 1 -name '*.py' -type f -exec cp {} "$RES/app/backend/app/" \;
ditto --norsrc --noextattr "$ROOT/frontend/dist" "$RES/app/frontend/dist"
cp "$ROOT/search/compose.yaml" "$ROOT/search/start.sh" "$ROOT/search/health.sh" "$RES/app/search/"
cp "$ROOT/search/searxng/settings.yml" "$RES/app/search/searxng/"
cp "$ROOT/search/engines/"*.py "$RES/app/search/engines/"
cp "$ROOT/backend/requirements-alpha.lock" "$RES/licenses/python-requirements.lock"
cp "$ROOT/frontend/package-lock.json" "$RES/licenses/frontend-package-lock.json"
# Remove build caches and launch scripts with build-machine shebangs. The app
# uses the bundled interpreter with -m for its CLI entry points.
find "$RES/runtime" -type d -name __pycache__ -prune -exec rm -rf {} +
find "$RES/runtime" -name '*.pyc' -type f -delete
for name in pip pip3 pip3.13 idle3 idle3.13 pydoc3 pydoc3.13 python3-config python3.13-config; do rm -f "$RES/runtime/bin/$name"; done
rm -rf "$RES/runtime/lib/python3.13/site-packages/bin"
# Include dependency license files and installed-distribution inventory.
"$RES/runtime/bin/python3.13" -I - "$RES" "$ROOT/frontend/node_modules" <<'PY'
import importlib.metadata as m, json, pathlib, shutil, sys
res=pathlib.Path(sys.argv[1]); node=pathlib.Path(sys.argv[2]); licenses=res/'licenses'
items=[]
for dist in m.distributions():
    name=dist.metadata.get('Name','unknown'); items.append({'name':name,'version':dist.version,'license':dist.metadata.get('License-Expression') or dist.metadata.get('License') or 'See distributed metadata'})
(licenses/'python-distributions.json').write_text(json.dumps(sorted(items,key=lambda x:x['name']),indent=2)+'\n')
lock=json.loads((licenses/'frontend-package-lock.json').read_text())
for location,info in lock.get('packages',{}).items():
    if not location.startswith('node_modules/') or info.get('dev'): continue
    directory=node.parent/location
    for file in directory.glob('*'):
        if file.is_file() and file.name.lower().startswith(('license','licence','notice','copying')):
            target=licenses/'javascript'/location.removeprefix('node_modules/')
            target.mkdir(parents=True,exist_ok=True); shutil.copyfile(file,target/file.name)
PY
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>app.cado.desktop.alpha</string>
<key>CFBundleName</key><string>Cado</string><key>CFBundleDisplayName</key><string>Cado Alpha</string>
<key>CFBundleVersion</key><string>12</string><key>CFBundleShortVersionString</key><string>0.10.0</string>
<key>CFBundleExecutable</key><string>Cado</string><key>CFBundleIconFile</key><string>Cado.png</string>
<key>CFBundlePackageType</key><string>APPL</string><key>LSMinimumSystemVersion</key><string>13.0</string>
<key>NSHighResolutionCapable</key><true/><key>CadoDistribution</key><true/>
<key>NSMicrophoneUsageDescription</key><string>Microphone input is enabled only when you start voice input.</string>
<key>NSSpeechRecognitionUsageDescription</key><string>Speech is transcribed when you start voice input.</string>
</dict></plist>
PLIST
/usr/bin/plutil -replace CFBundleVersion -string "$BUILD_NUMBER" "$APP/Contents/Info.plist"
printf 'APPL????' > "$APP/Contents/PkgInfo"
"$RES/runtime/bin/python3.13" -I "$ROOT/desktop/make_icon.py" "$APP"
SDK=$(xcrun --show-sdk-path)
CLANG_MODULE_CACHE_PATH="$CACHE/swift-cache" swiftc -swift-version 5 -target arm64-apple-macosx13.0 -sdk "$SDK" "$ROOT/desktop/Cado.swift" "$ROOT/desktop/VoiceEngine.swift" "$ROOT/desktop/MacControl.swift" -o "$APP/Contents/MacOS/Cado" -framework AppKit -framework WebKit -framework UserNotifications -framework AVFoundation -framework Speech -framework ApplicationServices -framework CoreGraphics -framework Security
# Every nested Mach-O is signed individually, inner code first. The outer app
# seals the resources. Developer ID uses hardened runtime and secure timestamp.
sign_flags=(--force --sign "$IDENTITY")
if [[ "$IDENTITY" != '-' ]]; then sign_flags+=(--options runtime --timestamp); fi
# The staging app is newly generated. Remove only prohibited Finder/resource
# metadata copied from source/build files, not quarantine or system security.
xattr -r -d com.apple.FinderInfo "$APP" 2>/dev/null || true
xattr -r -d com.apple.ResourceFork "$APP" 2>/dev/null || true
printf '13.0\n' > "$STAGE/minimum-os.txt"
while IFS= read -r -d '' file; do
    if ! file -b "$file" | grep -q 'Mach-O'; then continue; fi
    xcrun vtool -show-build "$file" 2>/dev/null | awk '$1 == "minos" {print $2}' >> "$STAGE/minimum-os.txt" || true
    if [[ "$IDENTITY" != '-' && "$file" == */playwright/driver/node ]]; then
        codesign "${sign_flags[@]}" --entitlements "$ROOT/desktop/alpha-node.entitlements" "$file"
    else
        codesign "${sign_flags[@]}" "$file"
    fi
done < <(find "$RES/runtime" -type f \( -perm -111 -o -name '*.dylib' -o -name '*.so' \) -print0)
minimum_os=$("$RES/runtime/bin/python3.13" -B -I - "$STAGE/minimum-os.txt" <<'PY'
import pathlib, sys
versions = pathlib.Path(sys.argv[1]).read_text().splitlines()
print(max(versions, key=lambda value: tuple(map(int, value.split('.')))))
PY
)
/usr/bin/plutil -replace LSMinimumSystemVersion -string "$minimum_os" "$APP/Contents/Info.plist"
codesign "${sign_flags[@]}" "$APP"
codesign --verify --deep --strict --verbose=2 "$APP"
# Verify resources, private data exclusion, and relative runtime before archive.
"$RES/runtime/bin/python3.13" -B -I -c 'import fastapi, playwright, pytest, httpx, sys, sysconfig, pathlib; prefix = pathlib.Path(sys.prefix); assert pathlib.Path(sysconfig.get_config_var("LIBDIR")) == prefix / "lib"; assert pathlib.Path(sysconfig.get_config_var("INCLUDEPY")).is_relative_to(prefix); print("Bundled Python", sys.version.split()[0], "imports and relocated build metadata passed")'
DEST="$STAGE/Cado-$VERSION-macos-arm64"
mkdir -p "$DEST"
ditto --norsrc --noextattr "$APP" "$DEST/Cado.app"
codesign --verify --deep --strict "$DEST/Cado.app"
for doc in INSTALLATION QUICKSTART SECURITY PRIVACY TROUBLESHOOTING KNOWN_LIMITATIONS RELEASE_NOTES ALPHA_TESTING_GUIDE UNINSTALL; do
    if [[ -f "$ROOT/$doc.md" ]]; then cp "$ROOT/$doc.md" "$DEST/"; fi
done
if [[ -f "$ROOT/LICENSE" ]]; then cp "$ROOT/LICENSE" "$DEST/"; fi
mkdir -p "$DEST/docs"
cp "$ROOT/docs/PUBLIC_README.md" "$DEST/README.md"
for doc in ALPHA_LICENSE_STATUS SIGNING_AND_PUBLICATION GITHUB_RELEASE_DRAFT V10_RELEASE_REPORT V10_STANDALONE_LIVE_REPORT V10_PUBLIC_RELEASE_PREFLIGHT; do
    if [[ -f "$ROOT/docs/$doc.md" ]]; then cp "$ROOT/docs/$doc.md" "$DEST/docs/"; fi
done
printf 'Version: %s\nBuild: %s\nArchitecture: Apple silicon (arm64)\nMinimum declared macOS: %s\nSigning: %s\nNotarized: no\n' "$VERSION" "$BUILD_NUMBER" "$minimum_os" "$(if [[ "$IDENTITY" == '-' ]]; then echo 'local ad-hoc signature only'; else echo 'Developer ID'; fi)" > "$DEST/BUILD-STATUS.txt"
ZIP="$OUTPUT/Cado-$VERSION-macos-arm64.zip"
[[ ! -e "$ZIP" ]] || { echo "Existing archive preserved: $ZIP" >&2; exit 1; }
ditto -c -k --sequesterRsrc --keepParent "$DEST" "$ZIP"
(cd "$OUTPUT" && shasum -a 256 "$(basename "$ZIP")" > "$(basename "$ZIP").sha256")
printf 'Built %s\n' "$ZIP"
