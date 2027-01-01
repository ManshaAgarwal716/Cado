<div align="center">
  <img src="docs/assets/cado-icon.png" alt="Cado avocado mascot" width="120" />
  <h1>Cado</h1>
  <p><strong>Your little AI companion for serious work.</strong></p>
  <p>A native macOS assistant that turns goals into reviewed, evidence-backed actions.</p>
  <p><a href="https://github.com/ManshaAgarwal716/Cado/releases/tag/v0.10.0-alpha.1">Download for macOS</a> · <a href="#run-from-source">Run from source</a> · <a href="CONTRIBUTING.md">Contribute</a></p>
  <p>Apple silicon · macOS 13.5+ · Public alpha · MIT</p>
</div>

![Cado's actual home workspace, showing chat, research, projects, tasks and the avocado mascot](docs/assets/workspace.png)

## What is Cado?

Cado is an open-source, avocado-themed personal AI desktop companion. Give it a goal through the full workspace or floating companion, review the permissions for that goal, and follow its progress, outputs and verification. It connects a native Swift interface, a React frontend and a Python agent backend with persistent local storage. It uses Groq for cloud AI reasoning and local SearXNG for public web research.

## Features

| Capability | What you can do |
| --- | --- |
| Chat and voice | Chat with Groq, speak commands, review transcriptions and hear replies. |
| Project Builder | Authorize a trusted project, review proposed edits, run supported checks and produce evidence. |
| Project Manager | Inspect code, reproduce a failing test, repair it and rerun the original checks. |
| Research Agent | Search public sources, retrieve pages and save reports with matched excerpts and explicit uncertainty. |
| Mac control | Open and focus supported applications, type into editable fields and send reviewed shortcuts, including copy, paste and Escape. |
| Personal workspace | Manage conversation history, reviewed memories, local documents, reminders and scheduled tasks while the app runs. |
| Safety and recovery | Use scoped approvals, persisted checkpoints, bounded model budgets, rate-limit recovery and the emergency stop. |

The agent uses application-level permission checks. It can run trusted project code with your macOS user privileges. Only authorize projects and data that you trust and are permitted to share with the configured AI provider.

## Screenshots

<table>
<tr><td align="center"><img src="docs/assets/companion.png" alt="Floating Cado companion" width="260" /><br/><strong>Floating companion</strong></td><td align="center"><img src="docs/assets/research-complete.png" alt="Completed voice-driven research task" width="260" /><br/><strong>Verified research result</strong></td></tr>
</table>

![Actual live chat test in Cado](docs/assets/chat.png)

## Download Cado for macOS

**Public alpha v0.10.0-alpha.1** — Apple silicon (ARM64), macOS 13.5 or later.

- [Download Cado for macOS](https://github.com/ManshaAgarwal716/Cado/releases/download/v0.10.0-alpha.1/Cado-0.10.0-alpha.1-macos-arm64.zip)
- [SHA-256 checksum](https://github.com/ManshaAgarwal716/Cado/releases/download/v0.10.0-alpha.1/Cado-0.10.0-alpha.1-macos-arm64.zip.sha256)

### Install

1. Download the ZIP and checksum from the GitHub release. In Terminal, enter the folder containing both files and verify the download.
   ```sh
   shasum -a 256 -c Cado-0.10.0-alpha.1-macos-arm64.zip.sha256
   ```
2. Extract the ZIP, then drag `Cado.app` into Applications.
3. Open Cado and complete or skip the optional profile. Connect your own Groq API key through the secure native prompt in onboarding or Settings → AI & providers.
4. Enable Accessibility only if you want Mac control. Microphone and speech permissions are requested when you start voice input.

**Signing status:** This is an ad-hoc-signed, unnotarized community alpha. macOS may refuse to open it. Apple documents an optional per-app exception for users who have independently verified the software and choose to accept the risk. See [Installation](INSTALLATION.md#macos-security-warning) and [Apple's security guidance](https://support.apple.com/en-us/102445). The exception may be unavailable on managed Macs. Never disable Gatekeeper or SIP globally. Build from reviewed source if you prefer.

The standalone app bundles its Python backend and frontend. Local web search needs Docker Desktop or a configured SearXNG service. AI requests require a Groq key and internet access. Optional managed browser and project-development capabilities can have additional prerequisites. [Installation guide](INSTALLATION.md) · [Quickstart](QUICKSTART.md) · [Uninstall](UNINSTALL.md)

## Technology stack

| Layer | Technology |
| --- | --- |
| Desktop | Swift, AppKit, WebKit, Speech and macOS Accessibility/Core Graphics APIs |
| Frontend | React 19, TypeScript, Vite, Lucide icons, original SVG mascot |
| Backend | Python 3.13, FastAPI, Pydantic, asyncio |
| Storage | SQLite, local report and cache files |
| Model | GroqCloud OpenAI-compatible API; GPT-OSS 120B and configurable Groq fallback |
| Research & browser | SearXNG, public HTTPS extraction, optional Playwright/Chromium |
| Tests & packaging | pytest, Vitest, Swift compiler, pinned portable CPython, macOS ZIP |

## Architecture

```mermaid
flowchart LR
    UI[React workspace and floating companion] -->|Loopback HTTP| API[FastAPI]
    Native[Swift AppKit shell] --> UI
    API --> Queue[Persistent agent queue]
    Queue --> Policy[Scoped approval and tool registry]
    Queue --> Groq[Groq model]
    Policy --> Search[SearXNG and public page retrieval]
    Policy --> Project[Authorized project checks and files]
    Policy -->|Reviewed native action| Native
    API --> DB[(SQLite and local workspace)]
    Queue --> DB
```

The Swift application starts the backend and renders the built frontend. The API owns the agent state, scoped tool requests and persistent evidence. Native macOS actions are executed by the app's own authorized process. A local session token protects the desktop loopback API. [Architecture and entry points](docs/ARCHITECTURE.md) · [Security model](SECURITY.md) · [Privacy](PRIVACY.md)

## Run from source

### Prerequisites

- Python 3.13 recommended (the distributed app bundles 3.13).
- Node.js **22.22.2+ within Node 22**, or **24.15+ within Node 24** (Node 24 recommended for the development test dependencies).
- Git. For the native app, macOS and Apple's command-line developer tools (`xcode-select --install` if missing). For distribution builds, install [uv](https://docs.astral.sh/uv/).
- A [Groq API key](https://console.groq.com/keys). Free-tier access is subject to provider quotas and terms. Cado itself requires no paid service.

```sh
git clone https://github.com/ManshaAgarwal716/Cado.git
cd Cado
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
cp -n backend/.env.example backend/.env
cd frontend
npm ci
cd ..
```

Edit the ignored `backend/.env` and set `GROQ_API_KEY` to your own key. The sample file contains empty placeholders. The default reasoning model is `openai/gpt-oss-120b`; `GROQ_FALLBACK_MODEL` defaults to `openai/gpt-oss-20b`. Configure your chosen model and usage limits in Settings or the environment. The backend keeps credentials out of the frontend. [Detailed API configuration](docs/GROQ_SETUP.md)

### Frontend and backend development

In one terminal at the repository root:

```sh
cd backend
../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

In another terminal at the repository root:

```sh
cd frontend
npm run dev
```

Open `http://127.0.0.1:5173`. Health check: `curl http://127.0.0.1:8000/health`. Keep these services bound to loopback; the development web UI does not provide native Mac controls or native speech.

### Native macOS development

For a fresh local ad-hoc developer build, use the explicit isolated-build option:

```sh
CADO_ALLOW_ADHOC=1 ./desktop/build.sh
open desktop/build/Cado.app
```

If you maintain a local signing identity, follow [Mac control and signing](docs/MAC_CONTROL.md) before rebuilding so permissions remain attached to the same identity. The optional managed browser can be installed with `.venv/bin/python -m playwright install chromium`. Start local search via Settings → Integrations or `./search/start.sh` after Docker is available. [Local search guide](docs/LOCAL_SEARCH.md)

### Tests and distribution build

```sh
# Build frontend before the connected backend UI tests.
(cd frontend && npm run build && npm test)
(cd backend && ../.venv/bin/python -m pytest -q)

# Apple silicon macOS with uv and Xcode command-line tools.
./desktop/package_alpha.sh
```

The fixture suite runs without a live AI key; live-provider tests are opt-in. The latest full local acceptance recorded 175 backend tests, 34 frontend tests, successful production builds, and real packaged chat, research, coding, voice and keyboard actions. See [standalone live validation](docs/V10_STANDALONE_LIVE_REPORT.md) and [distribution preflight](docs/V10_PUBLIC_RELEASE_PREFLIGHT.md) for evidence and caveats. Package output goes to `desktop/release/`; the build refuses to overwrite an existing archive.

## Known limitations

- This is an experimental alpha for Apple silicon. Independent-device installation testing and Apple notarization are outstanding. Intel Macs and older macOS versions are unsupported by this package.
- Model reasoning and public research depend on external services, free-tier quotas and connectivity. A task can pause, fail or require review. Exact excerpt matching does not guarantee factual truth.
- Native automation targets supported applications and their focused windows. Broad arbitrary GUI control, named-window selection and full accessibility of every application have not been established.
- Voice recognition varies by microphone, language and environment. Review the transcript before dispatching actions.
- Project checks execute trusted code with the user's privileges. Browser automation and local file changes have documented limits. Cado is not an OS sandbox. Work proceeds while the app/backend is running.

Read [Known limitations](KNOWN_LIMITATIONS.md), [Security](SECURITY.md), [Privacy](PRIVACY.md), and [Troubleshooting](TROUBLESHOOTING.md) before using automation for important work.

## Roadmap

- Broader independent Mac and OS compatibility testing.
- Improve cross-application focus and window targeting, permission diagnostics and accessibility testing.
- Improve research relevance, source diversity and recoverable decision handling.
- Expand opt-in project and productivity integrations with explicit scope and verification.
- Improve packaging, independent security review, and release support.

## Contribute

Contributions, bug reports and feedback are welcome. Start with the [contribution guide](CONTRIBUTING.md) and [alpha tester checklist](ALPHA_TESTING_GUIDE.md). Use controlled test data when reporting issues.

## License

Cado is available under the [MIT License](LICENSE). Third-party dependencies retain their respective licenses and notices. See [dependency and distribution licensing](docs/ALPHA_LICENSE_STATUS.md).
