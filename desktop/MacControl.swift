import AppKit
import ApplicationServices
import CoreGraphics
import Security

/// Native Mac tools are bounded to named applications and typed operations.
/// The bridge never reads clipboard contents or emits raw accessibility text values.
final class MacControl {
    static let apps: [String: String] = [
        "finder":"com.apple.finder", "textedit":"com.apple.TextEdit", "notes":"com.apple.Notes",
        "preview":"com.apple.Preview", "safari":"com.apple.Safari", "chrome":"com.google.Chrome",
        "vscode":"com.microsoft.VSCode", "terminal":"com.apple.Terminal",
        "photobooth":"com.apple.PhotoBooth", "photos":"com.apple.Photos"
    ]
    private let restricted: Set<String> = ["terminal", "safari", "chrome", "vscode", "photobooth", "photos"]
    private let restrictedKeys: Set<String> = ["copy","select_all","escape","find","new_window","new_tab",
        "next_tab","previous_tab","up","down","left","right","tab","shift_tab"]
    private let buttons: Set<String> = ["New Folder","New Note","New Document","Show Sidebar","Hide Sidebar","Search","Cancel","Close","Minimize","Zoom"]
    private let buttonApps: Set<String> = ["finder","textedit","notes","preview"]
    private var lastApp: String?
    private var polling = false
    private var timer: Timer?
    private var generation = UUID()
    private var bridgeBase: URL?
    private var bridgeToken: String?
    private var diagnosticsURL: URL?
    private var lastDiagnosticData: Data?
    private lazy var processIdentity: [String: Any] = signingIdentity()

    private let shortcuts: [String: (CGKeyCode, CGEventFlags)] = [
        "copy":(8,.maskCommand), "paste":(9,.maskCommand), "cut":(7,.maskCommand),
        "select_all":(0,.maskCommand), "undo":(6,.maskCommand), "redo":(6,[.maskCommand,.maskShift]),
        "escape":(53,[]), "tab":(48,[]), "shift_tab":(48,.maskShift),
        "up":(126,[]), "down":(125,[]), "left":(123,[]), "right":(124,[]),
        "find":(3,.maskCommand), "new_window":(45,.maskCommand), "new_tab":(17,.maskCommand),
        "next_tab":(48,.maskControl), "previous_tab":(48,[.maskControl,.maskShift]),
        "save":(1,.maskCommand), "close_window":(13,.maskCommand), "quit":(12,.maskCommand),
        "enter":(36,[]), "space":(49,[]), "backspace":(51,[]),
        "bold":(11,.maskCommand), "italic":(34,.maskCommand), "underline":(32,.maskCommand),
        "new_folder":(45,[.maskCommand,.maskShift]), "open_dialog":(31,.maskCommand),
        "minimize":(46,.maskCommand), "hide":(4,.maskCommand), "home":(115,[]), "end":(119,[]),
        "page_up":(116,[]), "page_down":(121,[]), "paste_plain":(9,[.maskCommand,.maskShift,.maskAlternate])
    ]

    func start(base: URL, token: String, diagnosticsURL: URL? = nil) {
        stop()
        bridgeBase = base; bridgeToken = token
        if let diagnosticsURL = diagnosticsURL { self.diagnosticsURL = diagnosticsURL }
        lastDiagnosticData = nil
        let current = generation
        timer = Timer.scheduledTimer(withTimeInterval: 0.8, repeats: true) { [weak self] _ in
            guard let self = self, self.generation == current else { return }
            self.poll(base: base, token: token, generation: current)
        }
    }

    func stop() {
        timer?.invalidate(); timer = nil
        generation = UUID(); polling = false
    }

    func interrupt() {
        if let base = bridgeBase, let token = bridgeToken { start(base: base, token: token) }
        else { stop() }
    }

    func promptPermission() {
        let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
        if AXIsProcessTrustedWithOptions(options) {
            if !CGPreflightPostEventAccess() { _ = CGRequestPostEventAccess() }
        } else {
            openAccessibilitySettings()
        }
    }

