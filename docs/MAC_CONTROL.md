# Native Mac control

Cado supports typed or spoken goals that invoke its native macOS bridge. The bridge uses AppKit, Accessibility (AX) and targeted Core Graphics keyboard events. It works alongside the existing research, project, file and personal task tools through the same queue, checkpoints, permissions and evidence interface.

## Set up

From the project root:

```sh
./desktop/build.sh
open desktop/build/Cado.app
```

In Settings → General → Mac control, use **Grant Accessibility permission** and enable Cado in macOS Privacy & Security → Accessibility. This permission is optional for opening/focusing applications and required for native keyboard or accessibility actions. The application does not change the system permission itself.

## Examples

- Open TextEdit.
- Focus Finder.
- Press Command C in TextEdit.
- Press Command V in TextEdit.
- Press Escape in Finder.
- Press Command Shift Z in TextEdit.
- Type "Cado test" into TextEdit.
- Open Notes and help me draft a study note.

You can give the goal in the floating companion, the main chat or the voice conversation panel. The companion's microphone can insert the spoken goal into its normal prompt. Confirm the application scope before Cado starts. An exact shortcut can run locally without a model call. More complex app goals use the model tool registry within the same approved app scope and require review for sensitive agent-selected keyboard, button and text actions.

## Keyboard and app bounds

The bridge supports Cmd+C/V/X/A/Z/Shift+Z/F/N/T/S/W/Q/B/I/U/O/M/H, new folder and plain-text paste combinations, Escape, Tab, Shift+Tab, arrows, Enter, Return, Space, Backspace, Home, End, Page Up and Page Down as allowed by the selected app. Browser, Terminal, VS Code, Photos and Photo Booth contexts restrict keyboard actions to a narrower set. Cado never sends arbitrary shell commands or submits forms, payments, or messages through generic Mac actions.

Authorized apps include Finder, TextEdit, Notes, Preview, Safari, Chrome, VS Code, Terminal, Photos and Photo Booth. Native typing is limited to editable fields in TextEdit, Notes and Finder, with secure fields excluded. Standard local-app buttons such as New Folder, Search, Close and Show Sidebar may be pressed only when uniquely present and explicitly reviewed. App-specific export APIs and unrestricted GUI navigation are future capability work. The existing scoped filesystem tools remain the preferred way to perform verified bulk file operations; opening Photo Booth does not grant access to its photo library.

Clipboard contents are never read or sent to the model by Mac control. Copy observes the change count only. Paste/type verification checks an observed text change locally when the focused application exposes an editable value. If an app does not provide observable evidence, the task records dispatch with limitations, and never automatically repeats the shortcut. The host checks foreground app identity and task state before sending keys.

The authenticated bridge accepts only a per-launch native header, remembers each claimed request, checks the active task/run token and persists dispatch before sending. A native request whose outcome is uncertain is not automatically replayed. Stop and emergency stop cancel pending work; completed actions remain.

For a file-copy goal, Cado can request a separately approved read-only source and writable destination. It prepares an exact copy plan, checks for collisions, preserves original files, and verifies the copied bytes before recording success. For example, select an exported Pictures folder as the source and a Desktop folder as the destination. Access to a photo library or a private account requires a supported export or explicit integration; opening its app alone does not grant file access.

Mac control uses operating-system permission and application scoping. It is not an unrestricted system sandbox, and macOS may require re-enabling Accessibility after rebuilding an ad-hoc signed development app.

The build script reuses the existing native binary when its Swift sources, icon generator, build configuration and signing identity are unchanged. This preserves its signing hash across ordinary frontend/backend updates. For durable native rebuilds, run `zsh desktop/setup_local_signing.sh --create` once after authorizing the local signing setup. It creates a dedicated Cado-only keychain in `~/Library/Application Support/Cado/Signing`, with an owner-only generated credential, a self-signed code-signing certificate and a non-extractable RSA private key. The signing keychain is separate from the login Keychain, is unlocked only for a build, and is locked afterward. Trust is limited to the code-signing policy in the user trust domain. Temporary key files are removed. The ignored `desktop/.signing-identity` file contains only the public certificate fingerprint. The build pins a designated requirement requiring `app.cado.desktop` and that certificate; it refuses to accidentally switch signing identity. Generate local ad-hoc builds only for isolated testing with `CADO_ALLOW_ADHOC=1`. This is development signing, not Developer ID distribution or notarization.

The dedicated signing keychain avoids needing the login Keychain password. The RSA key is never used by Cado’s AI backend or model. If using an independently configured certificate, a denied Keychain dialog prevents signing; the previously installed application remains unchanged. If migrating from an inaccessible prior Cado signing identity, authorize a replacement and run `zsh desktop/setup_local_signing.sh --create --replace-previous` once. An existing Apple Development or other appropriate local signing certificate may instead be configured using `CADO_CODESIGN_IDENTITY` before pinning an identity.

The repository launch path `desktop/build/Cado.app` is a link to the actual signed app under `~/Library/Application Support/Cado/Development/<project-id>/Cado.app`. This prevents Finder and Desktop-sync metadata from invalidating the bundle. Cado’s Mac control diagnostics display the exact running application path, signing requirement, process ID, Accessibility trust, and keyboard event authorization. Grant the actual signed app Accessibility once in macOS. A backend restart does not change its identity.

If the Accessibility toggle appears enabled but Cado reports permission required, the macOS TCC log may show a stale code requirement from a previous ad-hoc build. The supported app-specific reset is `tccutil reset Accessibility app.cado.desktop`, followed by `open desktop/build/Cado.app --args --request-accessibility` and a new grant for the actual built Cado application in Privacy & Security → Accessibility. Use this only when the stale identity mismatch is confirmed. This resets Cado's Accessibility entry only. Cado cannot grant itself system privileges.

On the current Mac, both permissions survived three forced native rebuilds with different code hashes and an unchanged certificate requirement. The repeatable check is `./.venv/bin/python desktop/verify_native_rebuilds.py` (it gracefully restarts Cado three times, so run while no work is active). The final live Escape command also passed. See the [standalone live validation](V10_STANDALONE_LIVE_REPORT.md).

Official APIs: [Accessibility permission](https://developer.apple.com/documentation/applicationservices/1459186-axisprocesstrustedwithoptions), [Core Graphics events](https://developer.apple.com/documentation/coregraphics/cgevent).
