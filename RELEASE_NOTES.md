# Cado 0.10.0-alpha.1 — public-alpha candidate

This release preparation introduces a Cado-specific standalone macOS application bundle with a private application data directory, bundled runtime, explicit installation and privacy documentation, and distribution signing workflow. Existing developer data and signing identity remain separate.

Reliability improvements enforce explicit search budgets, preserve useful retrieved evidence, and label unsupported numeric/topic details and model interpretations. Review the source excerpts when relying on research claims. Security hardening includes scoped Git operations, credential-path exclusions, local web security headers, and a separate release environment.

The existing companion, chat, memory, tool queue, task recovery, approvals, evidence, research, productivity, and scoped development/Mac controls are retained. Optional Docker and browser runtime setup is documented.

See [release validation](docs/V10_RELEASE_REPORT.md) for actual tests, known issues and signing/installation status. This is an alpha candidate and must not be described as a fully production-ready public release without satisfying the external gates.

Build 15 adds reliable managed-search endpoint handling, verified fresh-search completion, root-level pytest discovery, and a local maintainer upgrade workflow that preserves the alpha signing requirement. See [standalone live acceptance](docs/V10_STANDALONE_LIVE_REPORT.md).

Build 16 also bounds repeated invalid model decisions across capacity waits and moves to source retrieval when a search budget is exhausted. Both local signed upgrades preserved the Accessibility grant.

Build 17 fixes resuming a saved local-budget task after an approved cap change and clears a stale companion connection error after a successful backend refresh. The additional spoken research workflow completed with a real cited report and its original daily token cap restored.

Build 18 is a distribution-only improvement. It makes the bundled Python dynamic-library identity and extension-build metadata relocatable, eliminating the maintainer’s checkout path from the archive. The app retains its stable alpha bundle identity. See [public release preflight](docs/V10_PUBLIC_RELEASE_PREFLIGHT.md) for the final archive and signing verification.

The maintainer selected MIT licensing and a public unnotarized community alpha at tag `v0.10.0-alpha.1`. Independent installation and Developer ID notarization remain outstanding. See the [installation guide](INSTALLATION.md) for the actual signing status and Apple’s supported per-application opening procedure.
