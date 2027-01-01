#!/bin/zsh
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SIGNER_NAME='Cado Dedicated Local Development Signing'
IDENTITY_FILE="$ROOT/desktop/.signing-identity"
SIGNING_DIRECTORY="$HOME/Library/Application Support/Cado/Signing"
KEYCHAIN="$SIGNING_DIRECTORY/cado-signing.keychain-db"
CREDENTIAL="$SIGNING_DIRECTORY/keychain-password"
CERT_FINGERPRINT="$SIGNING_DIRECTORY/certificate-fingerprint"

if [[ "${1:-}" != '--create' ]]; then
  print -u2 -- 'Run with --create after authorizing a local Cado-only signing keychain and code-signing-only trust.'
  exit 2
fi
if [[ -f "$IDENTITY_FILE" && ! -f "$CERT_FINGERPRINT" && "${2:-}" != '--replace-previous' ]]; then
  print -u2 -- 'Another signing identity is pinned. Use --replace-previous only when its replacement has been authorized.'
  exit 1
fi

mkdir -p "$SIGNING_DIRECTORY"
chmod 700 "$SIGNING_DIRECTORY"
if [[ ! -f "$CREDENTIAL" ]]; then
  if [[ -f "$KEYCHAIN" ]]; then
    print -u2 -- 'The dedicated signing keychain exists, but its credential is missing. Preserve the keychain for recovery.'
    exit 1
  fi
  /usr/bin/openssl rand -hex 32 > "$CREDENTIAL"
  chmod 600 "$CREDENTIAL"
fi
keychain_password="$(cat "$CREDENTIAL")"
WORKDIR="$(mktemp -d /private/tmp/cado-signing.XXXXXXXX)"
trap '/usr/bin/security lock-keychain "$KEYCHAIN" >/dev/null 2>&1 || true; rm -rf "$WORKDIR"' EXIT
CERTIFICATE="$WORKDIR/cado-signing.pem"

if [[ ! -f "$KEYCHAIN" ]]; then
  # Keep the user search list and default keychain unchanged.
  original_keychains=()
  while IFS= read -r line; do
    item="$(print -r -- "$line" | sed -E 's/^[[:space:]]*"(.*)"$/\1/')"
    [[ -z "$item" ]] || original_keychains+=("$item")
  done < <(/usr/bin/security list-keychains -d user)
  /usr/bin/security create-keychain -p "$keychain_password" "$KEYCHAIN"
  if (( ${#original_keychains[@]} > 0 )); then
    /usr/bin/security list-keychains -d user -s "${original_keychains[@]}"
  fi
fi
/usr/bin/security unlock-keychain -p "$keychain_password" "$KEYCHAIN"
/usr/bin/security set-keychain-settings -lut 3600 "$KEYCHAIN"

if /usr/bin/security find-certificate -c "$SIGNER_NAME" -p "$KEYCHAIN" > "$CERTIFICATE" 2>/dev/null; then
  print -- 'Found the existing dedicated Cado certificate; reusing it.'
else
  # Self-signed, non-CA leaf with a single code-signing extended key usage.
  /usr/bin/openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 1825 \
    -subj "/CN=$SIGNER_NAME" \
    -addext 'basicConstraints=critical,CA:FALSE' \
    -addext 'keyUsage=critical,digitalSignature' \
    -addext 'extendedKeyUsage=critical,codeSigning' \
    -keyout "$WORKDIR/key.pem" -out "$CERTIFICATE" 2> "$WORKDIR/openssl.log"
  /usr/bin/openssl rsa -in "$WORKDIR/key.pem" -out "$WORKDIR/key.rsa.pem" 2> "$WORKDIR/rsa.log"
  /usr/bin/security import "$WORKDIR/key.rsa.pem" -k "$KEYCHAIN" -t priv -f openssl -x -T /usr/bin/codesign
  /usr/bin/security import "$CERTIFICATE" -k "$KEYCHAIN" -t cert
  # Only signing private keys in this dedicated keychain are affected.
  /usr/bin/security set-key-partition-list -S apple-tool:,apple: -s -t private -k "$keychain_password" "$KEYCHAIN" >/dev/null
fi

fingerprint="$(/usr/bin/openssl x509 -in "$CERTIFICATE" -noout -sha1 -fingerprint | cut -d '=' -f 2 | tr -d ':' | tr '[:lower:]' '[:upper:]')"
if [[ ! "$fingerprint" =~ '^[A-F0-9]{40}$' ]]; then
  print -u2 -- 'Could not identify the local certificate.'
  exit 1
fi

if ! /usr/bin/security find-identity -v -p codesigning "$KEYCHAIN" | grep -Fq "$fingerprint"; then
  # User-domain trust for the code-signing policy only; no system/admin trust.
  /usr/bin/security add-trusted-cert -r trustRoot -p codeSign -k "$KEYCHAIN" "$CERTIFICATE"
fi
if ! /usr/bin/security find-identity -v -p codesigning "$KEYCHAIN" | grep -Fq "$fingerprint"; then
  print -u2 -- 'The dedicated certificate or code-signing trust is unavailable. Do not recreate the keychain.'
  exit 1
fi

if [[ -f "$IDENTITY_FILE" && "$(cat "$IDENTITY_FILE")" != "$fingerprint" && "${2:-}" != '--replace-previous' ]]; then
  print -u2 -- 'A different signing identity is already pinned. Refusing to replace it automatically.'
  exit 1
fi
printf '%s\n' "$fingerprint" > "$CERT_FINGERPRINT"
printf '%s\n' "$fingerprint" > "$IDENTITY_FILE"
print -- 'Dedicated local Cado signing identity is available and pinned.'
