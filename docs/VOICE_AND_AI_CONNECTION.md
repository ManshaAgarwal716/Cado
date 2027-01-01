# AI connection and voice

## Connect the AI engine

Use Settings → AI & providers. Add the credential via the native secure prompt and select **Check AI Engine**. The connection test checks the authenticated model list and requests an actual response. Advanced settings allow a primary and a configured backup model; backup use is reported. The interface distinguishes missing credentials, denied access, unavailable models, transient network errors, rate limits and locally tracked budgets. The current engine remains the existing GroqCloud implementation internally, using `GROQ_API_KEY` in developer environment configuration. The actual configured defaults are `openai/gpt-oss-120b` and `openai/gpt-oss-20b`. Both are listed in the [official model documentation](https://console.groq.com/docs/models).

A rate-limited task remains queued with its checkpoints and resumes after its recorded cooldown. The engine does not retry invalid credentials or duplicate a consequential tool dispatch.

## Use voice

1. Launch `open desktop/build/Cado.app` from the repository root.
2. Select **Voice** in the companion or open **Voice conversation** from Chat.
3. Press the microphone, approve the macOS permissions if requested, and speak.
4. Finish recording, edit the transcript if needed, then send. For hands-free conversation, explicitly select the option and press the microphone. Stop or Exit terminates the listening loop.
5. For tasks, select **Run a goal** or speak an actionable recognized goal. Folder and coding permissions are reviewed in the normal Task Center. The same queue, tool registry, approvals and evidence are used.
6. Speak a response via its speaker button. Stop or pause speech, or select a new response.

Settings → General → Voice includes input/output toggles, automatic speaking, hands-free preference, voice, speed, microphone status and a live test. No additional paid API, account or speech key is needed.

### Speech processing and privacy

The native wrapper uses `SFSpeechRecognizer` and `AVAudioEngine`. It requires `supportsOnDeviceRecognition` and `requiresOnDeviceRecognition`; it will not switch to server transcription automatically. Supported languages and local recognition assets depend on macOS. If recognition is unavailable, the system's Dictation feature or normal text entry remains available. Native output uses `AVSpeechSynthesizer` and system voices. See [on-device speech documentation](https://developer.apple.com/documentation/speech/sfspeechrecognitionrequest/requiresondevicerecognition) and [speech synthesis documentation](https://developer.apple.com/documentation/avfaudio/avspeechsynthesizer/).

Browser recognition uses Web Speech only when available, with user consent to the browser's potential external speech service. Cado neither saves audio recordings nor uploads them itself. Submitted transcripts use the same data policy as typed messages. Native window close, navigation, app exit, stop and emergency stop release recording and playback. Hands-free only runs within an explicitly started session.

### Error investigation

No matching occurrences of “layered”, “fail before”, “Grok”, “remote model”, or “card will fail” were found in the inspected current source, backend log, saved messages, task goals/results/plans/errors, or event details. Their exact source cannot be established without a reproducible example. The confirmed defects were stale health display and a model-list preflight that rejected a working backup model. These are addressed by prioritizing current status and model-matched checks, and testing an available configured backup if the primary is unavailable.
