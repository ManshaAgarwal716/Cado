# Troubleshooting

| Symptom | What to check |
|---|---|
| macOS cannot verify the app | Check the checksum and review the documented unnotarized-alpha status. See [Apple's per-app security instructions](INSTALLATION.md#macos-security-warning), or build from reviewed source. Do not disable system-wide security checks. |
| Cado cannot start | Quit any other alpha instance, check free disk space and local data-directory access, and relaunch. Inspect `~/Library/Application Support/Cado Alpha/backend.log` privately. A damaged bundle should be reinstalled. |
| AI unavailable | Open Settings → AI & providers, configure the key in the native prompt, and run Check. A rejected key, unsupported model or daily budget needs review. |
| Task saved, resumes automatically | Free provider capacity is replenishing. Leave Cado open or relaunch later. Task Center shows the retry time. |
| Local search unavailable | Install/start a supported local Docker engine, complete its setup, and use Start local search and Test live query in Integrations. Port 8889 is the alpha default. A configured remote Docker context is not used. |
| Cannot use Chromium | Install the optional browser runtime with the command in Installation. Inspect current permissions and public site restrictions. |
| No keyboard effect | Inspect the actual native permission checks in Settings; grant Accessibility for the alpha bundle if you want Mac control. Check the selected app and focus. Review an uncertain outcome before retrying. |
| Microphone or speech unavailable | Check macOS Microphone and Speech Recognition settings, and whether speech recognition supports your language. |
| Pending approval or clarification | Review the exact action or question in Task Center. If it is unnecessary, pause or cancel the task. |
| Project check unavailable | Confirm Node/npm or Git is installed, the project is trusted, and the appropriate test script exists. Python pytest is bundled. Project dependencies may need setup. |

The local backend keeps its startup log in the application data directory. Before sharing diagnostics, remove API keys, personal paths, private file text, and task details. See [Security](SECURITY.md).
