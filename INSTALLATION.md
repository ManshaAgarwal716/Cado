# Install Cado Alpha 0.10.0-alpha.1

## Release status and requirements

The candidate targets Apple silicon Macs (arm64). The native wrapper targets macOS 13 or later; the actual packaged dependency deployment target is macOS 13.5, which is the candidate’s declared minimum. Actual installation and startup observations are recorded in `docs/V10_RELEASE_REPORT.md`. Intel Macs, older macOS releases and other devices require separate builds and tests.

The public alpha ZIP has a valid local ad-hoc signature. It is not Developer ID-signed or notarized, and Gatekeeper rejected it during distribution assessment. Cado's source and binary are available for review and testing without a paid Apple Developer membership. Whether a downloaded build can be opened depends on your macOS policy. Independent downloaded-install testing remains outstanding.

The application includes Python, the FastAPI backend and the compiled frontend. You do not need Codex, Node, a source checkout or a separately running backend for normal launch. Internet access is needed for cloud AI and web research. For local web search, install [Docker Desktop](https://www.docker.com/products/docker-desktop/) if its licensing terms suit your use, or configure a supported local SearXNG endpoint. Docker may require its own installation authorization and account setup. Cado starts its local search service on launch where available. Model usage requires your own Groq API credential; provider usage limits and account billing settings apply.

## Installation

1. Download the [ZIP and checksum from the GitHub release](https://github.com/ManshaAgarwal716/Cado/releases/tag/v0.10.0-alpha.1). Verify with `shasum -a 256 -c Cado-0.10.0-alpha.1-macos-arm64.zip.sha256` in the folder containing both files.
2. Expand the archive and copy `Cado.app` to Applications (or your own Applications folder). Never replace a different Cado installation or manually copy its database. The bundle identifies as `app.cado.desktop.alpha`; the existing personal developer application remains separate.
3. Open Cado. Review the welcome and privacy explanations. Complete or skip the optional profile. In Connect AI, save your Groq API key using the native secure prompt and test the connection. Never paste a key into chat.
4. Enable Accessibility in Settings only if you want Mac control. Speech and microphone permissions are requested when voice is started. Notifications and folder access are optional. Use macOS System Settings to manage each permission.
5. Local search defaults to loopback port 8889 in the alpha. Check Settings → Integrations for startup status and run a test query. If Docker is unavailable, Cado explains the missing service; chat and other local workflows remain available when AI is connected.

The alpha stores its database, reports, cache, logs, and private credential file in `~/Library/Application Support/Cado Alpha`. App updates retain that directory. Keep a backup before updating. The release package contains no personal project, credentials, database, or search instance secrets.

## macOS security warning

The ad-hoc public alpha may show an unidentified-developer or unverified-notarization warning. Such warnings are a real security protection. Only proceed if you independently trust the release source, have verified the ZIP checksum, and accept the alpha's risk. You can also build from reviewed source.

If macOS offers the per-application exception, Apple documents these steps:

1. Try opening `Cado.app` normally, then open System Settings → Privacy & Security.
2. In the Security section, look for the message about Cado and choose **Open Anyway** (or **Open**, depending on your version), then follow the authentication and confirmation prompts. The option may appear for a limited time after the first launch attempt.

On some older versions, Finder's Control-click → Open also displays an individual confirmation. Current macOS versions may require Privacy & Security instead. Availability differs by system policy. If the option is unavailable or macOS reports malware, stop and do not attempt to defeat the protection. Never disable Gatekeeper, SIP, or other system-wide security protections. [Apple's official safe-opening instructions](https://support.apple.com/en-us/102445).

## Optional project and managed-browser tooling

For npm project work, install an appropriate Node/npm toolchain; for Git workflows, install Git or Apple's command-line tools. Only register projects you trust. The bundled Python supports bounded pytest checks; project-specific dependencies may require setup. Managed browser tasks require Playwright's Chromium runtime. If absent, install it explicitly using the bundled interpreter from Terminal (this downloads browser software into Cado's private data directory):

```sh
PLAYWRIGHT_BROWSERS_PATH="$HOME/Library/Application Support/Cado Alpha/browser" \
  /Applications/Cado.app/Contents/Resources/runtime/bin/python3.13 -m playwright install chromium
```

If Cado is under your own Applications folder, use its actual path. The Chromium download is optional. See [Quickstart](QUICKSTART.md), [Privacy](PRIVACY.md), [Security](SECURITY.md) and [Troubleshooting](TROUBLESHOOTING.md) before relying on automation.

For public-alpha managed browser tasks, explicitly opt in to the trusted public origins you want it to access. Quit Cado and create `~/Library/Application Support/Cado Alpha/browser-origins.txt`, with one exact HTTPS origin per line (for example `https://docs.python.org`). Relaunch Cado. The allowlist applies to the managed Chromium session, including subresource requests; a site can fail if it needs a different origin. Only allow public sites you trust. Direct research retrieval remains available without browser setup. This restriction reduces risk, but does not constitute an OS network sandbox.

## Local maintainer alpha upgrades

For a maintainer who has already configured a dedicated local Cado signing certificate, `./desktop/install_local_alpha.sh` installs the verified archive at `~/Applications/Cado Alpha.app`. The script retains the prior app and private data and refuses downgrades. Downloaders should use the ordinary installation instructions above. See [standalone live validation](docs/V10_STANDALONE_LIVE_REPORT.md) for the actual keyboard, voice, and upgrade results.