    func openAccessibilitySettings() {
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
            NSWorkspace.shared.open(url)
        }
    }

    private func signingIdentity() -> [String: Any] {
        var result: [String: Any] = ["pid": Int(ProcessInfo.processInfo.processIdentifier),
            "bundle_id": Bundle.main.bundleIdentifier ?? "unknown",
            "bundle_path": Bundle.main.bundleURL.path,
            "executable_path": Bundle.main.executableURL?.path ?? "unknown",
            "signature": "unknown"]
        var code: SecCode?
        var staticCode: SecStaticCode?
        let flags = SecCSFlags(rawValue: 0)
        guard SecCodeCopySelf(flags, &code) == errSecSuccess, let code = code,
              SecCodeCopyStaticCode(code, flags, &staticCode) == errSecSuccess, let staticCode = staticCode else { return result }
        var signing: CFDictionary?
        if SecCodeCopySigningInformation(staticCode, SecCSFlags(rawValue: UInt32(kSecCSSigningInformation)), &signing) == errSecSuccess,
           let information = signing as? [String: Any] {
            if let identifier = information[kSecCodeInfoIdentifier as String] as? String { result["signing_identifier"] = identifier }
            if let team = information[kSecCodeInfoTeamIdentifier as String] as? String { result["team_id"] = team }
            if let hash = information[kSecCodeInfoUnique as String] as? Data {
                result["code_hash"] = hash.map { String(format:"%02x", $0) }.joined()
            }
            if let certificates = information[kSecCodeInfoCertificates as String] as? [SecCertificate], let leaf = certificates.first {
                result["signature"] = "certificate"
                result["signer"] = SecCertificateCopySubjectSummary(leaf) as String? ?? "certificate"
            } else if let signatureFlags = information[kSecCodeInfoFlags as String] as? NSNumber, signatureFlags.uint32Value & 0x2 != 0 {
                result["signature"] = "ad_hoc"
            }
        }
        var requirement: SecRequirement?
        var requirementText: CFString?
        if SecCodeCopyDesignatedRequirement(staticCode, flags, &requirement) == errSecSuccess,
           let requirement = requirement, SecRequirementCopyString(requirement, flags, &requirementText) == errSecSuccess,
           let requirementText = requirementText {
            result["designated_requirement"] = String((requirementText as String).prefix(500))
        }
        return result
    }

    private func frontKey() -> String? {
        guard let bundle = NSWorkspace.shared.frontmostApplication?.bundleIdentifier else { return nil }
        return Self.apps.first { $0.value == bundle }?.key
    }

    private func post(base: URL, path: String, token: String, payload: [String: Any], completion: @escaping ([String: Any]?) -> Void) {
        guard let data = try? JSONSerialization.data(withJSONObject: payload) else { completion(nil); return }
        var request = URLRequest(url: base.appendingPathComponent(path))
        request.httpMethod = "POST"; request.timeoutInterval = 5
        request.setValue(token, forHTTPHeaderField: "X-Cado-Token")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = data
        URLSession.shared.dataTask(with: request) { bytes, response, _ in
            let value = (response as? HTTPURLResponse)?.statusCode == 200 ? bytes.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } : nil
            DispatchQueue.main.async { completion(value) }
        }.resume()
    }

    private func poll(base: URL, token: String, generation: UUID) {
        guard !polling else { return }
        polling = true
        let front = frontKey()
        if let front = front { lastApp = front }
        let status: [String: Any] = ["accessibility":AXIsProcessTrusted(), "event_posting":CGPreflightPostEventAccess(),
            "identity":processIdentity,
            "frontmost":front as Any? ?? NSNull(), "last_app":lastApp as Any? ?? NSNull()]
        // Private local diagnostics record only the permission check and this
        // process's identity, never UI data, clipboard contents or the session token.
        if let destination = diagnosticsURL {
            let diagnostic: [String: Any] = ["accessibility":status["accessibility"] as? Bool ?? false,
                "event_posting":status["event_posting"] as? Bool ?? false, "identity":processIdentity]
            if let data = try? JSONSerialization.data(withJSONObject: diagnostic, options: [.sortedKeys]), data != lastDiagnosticData {
                var stamped = diagnostic
                stamped["checked_at"] = ISO8601DateFormatter().string(from: Date())
                if let output = try? JSONSerialization.data(withJSONObject: stamped, options: [.prettyPrinted, .sortedKeys]) {
                    do {
                        try output.write(to: destination, options: .atomic)
                        try FileManager.default.setAttributes([.posixPermissions:0o600], ofItemAtPath: destination.path)
                        lastDiagnosticData = data
                    } catch { /* In-app diagnostics remain available through the native bridge. */ }
                }
            }
        }
        post(base: base, path: "api/mac/bridge/poll", token: token, payload: status) { [weak self] response in
            guard let self = self, self.generation == generation else { return }
            guard let item = response?["request"] as? [String: Any],
                  let id = item["id"] as? String, UUID(uuidString:id) != nil else { self.polling = false; return }
            self.post(base: base, path: "api/mac/bridge/active/" + id, token: token, payload: [:]) { active in
              guard self.generation == generation else { return }
              guard active?["active"] as? Bool == true else { self.polling = false; return }
              self.perform(item, generation: generation) { result in
                guard self.generation == generation else { return }
                self.post(base: base, path: "api/mac/bridge/complete/" + id, token: token, payload: result) { _ in
                    if self.generation == generation { self.polling = false }
                }
              }
            }
        }
    }

    private func running(_ bundle: String) -> NSRunningApplication? {
        NSRunningApplication.runningApplications(withBundleIdentifier: bundle).first
    }

    private func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
        _ = AXUIElementSetMessagingTimeout(element, 0.8)
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success else { return nil }
        return value
    }

    private func element(_ value: CFTypeRef?) -> AXUIElement? {
        guard let value = value, CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
        return unsafeBitCast(value, to: AXUIElement.self)
    }

    private func focused(_ app: NSRunningApplication) -> AXUIElement? {
        element(attribute(AXUIElementCreateApplication(app.processIdentifier), kAXFocusedUIElementAttribute))
    }

    private func role(_ element: AXUIElement?) -> String {
        guard let element = element else { return "" }
        return attribute(element, kAXRoleAttribute) as? String ?? ""
    }

    private func editable(_ element: AXUIElement?) -> Bool {
        guard let element = element else { return false }
        let subrole = attribute(element, kAXSubroleAttribute) as? String ?? ""
        return ["AXTextField", "AXTextArea"].contains(role(element)) && subrole != "AXSecureTextField"
    }

    private func permittedControls(_ app: NSRunningApplication) -> [(String, AXUIElement)] {
        let application = AXUIElementCreateApplication(app.processIdentifier)
        guard let window = element(attribute(application, kAXFocusedWindowAttribute)) else { return [] }
        var result: [(String, AXUIElement)] = []
        var queue: [(AXUIElement, Int)] = [(window,0)]
        var visited = Set<CFHashCode>()
        while !queue.isEmpty && visited.count < 60 {
            let (current, depth) = queue.removeFirst()
            guard visited.insert(CFHash(current)).inserted else { continue }
            if role(current) == "AXButton",
               let title = attribute(current, kAXTitleAttribute) as? String, buttons.contains(title),
               (attribute(current, kAXEnabledAttribute) as? Bool) != false {
                result.append((title,current))
            }
            if depth < 5, let children = attribute(current, kAXChildrenAttribute) as? [AXUIElement] {
                queue.append(contentsOf: children.prefix(20).map { ($0,depth+1) })
            }
        }
        return result
    }

    private func snapshot(_ app: NSRunningApplication) -> (metadata: [String: Any], privateValue: String?, field: AXUIElement?, window: AXUIElement?) {
        let ax = AXUIElementCreateApplication(app.processIdentifier)
        let window = element(attribute(ax, kAXFocusedWindowAttribute))
        let field = focused(app)
        let windows = attribute(ax, kAXWindowsAttribute) as? [AXUIElement] ?? []
        let title = window.flatMap { attribute($0, kAXTitleAttribute) as? String } ?? ""
        let metadata: [String: Any] = ["window_count": windows.count, "focused_role": role(field),
            "window_title": String(title.prefix(120)), "foreground": NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier]
        let privateValue = editable(field) ? field.flatMap { attribute($0, kAXValueAttribute) as? String } : nil
        return (metadata, privateValue, field, window)
    }

    private func reply(_ ok: Bool, _ verified: Bool, _ dispatched: Bool, _ message: String, _ observation: [String: Any] = [:]) -> [String: Any] {
        ["ok":ok, "verified":verified, "dispatched":dispatched, "message":message, "observation":observation]
    }

    private func perform(_ item: [String: Any], generation: UUID, done: @escaping ([String: Any]) -> Void) {
        guard let appKey = item["app"] as? String, let bundle = Self.apps[appKey],
              let action = item["action"] as? String, let args = item["arguments"] as? [String: Any] else {
            done(reply(false,false,false,"Invalid native Mac request.")); return
        }
        if action == "open" {
            guard args.isEmpty, let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundle) else {
                done(reply(false,false,false,"The selected application is not installed.")); return
            }
            let config = NSWorkspace.OpenConfiguration(); config.activates = true
            NSWorkspace.shared.openApplication(at: url, configuration: config) { [weak self] app, error in
                DispatchQueue.main.async {
                    guard let self = self, self.generation == generation else { return }
                    let ok = error == nil && app?.bundleIdentifier == bundle && self.running(bundle) != nil
                    done(self.reply(ok,ok,ok,ok ? "Application opened and its running process was verified." : "Application could not be opened."))
                }
            }
            return
        }
        guard let app = running(bundle) else { done(reply(false,false,false,"The authorized application is not running. Open it first.")); return }
        if action == "inspect" {
            guard args.isEmpty, AXIsProcessTrusted() else { done(reply(false,false,false,"Cado needs macOS Accessibility permission to inspect this app.")); return }
            var observed = snapshot(app).metadata
            if buttonApps.contains(appKey) { observed["permitted_buttons"] = permittedControls(app).map { $0.0 } }
            done(reply(true,true,false,"Observed authorized application window and focus metadata.",observed)); return
        }
        guard ["focus","shortcut","type_text","click_button"].contains(action) else { done(reply(false,false,false,"Unsupported native action.")); return }
        if action != "focus" && !AXIsProcessTrusted() {
            done(reply(false,false,false,"Cado needs macOS Accessibility permission for keyboard control.")); return
        }
        if action == "shortcut" {
            guard args.count == 1, let key = args["shortcut"] as? String, shortcuts[key] != nil,
                  !restricted.contains(appKey) || restrictedKeys.contains(key),
                  !["paste","paste_plain","cut","enter","space","backspace"].contains(key) || ["textedit","notes","finder","preview"].contains(appKey) else {
                done(reply(false,false,false,"Shortcut is outside the selected app's permitted keyboard actions.")); return
            }
        }
        if action == "click_button" {
            guard buttonApps.contains(appKey), args.count == 1, let label = args["label"] as? String, buttons.contains(label) else {
                done(reply(false,false,false,"Control is outside the permitted standard button set.")); return
            }
        }
        if action == "type_text" {
            guard ["textedit","notes","finder"].contains(appKey), args.count == 1, let value = args["text"] as? String,
                  !value.isEmpty, value.utf16.count <= 2000, !value.contains("\u{0000}") else {
                done(reply(false,false,false,"Text entry is limited to reviewed editable fields in TextEdit, Notes and Finder.")); return
            }
        }
        if action == "focus" && !args.isEmpty { done(reply(false,false,false,"Unexpected focus arguments.")); return }
        bringToFront(app, generation: generation) { [weak self] focused in
            guard let self = self, self.generation == generation else { return }
            guard focused else {
                done(self.reply(false,false,false,"Could not verify the selected application is in the foreground. No keys were sent.")); return
            }
            if action == "focus" { done(self.reply(true,true,true,"Application focus verified.")); return }
            guard let id = item["id"] as? String, let base = self.bridgeBase, let token = self.bridgeToken else {
                done(self.reply(false,false,false,"Native operation expired.")); return
            }
            self.post(base: base, path: "api/mac/bridge/active/" + id, token: token, payload: [:]) { active in
                guard self.generation == generation else { return }
                guard active?["active"] as? Bool == true,
                      NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier else {
                    done(self.reply(false,false,false,"The target or task changed. No action was sent.")); return
                }
                self.sendKeys(action: action, args: args, app: app, generation: generation, done: done)
            }
        }
    }

    private func bringToFront(_ app: NSRunningApplication, generation: UUID, done: @escaping (Bool) -> Void) {
        let pid = app.processIdentifier
        if NSWorkspace.shared.frontmostApplication?.processIdentifier == pid { done(true); return }
        if #available(macOS 14.0, *) {
            NSApp.yieldActivation(to: app)
            _ = app.activate(from: NSRunningApplication.current, options: [.activateAllWindows])
        } else {
            _ = app.activate(options: [.activateIgnoringOtherApps])
        }
        if AXIsProcessTrusted() {
            let target = AXUIElementCreateApplication(pid)
            _ = AXUIElementSetAttributeValue(target, kAXFrontmostAttribute as CFString, kCFBooleanTrue)
            if let window = element(attribute(target, kAXFocusedWindowAttribute)) {
                _ = AXUIElementPerformAction(window, kAXRaiseAction as CFString)
            }
        }
        let deadline = Date().addingTimeInterval(3.5)
        func check() {
            guard self.generation == generation else { return }
            if NSWorkspace.shared.frontmostApplication?.processIdentifier == pid { done(true); return }
            if Date() >= deadline { done(false); return }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.15, execute: check)
        }
        check()
    }

    private func sendKeys(action: String, args: [String: Any], app: NSRunningApplication, generation: UUID, done: @escaping ([String: Any]) -> Void) {
        let field = focused(app)
        if let field = field, (attribute(field, kAXSubroleAttribute) as? String) == "AXSecureTextField" {
            done(reply(false,false,false,"Keyboard actions cannot target a secure text field.")); return
        }
        let before = snapshot(app)
        let clipboardCount = NSPasteboard.general.changeCount
        let key = args["shortcut"] as? String ?? ""
        if action == "click_button" {
            let label = args["label"] as? String ?? ""
            let matches = permittedControls(app).filter { $0.0 == label }
            guard matches.count == 1, AXUIElementPerformAction(matches[0].1, kAXPressAction as CFString) == .success else {
                done(reply(false,false,false,"The reviewed control was not uniquely available or could not be pressed.")); return
            }
        } else if action == "type_text" {
            guard editable(field), let text = args["text"] as? String else {
                done(reply(false,false,false,"Select a non-secure editable text field in the authorized app.")); return
            }
            var inserted = false
            if let field = field {
                var settable = DarwinBoolean(false)
                if AXUIElementIsAttributeSettable(field, kAXSelectedTextAttribute as CFString, &settable) == .success && settable.boolValue {
                    inserted = AXUIElementSetAttributeValue(field, kAXSelectedTextAttribute as CFString, text as CFString) == .success
                }
            }
            if !inserted {
                guard CGPreflightPostEventAccess() else {
                    done(reply(false,false,false,"macOS has not authorized this Cado process to post keyboard events.")); return
                }
                let units = Array(text.utf16)
                guard let down = CGEvent(keyboardEventSource:nil, virtualKey:0, keyDown:true),
                      let up = CGEvent(keyboardEventSource:nil, virtualKey:0, keyDown:false) else {
                    done(reply(false,false,false,"Keyboard event could not be created.")); return
                }
                units.withUnsafeBufferPointer { buffer in
                    down.keyboardSetUnicodeString(stringLength: buffer.count, unicodeString: buffer.baseAddress)
                    up.keyboardSetUnicodeString(stringLength: buffer.count, unicodeString: buffer.baseAddress)
                }
                down.postToPid(app.processIdentifier); up.postToPid(app.processIdentifier)
            }
        } else {
            guard CGPreflightPostEventAccess() else {
                done(reply(false,false,false,"macOS has not authorized this Cado process to post keyboard events.")); return
            }
            guard let (code, flags) = shortcuts[key],
                  let down = CGEvent(keyboardEventSource:nil, virtualKey:code, keyDown:true),
                  let up = CGEvent(keyboardEventSource:nil, virtualKey:code, keyDown:false) else {
                done(reply(false,false,false,"Keyboard event could not be created.")); return
            }
            down.flags = flags; up.flags = flags
            down.postToPid(app.processIdentifier); up.postToPid(app.processIdentifier)
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.55) { [weak self] in
            guard let self = self, self.generation == generation else { return }
            let after = self.snapshot(app)
            let textChanged = before.privateValue != nil && after.privateValue != nil && before.privateValue != after.privateValue
            let clipboardChanged = clipboardCount != NSPasteboard.general.changeCount
            func different(_ a: AXUIElement?, _ b: AXUIElement?) -> Bool {
                if let a = a, let b = b { return !CFEqual(a, b) }
                return (a == nil) != (b == nil)
            }
            let windowChanged = (before.metadata["window_count"] as? Int) != (after.metadata["window_count"] as? Int) || different(before.window, after.window)
            let focusChanged = (before.metadata["focused_role"] as? String) != (after.metadata["focused_role"] as? String) || different(before.field, after.field)
            let verified: Bool
            if action == "type_text" { verified = textChanged && (after.privateValue?.contains(args["text"] as? String ?? "") == true) }
            else if action == "click_button" { verified = textChanged || windowChanged || focusChanged }
            else {
                switch key {
                case "copy": verified = clipboardChanged
                case "paste","paste_plain","cut","undo","redo","enter","space","backspace": verified = textChanged
                case "new_window","close_window","new_tab","next_tab","previous_tab","minimize","hide","new_folder","open_dialog": verified = windowChanged || (before.metadata["window_title"] as? String) != (after.metadata["window_title"] as? String)
                case "quit": verified = app.isTerminated
                case "escape","tab","shift_tab","find": verified = focusChanged || windowChanged
                default: verified = false
                }
            }
            done(self.reply(true,verified,true,verified ? "Keyboard action delivered and an observable change was verified." : "Keyboard action was delivered to the authorized application.",
                            ["text_changed":textChanged,"clipboard_changed":clipboardChanged,"window_changed":windowChanged,"focus_changed":focusChanged]))
        }
    }
}
