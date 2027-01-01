# Cado V10 standalone app — live Mac acceptance

> Historical local acceptance report. The maintainer subsequently authorized a free, unnotarized public alpha; the current download policy is described in [Installation](../INSTALLATION.md) and [public preflight](V10_PUBLIC_RELEASE_PREFLIGHT.md).

January 1, 2027 · installed, certificate-signed local alpha · release build 17

## Result

Cado Alpha is installed in the user's Applications folder and runs its packaged Python backend, compiled interface and floating companion. It has its own stable application bundle ID, `app.cado.desktop.alpha`, and its own local data directory. The personal development app and its grant remain intact. The local app was signed with the existing Cado-only signing certificate; the downloadable candidate remains ad-hoc signed and is not notarized.

## Native Mac control

The first installed build detected both Accessibility and keyboard-event access as denied. macOS privacy logs proved the visible grant was still bound to an older temporary alpha's ad-hoc code hash. Replacing the visible entry did not clear that stale requirement. Only the alpha-specific Accessibility record was cleared through the supported macOS command, after which the user explicitly approved the actual installed app. No other permission was reset. After a normal relaunch, both checks reported granted. Microphone and speech recognition also reported granted.

| Action | Actual standalone test result |
| --- | --- |
| Permission detection | Passed; both denied and granted states observed and enforced |
| Open TextEdit | Passed; native operating-system running process verified |
| Focus TextEdit | Passed; foreground application verified |
| Type text | Passed; the packaged companion entered `Cado Alpha keyboard verification` into a new blank TextEdit document; its actual text matched |
| Command+C | Passed; selected only the test phrase, native clipboard change independently recorded |
| Command+V | Passed; Cado pasted into a different blank TextEdit document; exact text matched, establishing the clipboard round trip |
| Escape (typed goal) | Passed; a real TextEdit Find field was open and the Cado action dismissed it |
| Window targeting/focus | Passed for the frontmost focused window of the explicitly selected app; two independent new TextEdit documents were used. Arbitrary named-window selection and all application-specific controls are outside these verified tests |
| Voice-triggered keyboard action | Passed; locally synthesized speech was received by the actual microphone, transcript `Press escape` submitted unchanged, target TextEdit reviewed, native Escape dismissed Find; app and document independently verified |
| Permission persistence after restart | Passed after resolving the stale grant |
| Permission persistence after rebuild/upgrade | Passed from build 14 to 15: changed code hash and PID, identical certificate requirement, bundle ID and path; both native permission checks remained granted. All 11 prior completed task records retained; database integrity `ok` |
| Post-upgrade keyboard action | Passed; build 15 independently dismissed a newly opened Find field. Build 16 also retained both permissions, preserved 12 prior completed tasks, and independently opened Find with Command-F and dismissed it with Escape. Neither upgrade requested another macOS grant. |

Tests deliberately used newly created harmless documents; selection, creation of the separate paste target, and opening Find were controlled test setup. Cado itself performed typing, copying, pasting and Escape. The user approved overwriting the clipboard with the test phrase. The native speech test used a local spoken synthesis played through the Mac's audio output, recognized by the actual microphone; no synthetic transcript was injected. Speech can mis-transcribe phrases and the companion shows the transcript for review.

## Flagship workflows

Three goals were entered through the real floating companion and ran using real Groq model decisions (`openai/gpt-oss-120b`). Coding was run in explicitly authorized disposable projects and the reviewer approved the exact proposed edits and pytest checks. The companion defaults to reviewed coding scope, so this test included those approvals. Rate limits persisted checkpoints and automatically scheduled continuation.

| Workflow | Result |
| --- | --- |
| AI Project Builder | Passed. Created receipt calculator, CLI, tests and README. Bundled pytest returned exit 0 with two passing tests, including a subprocess CLI test. Independently ran the generated CLI with inputs 2, 5, 8 and observed 15. |
| AI Project Manager | Passed. Reproduced a real off-by-one bug with pytest exit 1, reviewed/applied only `calculator.py`, ran original pytest again with exit 0. The original test and README remained unchanged. |
| Research Agent | Passed on corrected build 14. Exactly one fresh real SearXNG query returned five usable search hits, three public documentation page/section retrievals and one saved cited report. Six exact excerpt matches; one source-supported and two uncertain claims. No manual intervention during the rerun. Source support remains AI interpretation and requires semantic review. |

The first research attempt saved a report but the explicit fresh search did not occur; the upgraded evidence verifier correctly rejects that historical task's completion, so it is not counted as a pass. The corrected run recovered from robots-policy refusals, a managed-browser origin restriction and a report validation error, then completed with recorded evidence. Its final model summary was unavailable due to provider capacity, and Cado reported a local evidence-based summary. No external submissions or production deployments were involved.

## Defects corrected

