import AppKit
@preconcurrency import AVFoundation
import Speech
import WebKit

// Native voice is deliberately on-device only. No microphone data is written or uploaded.
final class VoiceEngine: NSObject, AVSpeechSynthesizerDelegate {
    private let synthesizer = AVSpeechSynthesizer()
    private var engine: AVAudioEngine?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var recognition: SFSpeechRecognitionTask?
    private var recognizer: SFSpeechRecognizer?
    private weak var listener: WKWebView?
    private weak var speaker: WKWebView?
    private var listenID: String?
    private var speakID: String?
    private var utterance: AVSpeechUtterance?
    private var timer: Timer?
    private var finalTimer: Timer?
    private var transcript = ""
    private var silenceTimer: Timer?
    private var handsFree = false

    override init() {
        super.init()
        synthesizer.delegate = self
    }

    private func emit(_ view: WKWebView?, _ payload: [String: Any]) {
        guard let view = view, let data = try? JSONSerialization.data(withJSONObject: payload),
              let json = String(data: data, encoding: .utf8) else { return }
        view.evaluateJavaScript("window.dispatchEvent(new CustomEvent('cado-voice', {detail:\(json)}))")
    }

    func handle(_ data: [String: Any], from view: WKWebView) {
        guard let action = data["action"] as? String, let id = data["id"] as? String,
              UUID(uuidString: id) != nil else { return }
        switch action {
        case "status":
            let localRecognizer = SFSpeechRecognizer(locale: Locale.current)
            let mic = AVCaptureDevice.authorizationStatus(for: .audio)
            let auth = SFSpeechRecognizer.authorizationStatus()
            emit(view, ["id": id, "kind": "status",
                        "available": localRecognizer?.supportsOnDeviceRecognition == true && localRecognizer?.isAvailable == true,
                        "microphone": mic == .authorized ? "granted" : mic == .notDetermined ? "required" : "denied",
                        "recognition": auth == .authorized ? "granted" : auth == .notDetermined ? "required" : "denied",
                        "voices": AVSpeechSynthesisVoice.speechVoices().map { ["id": $0.identifier, "name": $0.name + " (" + $0.language + ")"] }])
        case "start":
            start(view, id, handsFree: data["handsFree"] as? Bool ?? false)
        case "finish":
            if listener === view && listenID == id { finishRecording() }
        case "cancel":
            if listener === view && listenID == id { finishSession(kind: "cancelled") }
        case "speak":
            guard let text = data["text"] as? String, !text.isEmpty, text.count < 2000 else { return }
            stopSpeech()
            if listenID != nil { finishSession(kind: "cancelled") }
            speaker = view; speakID = id
            let item = AVSpeechUtterance(string: text)
            let speed = min(1.5, max(0.6, data["rate"] as? Double ?? 1.0))
            item.rate = min(AVSpeechUtteranceMaximumSpeechRate, max(AVSpeechUtteranceMinimumSpeechRate, AVSpeechUtteranceDefaultSpeechRate * Float(speed)))
            if let identifier = data["voice"] as? String, !identifier.isEmpty {
                item.voice = AVSpeechSynthesisVoice(identifier: identifier)
            }
            utterance = item
            synthesizer.speak(item)
        case "stop":
            if speaker === view && speakID == id { stopSpeech() }
        case "pause":
            if speaker === view && speakID == id { _ = synthesizer.pauseSpeaking(at: .immediate) }
        case "resume":
            if speaker === view && speakID == id { _ = synthesizer.continueSpeaking() }
        default: break
        }
    }

    private func start(_ view: WKWebView, _ id: String, handsFree: Bool) {
        if listenID != nil { finishSession(kind: "cancelled") }
        stopSpeech()
        listener = view; listenID = id; transcript = ""; self.handsFree = handsFree
        emit(view, ["id": id, "kind": "requesting"])
        AVCaptureDevice.requestAccess(for: .audio) { [weak self] allowed in
            DispatchQueue.main.async {
                guard let self = self, self.listenID == id else { return }
                guard allowed else { self.finishSession(kind: "error", message: "Microphone access was denied. Allow Cado in macOS Privacy & Security."); return }
                SFSpeechRecognizer.requestAuthorization { status in
                    DispatchQueue.main.async {
                        guard self.listenID == id else { return }
                        guard status == .authorized else { self.finishSession(kind: "error", message: "Speech recognition permission was denied. Enable it in macOS Privacy & Security."); return }
                        self.beginRecording(id)
                    }
                }
            }
        }
    }

