# Signing, notarization and publication workflow

The first public community alpha uses the free ad-hoc signing workflow. Developer ID signing and notarization below are optional future improvements; the maintainer explicitly declined a paid membership for this release.

`desktop/package_alpha.sh` builds the Apple silicon alpha with a hash-pinned Python dependency set, pinned portable CPython, compiled frontend, resource allowlist, nested Mach-O signatures and SHA-256 archive checksum. It never replaces the existing developer installation. The alpha bundle ID is `app.cado.desktop.alpha`; keep it stable for future alpha updates. Build on an Apple silicon Mac with the documented tools (uv, Node/npm, Swift/Xcode command-line tools). The packaging workflow is separate from `desktop/build.sh`, which retains the personal developer identity.

## Candidate build

```sh
cd /path/to/cado
./desktop/package_alpha.sh
```

The default local ad-hoc signature is suitable for artifact verification on the build Mac. It is not a Developer ID signature or notarization. No changes to operating-system security are required for building or testing locally. When distributing the community alpha, state its ad-hoc signature and unnotarized status and link to the installation guide.

## Public signing (owner action)

1. Enroll or use your existing Apple Developer account if you choose to publish a broadly installable Mac application. Apple enrollment terms and any fee apply. Install a Developer ID Application certificate that you control through Apple's supported process. Do not share the private key or password with Cado.
2. Use `security find-identity -v -p codesigning` to identify the fingerprint of the Developer ID Application certificate, and supply that fingerprint to the build. Use a new release output directory or archive the local candidate before rebuilding; the script refuses to overwrite an existing ZIP.

```sh
CADO_ALPHA_SIGN_IDENTITY='<Developer ID Application fingerprint>' \
  CADO_ALPHA_OUTPUT_DIR="$PWD/desktop/release/developer-id" \
  ./desktop/package_alpha.sh
```

The script signs inner code individually, enables hardened runtime and timestamp for Developer ID, and gives the Playwright Node helper the JIT entitlement used by that runtime. It derives the declared minimum OS from the nested binaries. Review the resulting signatures and entitlement set on the actual distribution build.

3. Configure a notarytool Keychain profile using your authorized Apple credentials (use Apple's interactive prompts; never put passwords in terminal history or the repo). Only after your approval, submit a ZIP containing the Developer ID-signed application.

```sh
xcrun notarytool store-credentials CadoNotary
xcrun notarytool submit /path/to/signed-application.zip --keychain-profile CadoNotary --wait
```

4. If Apple accepts the submission, staple the actual signed app and verify it. Re-archive the stapled bundle and update the checksum and release manifest.

```sh
xcrun stapler staple /path/to/Cado.app
xcrun stapler validate /path/to/Cado.app
codesign --verify --deep --strict --verbose=2 /path/to/Cado.app
spctl --assess --type execute --verbose=2 /path/to/Cado.app
```

See [Apple's notarization guide](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution) and [Apple's Developer ID overview](https://developer.apple.com/developer-id/). Resolve any notarization rejection before re-submitting. Never disable Gatekeeper or SIP.

## Before publishing

- Review the Cado license and third-party obligations, and the security and privacy documentation.
- Perform the clean installation checklist on independent target systems with the notarized download. Test setup, provider health, permissions, research, developer workflow, recovery, emergency stop, quit and upgrade.
- Update the actual test report, release notes, signing status, checksum and supported macOS/architecture statements.
- Use `docs/GITHUB_RELEASE_DRAFT.md` as the proposed release description and attach the verified archive and checksum to a draft release only when authorized. This repository's uncommitted changes, private data and signing credentials must be excluded. Publish only with the owner's explicit approval.
