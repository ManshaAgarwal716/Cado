# Known limitations

- The initial alpha candidate targets Apple silicon and has been tested on the maintainer's Mac. Deployment targets, cross-device compatibility and clean-user installation status are reported in the release audit. Public Gatekeeper acceptance requires Developer ID signing and notarization.
- Groq is an external service with real quotas. Tasks can wait, fail, or require clarification. Cado retains checkpoints and bounded retries but cannot guarantee completion of arbitrary goals.
- Research verifies retrieved excerpts and selected consistency checks, while factual accuracy, relevance, recency and semantic interpretation require review. Search coverage and provider availability vary.
- Cado executes authorized project tests/builds with user permissions. It is not an OS sandbox. Project dependency setup, Node/npm and Git may require separate installation. Existing files without a clean Git baseline are protected from automatic overwrite; create a reviewed baseline or use a new project for the first alpha tasks.
- Accessibility and keyboard control cover supported scoped actions. UI changes, permissions, focus and uncertain outcomes can prevent verification. Voice language and device support vary.
- The managed browser uses temporary sessions and requires the optional Chromium runtime. Public web requests have residual network and side-effect risks. Sensitive account use is outside the safe alpha scope.
- The agent works while the backend is running. There is no configured background service after the app closes. Scheduled work queues on the next appropriate launch.
- Task history and exported documents are retained until explicitly removed. Current alpha data and previous developer data are separate.
- Public distribution, operational support, independent macOS acceptance and broad production quality are separate gates. See the V10 release report.
