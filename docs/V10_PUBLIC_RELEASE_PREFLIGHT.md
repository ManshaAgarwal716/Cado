# Cado v0.10.0 Alpha — public distribution preflight

January 1, 2027 · Apple silicon (arm64) · declared minimum macOS 13.5 · build 18

**Release decision: verified local build. Public community alpha authorized by the owner, with ad-hoc signing and unnotarized-install limitations.**

## Local verification

The actual repository and final archive were available on the maintainer's Mac. Validation did not use the development server. The archive was expanded into an isolated temporary directory and its bundled CPython, FastAPI, and compiled frontend were exercised with an empty profile and no model credential.

| Check | Result |
| --- | --- |
| ZIP integrity, duplicate entry check, SHA-256 | Passed |
| Apple silicon native executable and declared minimum OS | Passed; arm64, macOS 13.5 |
| Private database, environment and credential filenames | No matches |
| Credential-pattern scan | No Groq, OpenAI, AWS access key or complete private-key PEM matches. A literal private-key header marker in the bundled Playwright Node binary had no matching PEM payload. |
| Developer checkout path | No occurrences in the corrected build 18 archive |
| Full nested/outer signature verification | Passed, local ad-hoc signature |
| Isolated packaged runtime and frontend | Passed; fresh profile, clear missing-key state, unauthenticated API rejected, authenticated API started, emergency stop prevented dispatch, backend exited cleanly |
| Relocated Python build metadata | Passed; bundled library install name is `@rpath/libpython3.13.dylib`; library and include paths resolve relative to the extracted runtime |
| Gatekeeper assessment | Rejected, exit 3 |
| Stapled notarization ticket | Validation failed, exit 65 |
| Developer ID Application signing identity | Unavailable on the build Mac |
| Independent device or separate user acceptance | Outstanding |
| Installed native launch | Passed; the locally certificate-signed build 18 launched, connected to its bundled backend, and displayed the floating companion ready for input |
| Local signed upgrade and data retention | Passed; build 17 to 18, same designated requirement and application path, different code hash/PID, both macOS grants retained, prior 17 task records and SQLite integrity preserved |

The prior standalone build 17 live acceptance is detailed in [V10 standalone live report](V10_STANDALONE_LIVE_REPORT.md). Build 18 changes packaging and documentation; the live agent, native controls, voice and UI source are the same. The full build 17 regression suite passed 175 backend and 34 frontend tests. Build 18 production build, packaging, fresh bundled runtime and archive checks passed.

## Packaging correction

Build 17's portable Python had successfully started independently, but a scan found the build-host checkout prefix in the Python dylib's own install identifier and in CPython extension-build metadata. The packaging script now changes the copied dylib's identifier to a relocatable `@rpath` value and resolves the sysconfig installation prefix relative to the bundle. It performs this before signing, and explicitly verifies imported runtime dependencies and relocated library/include paths. The corrected bundle was scanned and started from a fresh path, and no checkout-prefix marker remained.

## Release configuration

- Planned tag `v0.10.0-alpha.1`
- Title `Cado v0.10.0 Alpha`
- Pre-release enabled; publish only after the maintainer's approval
- Assets `Cado-0.10.0-alpha.1-macos-arm64.zip` and `Cado-0.10.0-alpha.1-macos-arm64.zip.sha256`
- Local release description in [GITHUB_RELEASE_DRAFT.md](GITHUB_RELEASE_DRAFT.md)
- Repository: [ManshaAgarwal716/Cado](https://github.com/ManshaAgarwal716/Cado). The maintainer chose an MIT-licensed public pre-release without purchasing an Apple Developer membership.

## Public-alpha conditions and future distribution work

1. Publish only the audited source and release assets. The owner selected the MIT license and confirmed the public repository.
2. The free community alpha is ad-hoc signed. Developer ID signing with hardened runtime and notarization are optional future distribution improvements requiring the owner’s authorization. No enrollment or purchase was initiated.
3. Follow [Installation](../INSTALLATION.md) for the community alpha and [signing and publication](SIGNING_AND_PUBLICATION.md) if a future Developer ID build is desired.
4. Run clean, quarantined-download install and core workflow checks on an independent target Mac or clean user environment. Verify that user-granted Accessibility, voice and first-use setup work for that installed identity. Do not advise disabling macOS security.
5. Keep the release labeled as an unnotarized pre-release and attach the verified ZIP and checksum. Do not claim Gatekeeper acceptance or broad production readiness.

At the time of this preflight, no source commit, push, release upload, notarization submission or publication had occurred. The raw preflight evidence remains in the local repository's `backend/workspace/release-validation/v10-public-preflight-build18/` directory and is intentionally excluded from public distribution.
