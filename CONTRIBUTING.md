# Contributing to Cado

Thank you for helping improve Cado. The project is an early macOS alpha. Reliability, transparent verification, privacy and user control are the priorities.

## Set up your development environment

Follow [README](README.md#run-from-source) to install Python dependencies and frontend packages. Keep your own API key in the ignored backend `.env` file. Start the backend and frontend locally, and use a disposable workspace for testing agent actions.

## Work on a change

1. Fork the repository and create a focused feature or fix branch.
2. Inspect the existing feature and preserve its entry points and permissions. Add small, readable changes with targeted regression coverage.
3. Run the relevant tests. For a full check from the repository root:

   ```sh
   (cd frontend && npm ci && npm run build && npm test)
   (cd backend && ../.venv/bin/python -m pytest -q)
   git diff --check
   ```

4. Describe the behavior change, why it is needed, actual tests performed and any remaining limits. Include controlled screenshots for visible UI changes.
5. Open a pull request for review. Keep unrelated changes and generated artifacts out of your patch.

## Security and privacy

Read [SECURITY.md](SECURITY.md) and [PRIVACY.md](PRIVACY.md). Never commit API keys, credentials, private data, local logs or databases. Use fixture documents and repositories instead of personal information. Maintain scope and independent approval checks when changing tool execution. Avoid tests that perform external submissions or modify unrelated files.

Report suspected vulnerabilities privately through GitHub's security reporting if enabled, or contact the maintainer without disclosing secrets publicly. For ordinary bugs, use the [alpha testing guide](ALPHA_TESTING_GUIDE.md) and open an issue with a minimal sanitized reproduction.

By contributing code you agree that your contribution is available under the project's [MIT License](LICENSE). Third-party material must retain its applicable rights and notices.
