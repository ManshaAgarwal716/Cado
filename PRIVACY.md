# Privacy and local data

Cado Alpha keeps conversations, memory, profile, project registrations, task history, approvals, source excerpts, reports and caches locally. Its data directory is `~/Library/Application Support/Cado Alpha`. Logs and provider-credential files are local; the credential file is owner-only. Your operating-system account and disk security control access to those files.

**Cloud AI.** Groq receives the prompts and relevant previously saved context needed for responses, planning and tool decisions. This may include selected memory, authorized project filenames and relevant text, proposed code, and tool results. Do not authorize a project containing private or proprietary information unless you are permitted to send the relevant material to the provider. Review Groq's [data handling documentation](https://console.groq.com/docs/your-data) and account settings. Cado cannot guarantee external provider retention behavior.

**Search and web.** Search queries go to the configured search service and its upstream public indexes, and requested public pages are retrieved from their hosts. Local SearXNG runs on your own Mac but still sends public search queries to upstream search engines. Optional public search fallbacks have their own policies. Browser sessions are temporary and do not reuse your personal browser profile.

**Voice and permissions.** Voice input uses macOS speech recognition. Microphone input is initiated by you; operating-system speech service availability can vary. Accessibility enables native app control within the reviewed scope. Permission grants are managed by macOS, and notifications may display task goals on your screen.

**Data controls.** Delete conversations in Chat. Review/edit/delete individual memories or clear all memories in Memory. Remove project registrations without deleting project folders. Clear public search cache in Integrations and disconnect the AI key in Settings. Task history and generated workspace data are retained locally; for complete removal follow [Uninstall and local data removal](UNINSTALL.md). Deleting a memory does not erase copies already present in conversation or task history. Backups and exported files remain wherever you saved them.

There is no integrated telemetry or automatic public publishing in the current app. Release feedback is voluntary. Never send raw logs, databases, reports or screenshots containing secrets or personal information to a public issue.