- Added `desktop/install_local_alpha.sh`: verifies archive checksum and nested signatures, reuses the dedicated local signing certificate while pinning the distinct alpha designated requirement, preserves the prior app/data on upgrades, and refuses downgrades. No new signing key or system trust change was made.
- Made alpha bundle build number and release output directory configurable in `desktop/package_alpha.sh` so separately generated builds can be tested without overwriting the previous archive.
- Fixed `backend/app/coding.py`: valid root-level pytest and configured discovery no longer require a `tests` directory. Pytest itself reports when no tests are found.
- Fixed `backend/app/search_provider.py`: native managed SearXNG now uses the configured endpoint function, including alpha port 8889. Previously the active-service code attempted to read an obsolete constant.
- `search_cache.py`, `tool_registry.py`, and `agent_engine.py` now force fresh search for explicit fresh-search goals and refuse verified completion without successful non-cached search evidence. Report validation in `research.py` downranks a source-supported claim when a named dotted call does not appear in the selected excerpts.
- Added specific regression coverage for actual root-level pytest discovery, managed alpha endpoint, and required fresh search evidence. A further voice-research attempt exposed repeated invalid tool selection at the search limit. Build 16 constrains the next decision to fetching an already discovered source when needed, omits unavailable tools from historical function context, and persists a bounded invalid-decision retry count across capacity waits. Regression tests cover the search-to-retrieval transition and the persisted limit.

## Automated verification

The build 16 suite passed 173 backend tests and 33 frontend tests. The final build 17 suite is recorded in the final verification section below. Production frontend build and native standalone packaging passed. The initial restricted test environment blocked local socket binding; the full suite was then rerun with permitted loopback access and passed. An existing Starlette deprecation warning and native speech concurrency warning remain. Both final packages passed strict signature verification before installation.

## User launch and limits

Open **Cado Alpha** in the user's Applications folder. The locally signed install retains the user's existing configured Groq credential privately; no key was printed or included in evidence. The app starts its own bundled backend and local search service where Docker is available. Approval prompts still apply to every sensitive action; the verified tests support selected-app and focused-window operations, not arbitrary privileged or unrestricted computer control.

A transient blank WebKit window occurred after the permission grant/restart; a normal quit and relaunch recovered it without loss of tasks or grants. After a long idle period, the companion displayed stale backend-unavailable status despite the workspace being connected; relaunch recovered the companion and retained tasks. Build 17 clears this transient error on the next successful backend poll, with regression coverage. Historical approval notifications may remain visible on Home even after actions are completed; the Task Center's active approval count is authoritative. No external-device installation, Developer ID notarization, or broad production readiness claim is made. Build 17 also rechecks a local budget deferral after an explicit user pause/resume, preserving actual provider cooldowns. No commit, push, purchase or deployment was performed.

## Evidence index

The maintainer's local repository retains controlled task evidence in `backend/workspace/release-validation/v10-standalone-live/`, including individual evidence packets, research report, project files, and `upgrade-permission-verification.json`. These raw local records are excluded from public distributions.

## Additional spoken research acceptance

The first broad spoken dictionary-research goal was recognized and queued, but the retrieved citations represented two sections of one page; the verifier correctly stopped it without a completed report. A narrower spoken retry named the Python tutorial data-structures page and the built-in types documentation. The unchanged recognized command completed with real Groq decisions, two fresh SearXNG searches, three actual retrieved pages/sections spanning two distinct official documentation pages, one saved report and eight matched citations. The task temporarily reached the configured local daily budget. With the user’s explicit approval the cap was raised from 180,000 to 210,000, the obsolete local-budget scheduling checkpoint was released after confirming no provider cooldown was active, and the same task finished from recorded evidence. The cap was restored to 180,000; at that moment 62 requests and 176,284 reported tokens had been used. The displayed dollar estimate is a list-price estimate, not evidence of actual charges. No Groq plan or billing settings changed. The voice research pass required this operator budget intervention and was not a zero-intervention run.

## Final build 17 verification

- Full backend suite: **175 passed**, 7 opt-in tests skipped; full frontend suite: **34 passed**. Production build, standalone native packaging and signature verification passed. The new resume regression proves that a resumed local-budget checkpoint is re-evaluated while a real provider rate-limit wake time is retained. The companion reconnection regression verifies that a transient error disappears once the backend responds.
- Installed build 17 launched with Accessibility and event posting both granted, stable certificate requirement, changed executable hash and process ID, all historical task records preserved, SQLite integrity `ok`, and no new permission prompt. A fresh approved Escape action independently dismissed the TextEdit Find field on build 17 itself.
- The voice research retry is completed and saved as `Python Dictionaries – Tutorial and Standard Types Overview`. The additional failed attempt remains honestly represented in task history. After the last smoke test, 16 tasks were marked complete and one was marked failed; the initial historical research completion is separately invalidated by the strengthened fresh-search evidence check. No active or approval-pending task remains.
- Final installed build is left running with the floating companion open. The original effective local token cap of 180,000 has been restored explicitly in Settings.
