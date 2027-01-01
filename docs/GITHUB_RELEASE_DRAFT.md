# Cado v0.10.0 Alpha

**Apple silicon (ARM64) · macOS 13.5+ · Public alpha · MIT**

Meet Cado, a friendly avocado-themed AI desktop companion that helps you work through real goals. The standalone app includes its Python backend and a polished React workspace, plus a floating companion for quick typed or spoken commands.

## Get Cado

- `Cado-0.10.0-alpha.1-macos-arm64.zip`
- `Cado-0.10.0-alpha.1-macos-arm64.zip.sha256`

**Release tag:** `v0.10.0-alpha.1` · **Build:** 18 · **Pre-release:** yes

1. Download both files and verify them with `shasum -a 256 -c Cado-0.10.0-alpha.1-macos-arm64.zip.sha256`.
2. Extract the ZIP and move `Cado.app` into Applications.
3. Open Cado and connect your own Groq API key in the secure onboarding prompt. Local research can use Docker Desktop to start the included SearXNG configuration. Native voice and Mac control require optional system permissions.

**Important:** This community alpha is ad-hoc signed, unnotarized, and its downloaded-install compatibility has not been independently verified. macOS may reject the app. Apple's supported per-app exception may be available after you verify the archive and decide you trust it; see [Installation](https://github.com/ManshaAgarwal716/Cado/blob/main/INSTALLATION.md#macos-security-warning). Never disable Gatekeeper or other system-wide protections. You can also build from reviewed source.

## What's included

- Groq-powered chat, voice input/output, planning and structured agent decisions.
- Floating desktop companion and a full task workspace.
- Live public research and cited Markdown reports with uncertainty labels.
- Authorized project inspection, reviewed changes, bounded tests and evidence.
- Scoped Mac keyboard commands, persistent tasks, memory, and emergency stop.
- Bundled portable Python runtime, React frontend and installation documentation.

## Verified locally

The release preparation included 175 passing backend tests, 34 passing frontend tests, production frontend and native packaging, live research and project workflows, plus actual installed keyboard and voice tests. Build 18's distribution checks confirmed strict ad-hoc signatures, portable runtime startup, and archive integrity. Results apply to the tested Apple silicon Mac. See the [validation reports](https://github.com/ManshaAgarwal716/Cado/blob/main/docs/V10_STANDALONE_LIVE_REPORT.md).

## Known limitations

- Apple silicon only; independent clean-device installation and Developer ID notarization remain outstanding.
- Groq requires your own API key and has usage limits. The app stores task checkpoints and can pause or need review. Actual service performance varies.
- Research evidence matches exact retrieved excerpts, but its interpretation still requires human review.
- Mac automation is limited to supported apps and focused windows. Project tests execute trusted code under your user permissions. Work continues only while the app/backend is running.

Review [Security](https://github.com/ManshaAgarwal716/Cado/blob/main/SECURITY.md), [Privacy](https://github.com/ManshaAgarwal716/Cado/blob/main/PRIVACY.md), and [Known limitations](https://github.com/ManshaAgarwal716/Cado/blob/main/KNOWN_LIMITATIONS.md). Report issues using minimal sanitized test data and the [alpha checklist](https://github.com/ManshaAgarwal716/Cado/blob/main/ALPHA_TESTING_GUIDE.md).

Thank you for trying Cado! 🥑
