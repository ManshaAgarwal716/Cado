# Cado V10 release validation — 0.10.0-alpha.1

> Historical local acceptance report. The maintainer subsequently authorized a free, unnotarized public alpha; the current download policy is described in [Installation](../INSTALLATION.md) and [public preflight](V10_PUBLIC_RELEASE_PREFLIGHT.md).

December 31, 2026 · Apple silicon · macOS 13.5 minimum declared by packaged executable deployment targets · bundle build 12

## Release decision

The personal/macOS development workflow is ready for supervised daily use. A standalone alpha candidate is built, locally tested, and documented. It has a valid local ad-hoc signature, but Gatekeeper rejected the candidate for distribution. Independent-device and fresh-user validation of a Developer ID-signed, notarized build remains outstanding. Invited external testing, unrestricted public downloads, and a broad production release are therefore still gated.

| Gate | Result |
| --- | --- |
| Personal release | Passed on the maintainer's Mac, within documented limits |
| Private alpha | Candidate prepared; external installer and independent tester acceptance pending |
| Public downloadable alpha | Blocked by public signing/notarization and independent installation validation |
| Production release | Pending independent security review, compatibility testing, and operational maturity |

## Prioritized audit and fixes

| Priority | Finding and resolution |
| --- | --- |
| Critical distribution | The previous development app depended on the checkout. Added a separate reproducible app bundle with compiled frontend, portable CPython 3.13.15, hash-pinned backend dependencies, loopback authenticated backend, separate data directory, bundled search templates and coordinated startup/shutdown. |
| High execution scope | Git commands could discover a repository above the approved folder. Require a physical Git root within the approved project, reject execution-bearing configuration, and sanitize subprocess settings. Credential-shaped filenames are excluded case-insensitively, including descriptor-relative safe reads, symlink and hardlink checks. |
| High privacy and persistence | Validation errors no longer echo rejected input; authenticated local responses use defensive headers. New databases use owner-only permissions, migrations take a backup, and newer unsupported schemas are rejected. Packaged subprocess environment uses an allowlist. Stale macOS grants cannot appear as currently granted if the native bridge is unavailable. |
| High browser and project risk | Managed browser requires explicit public origin configuration in release mode, with optional Chromium setup and a bounded temporary session. Untrusted code and browser submissions remain consequential. Trusted projects still execute with the user's OS rights; see security limitations below. |
| High research integrity | User search count is now persisted and enforced at execution, repeated normalized queries are blocked, safe throttled-query replay remains possible, and factual claims require distinct retrieved URLs and matching excerpts. Numeric/topic consistency checks downgrade weak claims. Inference, uncertainty, conflicts, and semantic review status are explicit. |
| High dependencies | Updated frontend test dependencies after five advisories were reported. Final npm audit reports zero advisories. Added a locked, hash-verified Python release dependency set; pip-audit reported no known vulnerabilities across its 30 packages. |
| High user experience | Added a standalone welcome and secure provider path, explicit opt-in for notifications, accurate app version and provider/permission status, optional Docker and browser setup guidance, alpha install/uninstall instructions, and actual screenshots. Privacy disclosures distinguish local data from context shared with cloud AI. |
| Public gate | Prepared a Developer ID/hardened runtime signing and notarization workflow. No Developer ID Application certificate was available. No OS security settings were weakened. |

The architecture remains the existing shared agent engine, worker queue, model provider, tool registry, memory, approvals and evidence framework. Public-alpha packaging is separate from the personal developer build and its existing signing identity and data.

## Automated release validation

| Check | Actual result |
| --- | --- |
| Full backend suite | 168 passed, 7 opt-in live cases skipped in the default run; one existing Starlette deprecation warning |
| Full frontend suite | 33 passed |
| Production frontend TypeScript/Vite build | Passed |
| Native Swift bundle build | Passed; existing Swift concurrency warning in speech code |
| Strict nested macOS signature verification | Passed, final build 12 |
| npm vulnerability audit | Zero reported advisories |
| pip-audit of hash-pinned alpha requirements | 30 dependencies, zero known vulnerabilities |
| Git whitespace check | Passed |
| Approval, emergency stop, persistence, recovery, migration, file access, research validation and local acceptance scenarios | Included in passing backend suite; these are automated regression tests, including controlled fixtures |