    private func beginRecording(_ id: String) {
        guard let recognizer = SFSpeechRecognizer(locale: Locale.current),
              recognizer.isAvailable, recognizer.supportsOnDeviceRecognition else {
            finishSession(kind: "error", message: "On-device speech recognition is unavailable for the current system language. Use macOS Dictation or type your request.")
            return
        }
        self.recognizer = recognizer
        let audio = AVAudioEngine()
        let input = audio.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else {
            finishSession(kind: "error", message: "No usable microphone input was found."); return
        }
        let recording = SFSpeechAudioBufferRecognitionRequest()
        recording.requiresOnDeviceRecognition = true
        recording.shouldReportPartialResults = true
        request = recording
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in recording.append(buffer) }
        engine = audio
        do {
            audio.prepare()
            try audio.start()
        } catch {
            finishSession(kind: "error", message: "Could not start microphone recording."); return
        }
        emit(listener, ["id": id, "kind": "listening"])
        recognition = recognizer.recognitionTask(with: recording) { [weak self] result, error in
            DispatchQueue.main.async {
                guard let self = self, self.listenID == id else { return }
                if let result = result {
                    let next = result.bestTranscription.formattedString
                    if !next.isEmpty && next != self.transcript {
                        self.transcript = next
                        self.emit(self.listener, ["id": id, "kind": "transcript", "text": next])
                        if self.handsFree && self.engine != nil {
                            self.silenceTimer?.invalidate()
                            self.silenceTimer = Timer.scheduledTimer(withTimeInterval: 2.0, repeats: false) { [weak self] _ in
                                guard self?.listenID == id else { return }
                                self?.finishRecording()
                            }
                        }
                    }
                    if result.isFinal { self.finishSession(kind: "finished"); return }
                }
                if error != nil {
                    self.finishSession(kind: self.transcript.isEmpty ? "error" : "finished",
                                       message: self.transcript.isEmpty ? "Speech could not be transcribed. Try again or type." : nil)
                }
            }
        }
        timer = Timer.scheduledTimer(withTimeInterval: 45, repeats: false) { [weak self] _ in
            guard self?.listenID == id else { return }
            self?.finishRecording()
        }
    }

    private func releaseAudio() {
        timer?.invalidate(); timer = nil
        silenceTimer?.invalidate(); silenceTimer = nil
        if let audio = engine {
            audio.stop()
            audio.inputNode.removeTap(onBus: 0)
        }
        engine = nil
        request?.endAudio()
    }

    private func finishRecording() {
        guard let id = listenID else { return }
        guard engine != nil else { finishSession(kind: "cancelled"); return }
        releaseAudio()
        emit(listener, ["id": id, "kind": "transcribing"])
        finalTimer?.invalidate()
        finalTimer = Timer.scheduledTimer(withTimeInterval: 3, repeats: false) { [weak self] _ in
            guard self?.listenID == id else { return }
            self?.finishSession(kind: "finished")
        }
    }

    private func finishSession(kind: String, message: String? = nil) {
        let id = listenID
        let view = listener
        listenID = nil; listener = nil
        releaseAudio()
        finalTimer?.invalidate(); finalTimer = nil
        recognition?.cancel(); recognition = nil; request = nil; recognizer = nil
        if let id = id {
            var event: [String: Any] = ["id": id, "kind": kind]
            if kind == "finished" { event["text"] = transcript }
            if let message = message { event["message"] = message }
            emit(view, event)
        }
        transcript = ""
    }

    private func stopSpeech() {
        let id = speakID; let view = speaker
        speakID = nil; speaker = nil; utterance = nil
        _ = synthesizer.stopSpeaking(at: .immediate)
        if let id = id { emit(view, ["id": id, "kind": "speech_cancelled"]) }
    }

    func cancel(for view: WKWebView) {
        if listener === view { finishSession(kind: "cancelled") }
        if speaker === view { stopSpeech() }
    }

    func cancelAll() {
        finishSession(kind: "cancelled")
        stopSpeech()
    }

    private func speechEvent(_ item: AVSpeechUtterance, _ kind: String, terminal: Bool = false) {
        DispatchQueue.main.async {
            guard self.utterance === item, let id = self.speakID else { return }
            self.emit(self.speaker, ["id": id, "kind": kind])
            if terminal { self.speakID = nil; self.speaker = nil; self.utterance = nil }
        }
    }
    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didStart utterance: AVSpeechUtterance) { speechEvent(utterance, "speech_started") }
    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) { speechEvent(utterance, "speech_finished", terminal: true) }
    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) { speechEvent(utterance, "speech_cancelled", terminal: true) }
    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didPause utterance: AVSpeechUtterance) { speechEvent(utterance, "speech_paused") }
    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didContinue utterance: AVSpeechUtterance) { speechEvent(utterance, "speech_started") }
}