The audits report known advisories at the time of execution; they do not establish absence of vulnerabilities.

## Live execution results

All live AI tests used real Groq responses, with `openai/gpt-oss-120b` configured. The existing reliability validation on December 31 independently exercised the Project Builder (actual failing then passing tests and receipt CLI output), Project Manager (repaired repository with original tests and unrelated draft preserved), and chat/planning. The V10 research and packaged runtime tests below add new actual release evidence. The standalone runtime repair uses the real provider, not a scripted decision fixture.

| Workflow | Actual result |
| --- | --- |
| Live Research Agent, V10 | Passed in 141.53 seconds. Exactly one fresh local SearXNG search, three real retrieved public pages, four matched exact citations, two source-supported/model-interpreted claims and one uncertain claim. No manual intervention or tool error. Retrieved section included the published `threading.Thread.join` anchor. Semantic accuracy requires review. |
| Packaged AI coding/project repair, V10 build 12 | Passed. Actual bundled runtime, real Groq health, initial `python -m pytest -q` exit 1, after repair exit 0; original acceptance test preserved. Earlier fixture lacked a Git baseline and the product refused unsafe overwrite; rerun supplied a controlled Git baseline. |
| Live Project Builder and Project Manager, prior same-day reliability run | Both passed with live model decisions. Fresh V10 packaged project repair also passed. Full standalone Project Builder from scratch was not separately repeated in the packaged UI. |
| Emergency stop, packaged runtime | Passed: a new queued task did not dispatch while stopped. Backend logged clean shutdown. |
| Personal floating companion, earlier live validations | Voice recognition, typed Mac control, Command-C/V and Escape, research and execution were exercised on the personal signed development identity. These grants and physical keyboard/voice tests do not establish the same results on the separate alpha identity. |

## Real-user installation and upgrade walkthrough

The production ZIP was expanded outside the source checkout into a temporary location. The native bundle started with a new, empty, isolated application data directory on the same Apple silicon Mac. This exercised an actual application window and native companion, rather than a development web server. The local archive was unquarantined; Gatekeeper rejected the distribution assessment. No security bypass was used.

| User journey | Observed result |
| --- | --- |
| Open app with no developer checkout or separately running development backend | Passed; relocated bundled Python and native loopback backend started. |
| First launch, onboarding, optional profile | Passed; actual welcome screen and profile step observed, onboarding completed. |
| Missing API key and key setup | Clear missing-key state and native secure credential prompt observed. A test-only credential was provisioned securely outside the UI, then the real UI connection check succeeded; manual typing of a real key into the prompt was not exercised. |
| Normal chat | Passed through actual native interface; asked for 19 × 31 and received and persisted `589` from live Groq. |
| Automatic local search | Passed on the test Mac with Docker available; local health HTTP 200 and actual public search returned 29 results on the separate alpha port. Missing-Docker behavior has automated coverage and documentation; not physically tested on a Mac without Docker. |
| Upgrade | Passed from build 10 to 12 using the same alpha data directory; prior conversation preserved and SQLite integrity `ok`. Stable alpha bundle ID retained. |
| Approved native action | Passed in build 12 through the actual UI. Entered “Open TextEdit,” reviewed the application scope, clicked Allow and run, and the persisted task recorded completion with a verified running TextEdit process. |
| Permissions | New alpha identity honestly reported Accessibility and event posting unavailable. Fresh-alpha microphone, clipboard and Escape were not physically tested because this isolated identity lacked its own grants. Personal identity's earlier live tests remain valid for that identity. |
| Evidence and runtime recovery | V10 real research/evidence and standalone live repair passed. Task restart, approval and persistence regressions passed. |
| Quit | Isolated native process stopped and backend shutdown marker verified; isolated test credential removed. |
| Database and local data | Empty first-run profile/tasks confirmed; unauthenticated API returned 401; database integrity checked before and after upgrade. |
| Independent Mac, separate macOS user, quarantined download, signed/notarized installer | Not verified. Uninstall guide prepared; actual deletion of personal data was not tested. |

Screenshots in the accompanying release archive are from the real test UI and contain only controlled test data: welcome, provider setup, live chat, and final Home after upgrade.

## Remaining limitations and security risks

- Cado has application-level scope and approval checks. Trusted project code, tests, dependencies, and approved operations can execute with user privileges. Filesystem concurrency, untrusted code execution and OS-level isolation require further independent review.
- Browser origin filtering and public DNS validation reduce risks. DNS rebinding, redirects and side-effecting web requests remain residual network risks. Sensitive account workflows are outside the safe alpha scope.
- Provider credential storage uses an owner-only local file, rather than a native Keychain integration. Redaction is best effort. Selected authorized project context can be sent to Groq; users must review sensitive content before granting access.
- Free-tier limits and external availability can delay or block execution. Search excerpts and heuristics cannot independently establish semantic truth. Users should review research and important deliverables.
- Local search depends on Docker or a configured supported SearXNG service; optional browser and project work can need additional tools. Background work runs only while the app/backend is running.
- Apple silicon is the only packaged architecture. Other Mac models, OS versions, permissions and clean-user environments require tests. Review the actual Developer ID signing and notarization output before any external installation.
- No independent penetration test, external support process, or broad production field validation has been completed. The original project has no selected distribution license; review third-party notices and choose the project's license before distribution.

## Get the candidate and prepare publication

The release archive is `Cado-0.10.0-alpha.1-macos-arm64.zip` with a SHA-256 file. It includes the local ad-hoc signed app, release guides, this report, and screenshots. Instructions are in `INSTALLATION.md`, `QUICKSTART.md` and `ALPHA_TESTING_GUIDE.md`. Open the existing personal Cado app for daily use; normal public installation requires the properly signed, notarized package. Never bypass macOS security.

From a source checkout, `./desktop/package_alpha.sh` builds a candidate. The build uses `backend/requirements-alpha.lock` and an explicit resource allowlist. `desktop/verify_alpha_runtime.py` exercises the isolated bundled backend. See `docs/SIGNING_AND_PUBLICATION.md` for the Developer ID signing, notarization, stapling and Gatekeeper check workflow. Developer ID credentials are the principal external release blocker; also perform independent-user/device acceptance and select the project license. The prepared GitHub description is in `docs/GITHUB_RELEASE_DRAFT.md`. The repository had no configured remote; no actual remote draft, commit, push, publication or deployment was made.

## Local evidence index

The following repository-relative evidence is retained locally for the maintainer. The raw databases, credential files, local paths and execution logs are intentionally excluded from the distribution archive.

- `backend/workspace/release-validation/v10-research-live/test_live_searxng_research0/evidence.json` and `workspace/reports/` within that test directory.
- `backend/workspace/release-validation/v10-packaged-runtime-recheck/packaged-runtime-report.json` and `packaged-coding-evidence.json`.
- `backend/workspace/release-validation/v10-clean-install/clean-install.json` and `upgrade.json`.
- `docs/RELIABILITY_VALIDATION.md` and `docs/MAC_LIVE_RELEASE_REPORT.md` record prior live flagship and personal companion tests separately.

All existing project work was preserved. No commit, push, or deployment was made.

## Follow-up: installed standalone alpha

The maintainer subsequently tested the separate local certificate-signed installation through build 17. See [standalone live Mac acceptance](V10_STANDALONE_LIVE_REPORT.md) for actual keyboard, voice, permission persistence, project workflows and further fixes. The build 12 observations above remain historical.

The [public release preflight](V10_PUBLIC_RELEASE_PREFLIGHT.md) records the final build 18 distribution checks and relocation fix. The local signed install retained its native permissions and all task history. Public Developer ID signing and notarization still require the maintainer's Apple credentials.
