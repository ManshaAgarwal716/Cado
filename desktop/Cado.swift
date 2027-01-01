import AppKit
import WebKit
import UserNotifications
import Dispatch

final class CadoApp: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate, WKUIDelegate, UNUserNotificationCenterDelegate, NSWindowDelegate {
    let voiceEngine = VoiceEngine()
    let macControl = MacControl()
    let port = Int.random(in: 19000...49000)
    let token = UUID().uuidString + UUID().uuidString
    var backend: Process?
    var mainWindow: NSWindow!
    var companion: NSPanel!
    var mainWeb: WKWebView!
    var companionWeb: WKWebView!
    let webDataStore = WKWebsiteDataStore.nonPersistent()
    var status: NSStatusItem!
    var cursor: Int?
    var poll: Timer?
    var terminationSignal: DispatchSourceSignal?
    var root: URL!
    var dataRoot: URL!
    var distribution: Bool { Bundle.main.object(forInfoDictionaryKey: "CadoDistribution") as? Bool == true }
    let startupTimeout = 15.0
    let companionOnly = CommandLine.arguments.contains("--companion-only")
    var startupBegan = Date()
    var backendReady = false
    var automaticRestartUsed = false
    var terminating = false
    var base: URL { URL(string: "http://127.0.0.1:\(port)")! }
    func applicationDidFinishLaunching(_ notification: Notification) {
        signal(SIGTERM, SIG_IGN)
        terminationSignal = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        terminationSignal?.setEventHandler { NSApp.terminate(nil) }
        terminationSignal?.resume()
        let executable = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath()
        let inferred = (0..<6).reduce(executable) { path, _ in path.deletingLastPathComponent() }
        let packagedRoot = Bundle.main.object(forInfoDictionaryKey: "CadoProjectRoot") as? String
        if distribution {
            root = Bundle.main.resourceURL!.appendingPathComponent("app")
            let support = FileManager.default.urls(for:.applicationSupportDirectory,in:.userDomainMask).first!
            dataRoot = ProcessInfo.processInfo.environment["CADO_ALPHA_DATA_DIR"].map { URL(fileURLWithPath:$0) } ?? support.appendingPathComponent("Cado Alpha")
        } else {
            root = URL(fileURLWithPath: ProcessInfo.processInfo.environment["CADO_PROJECT_ROOT"] ?? packagedRoot ?? inferred.path).standardizedFileURL
            dataRoot = root.appendingPathComponent("desktop/build")
        }
        NSApp.setActivationPolicy(.regular)
        createWindows()
        createMenu()
        NSApp.activate(ignoringOtherApps: true)
        launchBackend()
        if CommandLine.arguments.contains("--request-accessibility") {
            // Explicit local launch option for one-time permission recovery.
            // The operating system still owns the grant and authentication.
            macControl.promptPermission()
        }
        UNUserNotificationCenter.current().delegate = self
        if !distribution { UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in } }
        poll = Timer.scheduledTimer(withTimeInterval: 4, repeats: true) { [weak self] _ in self?.pollNotifications() }
    }
    func web(in window: NSWindow) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = webDataStore
        config.userContentController.add(self, name: "cado")
        let content = window.contentView!
        let view = WKWebView(frame: content.bounds, configuration: config)
        view.autoresizingMask = [.width, .height]
        view.navigationDelegate = self
        view.uiDelegate = self
        content.addSubview(view)
        return view
    }
    func createWindows() {
        mainWindow = NSWindow(contentRect: NSRect(x:0,y:0,width:1180,height:790), styleMask:[.titled,.closable,.miniaturizable,.resizable], backing:.buffered, defer:false)
        mainWindow.delegate = self; mainWindow.title = "Cado"; mainWindow.center(); mainWeb = web(in: mainWindow)
        if !companionOnly { mainWindow.makeKeyAndOrderFront(nil) }
        mainWeb.loadHTMLString("<html><body style='font-family:-apple-system;background:#f5f8ed;color:#36583b;display:grid;place-items:center;height:90vh'><div><h1>🥑 Cado is waking up…</h1><p>Starting your private local workspace.</p></div></body></html>", baseURL:nil)
        companion = NSPanel(contentRect: NSRect(x:0,y:0,width:290,height:420), styleMask:[.titled,.closable,.nonactivatingPanel], backing:.buffered, defer:false)
        companion.delegate = self; companion.title = "Cado companion"; companion.level = .floating; companion.isMovableByWindowBackground = true
        companion.hidesOnDeactivate = false
        companion.collectionBehavior = [.canJoinAllSpaces,.fullScreenAuxiliary]
        companionWeb = web(in: companion)
        companionWeb.loadHTMLString("<html><body style='font-family:-apple-system;background:#e9f2dd;color:#36583b;text-align:center;padding:30px'><h1>🥑</h1><p>Cado is waking up…</p></body></html>", baseURL:nil)
        if let screen = NSScreen.main { companion.setFrameOrigin(NSPoint(x:screen.visibleFrame.maxX - 315,y:screen.visibleFrame.minY + 40)) }
        if companionOnly { showCompanion() }
    }
    func windowWillClose(_ notification: Notification) {
        if let window = notification.object as? NSWindow {
            if window === mainWindow { voiceEngine.cancel(for: mainWeb) }
            if window === companion { voiceEngine.cancel(for: companionWeb) }
        }
    }
    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        voiceEngine.cancel(for: webView)
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        voiceEngine.cancel(for: webView); webView.reload()
    }
    func isLocalPage(_ url: URL) -> Bool {
        url.scheme == base.scheme && url.host == base.host && url.port == base.port
    }
    func openSourceLink(_ action: WKNavigationAction) {
        guard action.navigationType == .linkActivated, let url = action.request.url,
              url.scheme == "https", url.host != nil, url.user == nil, url.password == nil else { return }
        NSWorkspace.shared.open(url)
    }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        if isLocalPage(url) || url.absoluteString == "about:blank" {
            decisionHandler(.allow)
        } else {
            if action.targetFrame?.isMainFrame != false { openSourceLink(action) }
            decisionHandler(.cancel)
        }
    }
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        openSourceLink(action)
        return nil
    }
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        guard frame.isMainFrame, let url = frame.request.url, isLocalPage(url) else { completionHandler(); return }
        let alert = NSAlert(); alert.messageText = "Cado"; alert.informativeText = message
        alert.addButton(withTitle:"OK")
        alert.beginSheetModal(for:webView.window ?? mainWindow) { _ in completionHandler() }
    }
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        guard frame.isMainFrame, let url = frame.request.url, isLocalPage(url) else { completionHandler(false); return }
        let alert = NSAlert(); alert.messageText = "Confirm action"; alert.informativeText = message
        alert.addButton(withTitle:"Cancel"); alert.addButton(withTitle:"Confirm")
        alert.beginSheetModal(for:webView.window ?? mainWindow) { response in completionHandler(response == .alertSecondButtonReturn) }
    }
    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String,
                 defaultText: String?, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        guard frame.isMainFrame, let url = frame.request.url, isLocalPage(url) else { completionHandler(nil); return }
        let alert = NSAlert(); alert.messageText = "Cado"; alert.informativeText = prompt
        let field = NSTextField(frame:NSRect(x:0,y:0,width:300,height:24)); field.stringValue = defaultText ?? ""
        alert.accessoryView = field; alert.window.initialFirstResponder = field
        alert.addButton(withTitle:"Save"); alert.addButton(withTitle:"Cancel")
        alert.beginSheetModal(for:webView.window ?? mainWindow) { response in
            completionHandler(response == .alertFirstButtonReturn ? field.stringValue : nil)
        }
    }
    func createMenu() {
        let mainMenu = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu(title: "Cado")
        let quitItem = NSMenuItem(title: "Quit Cado", action: #selector(quit), keyEquivalent: "q")
        quitItem.target = self
        appMenu.addItem(quitItem)
        appItem.submenu = appMenu
        mainMenu.addItem(appItem)
        NSApp.mainMenu = mainMenu

        status = NSStatusBar.system.statusItem(withLength:NSStatusItem.squareLength); status.button?.title = "🥑"
        let menu = NSMenu()
        for (title,action) in [("Open Cado",#selector(showMain)),("Show companion",#selector(showCompanion)),("Hide companion",#selector(hideCompanion)),("Reconnect backend",#selector(reconnectBackend)),("Quit Cado",#selector(quit))] {
            let item = menu.addItem(withTitle:title, action:action, keyEquivalent:""); item.target = self
        }
        status.menu = menu
    }
    func launchBackend() {
        let python = distribution ? Bundle.main.resourceURL!.appendingPathComponent("runtime/bin/python3.13") : root.appendingPathComponent(".venv/bin/python")
        guard FileManager.default.isExecutableFile(atPath:python.path) else { showError(distribution ? "Bundled Python is missing or damaged. Verify the download and reinstall Cado." : "Python environment missing. See README desktop setup."); return }
        let backendDirectory = root.appendingPathComponent("backend")
        guard FileManager.default.fileExists(atPath:backendDirectory.appendingPathComponent("app/main.py").path) else { showError("Backend resources are missing. Reinstall Cado or repair the development setup."); return }
        do {
            try FileManager.default.createDirectory(at:dataRoot,withIntermediateDirectories:true,attributes: distribution ? [.posixPermissions:0o700] : nil)
        } catch { showError("Could not create Cado’s application data directory. Check folder access."); return }
        let process = Process(); process.executableURL = python
        process.arguments = ["-m","uvicorn","app.main:app","--host","127.0.0.1","--port",String(port),"--no-access-log","--timeout-graceful-shutdown","3"]
        process.currentDirectoryURL = backendDirectory
        var env = ProcessInfo.processInfo.environment
        if distribution {
            // Public installs never inherit developer credentials, test modes,
            // arbitrary PYTHONPATH or an existing checkout's database.
            let permittedEnvironment = Set(["HOME","USER","LOGNAME","TMPDIR","LANG","LC_ALL","LC_CTYPE","__CF_USER_TEXT_ENCODING"])
            env = env.filter { permittedEnvironment.contains($0.key) }
            env["HOME"] = FileManager.default.homeDirectoryForCurrentUser.path
            env["CADO_DISTRIBUTION"] = "1"
            env["CADO_DB_PATH"] = dataRoot.appendingPathComponent("cado.db").path
            env["CADO_WORKSPACE"] = dataRoot.appendingPathComponent("workspace").path
            env["CADO_PROJECTS_ROOT"] = FileManager.default.homeDirectoryForCurrentUser.path
            env["CADO_SEARXNG_URL"] = "http://127.0.0.1:8889"
            env["CADO_SEARCH_DIR"] = dataRoot.appendingPathComponent("search").path
            env["CADO_MANAGED_SEARCH_PORT"] = "8889"
            env["CADO_SEARCH_PROJECT"] = "cado-alpha-search"
            env["PLAYWRIGHT_BROWSERS_PATH"] = dataRoot.appendingPathComponent("browser").path
            let browserOrigins = dataRoot.appendingPathComponent("browser-origins.txt")
            if let origins = try? String(contentsOf:browserOrigins,encoding:.utf8), origins.utf8.count <= 4096 {
                env["CADO_BROWSER_ALLOWED_ORIGINS"] = origins.components(separatedBy:.newlines).map { $0.trimmingCharacters(in:.whitespaces) }.filter { !$0.isEmpty }.joined(separator:",")
            }
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
            env["PYTHONNOUSERSITE"] = "1"; env["PYTHONDONTWRITEBYTECODE"] = "1"
        } else {
            env["CADO_DB_PATH"] = env["CADO_DB_PATH"] ?? backendDirectory.appendingPathComponent("cado.db").path
        }
        env["CADO_LOCAL_TOKEN"] = token; env["CADO_DESKTOP_MODE"] = "1"; env["CADO_PARENT_PID"] = String(ProcessInfo.processInfo.processIdentifier)
        env["PYTHONUNBUFFERED"] = "1"; process.environment = env
        let logPath = dataRoot.appendingPathComponent("backend.log").path
        if !FileManager.default.fileExists(atPath:logPath) { FileManager.default.createFile(atPath:logPath, contents:nil, attributes: distribution ? [.posixPermissions:0o600] : nil) }
        guard let log = FileHandle(forWritingAtPath:logPath) else { showError("Cannot write startup log at \(logPath)."); return }
        log.seekToEndOfFile()
        let message = "\n[Cado] Starting local backend at \(Date())\n"
        log.write(Data(message.utf8))
        process.standardOutput = log; process.standardError = log
        do { try process.run(); backend = process; startupBegan = Date(); waitForBackend() } catch { showError("Backend failed to launch: \(error.localizedDescription). See \(logPath)") }
    }
    func request(_ path:String, done:@escaping(Data?,Int?)->Void) {
        var req = URLRequest(url:base.appendingPathComponent(path)); req.setValue(token,forHTTPHeaderField:"X-Cado-Token")
        req.timeoutInterval = 2
        URLSession.shared.dataTask(with:req) { data,response,_ in
            let code = (response as? HTTPURLResponse)?.statusCode
            done(code == 200 ? data : nil, code)
        }.resume()
    }
    func waitForBackend() {
        if Date().timeIntervalSince(startupBegan) > startupTimeout { startupFailed("Backend health check timed out after 15 seconds."); return }
        if let backend = backend, !backend.isRunning {
            startupFailed("The backend exited during startup (status \(backend.terminationStatus)). Another Cado or development server may own the database.")
            return
        }
        request("api/health") { [weak self] data,code in DispatchQueue.main.async {
            guard let self = self else { return }
            if data != nil { self.loadPages() }
            else if code == 401 || code == 403 { self.startupFailed("The backend rejected the desktop session (HTTP \(code!)).") }
            else { DispatchQueue.main.asyncAfter(deadline:.now()+0.4) { self.waitForBackend() } }
        } }
    }
    func startupFailed(_ reason:String) {
        if let backend = backend, backend.isRunning { backend.terminate() }
        showError("\(reason) See \(dataRoot.appendingPathComponent("backend.log").path). Quit Cado and relaunch.")
    }
    func loadPages() {
        macControl.start(base: base, token: token, diagnosticsURL: dataRoot.appendingPathComponent("mac-permission-status.json"))
        backendReady = true
        let cookie = HTTPCookie(properties:[.domain:"127.0.0.1",.path:"/",.name:"cado_session",.value:token,.expires:Date().addingTimeInterval(86400), HTTPCookiePropertyKey("HttpOnly"):"TRUE", HTTPCookiePropertyKey("SameSite"):"Strict"])!
        for (view,url) in [(mainWeb!,base),(companionWeb!,base.appending(queryItems:[URLQueryItem(name:"companion",value:"1")]))] {
            view.configuration.websiteDataStore.httpCookieStore.setCookie(cookie) { view.load(URLRequest(url:url)) }
        }
        request("api/settings") { [weak self] data,_ in
            guard let self = self, let data = data, let value = try? JSONSerialization.jsonObject(with:data) as? [String:Any] else { return }
            guard value["companion_visible"] as? Bool == true else { return }
            self.request("api/profile") { profileData,_ in
                guard let profileData = profileData, let profile = try? JSONSerialization.jsonObject(with:profileData) as? [String:Any], profile["onboarded"] as? Bool == true else { return }
                DispatchQueue.main.async { self.companion.orderFront(nil) }
            }
        }
    }
    func pollNotifications() {
        if backendReady && backend?.isRunning == false && !terminating {
            backendReady = false
            if !automaticRestartUsed { automaticRestartUsed = true; launchBackend() }
            else { showError("The backend stopped again. Use Reconnect backend from the Cado menu when ready.") }
            return
        }
        request("api/notifications/desktop") { [weak self] data,_ in
            guard let self = self, let data = data, let notices = try? JSONSerialization.jsonObject(with:data) as? [[String:Any]] else { return }
            let newest = notices.compactMap { $0["id"] as? Int }.max() ?? 0
            guard let previous = self.cursor else { self.cursor = newest; return }
            self.cursor = max(previous,newest)
            let fresh = notices.filter { ($0["id"] as? Int ?? 0) > previous }
            guard !fresh.isEmpty else { return }
                for notice in fresh where notice["deliver"] as? Bool == true {
                    let content = UNMutableNotificationContent(); content.title = notice["title"] as? String ?? "Cado"; content.body = notice["body"] as? String ?? ""
                    if let taskID = notice["task_id"] as? String { content.userInfo = ["task_id":taskID] }
                    UNUserNotificationCenter.current().add(UNNotificationRequest(identifier:"cado-\(notice["id"] ?? 0)",content:content,trigger:nil))
                }
        }
    }
    func userNotificationCenter(_ center:UNUserNotificationCenter,didReceive response:UNNotificationResponse,withCompletionHandler completionHandler:@escaping()->Void) {
        let task = response.notification.request.content.userInfo["task_id"] as? String
        DispatchQueue.main.async { self.open(task.map { "?task=" + ($0.addingPercentEncoding(withAllowedCharacters:.urlQueryAllowed) ?? "") } ?? "?tasks=1") }
        completionHandler()
    }
    func userContentController(_ controller:WKUserContentController,didReceive message:WKScriptMessage) {
        guard message.frameInfo.isMainFrame,
              let url = message.frameInfo.request.url, isLocalPage(url),
              let action = message.body as? String else { return }
        if action.hasPrefix("voice_engine:"), let view = message.webView,
           let data = String(action.dropFirst("voice_engine:".count)).data(using: .utf8),
           data.count < 16384, let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            voiceEngine.handle(json, from: view)
        }
        else if action == "mac_stop_all" { macControl.interrupt() }
        else if action == "mac_permission" { macControl.promptPermission() }
        else if action == "mac_settings" { macControl.openAccessibilitySettings() }
        else if action == "voice_stop_all" { voiceEngine.cancelAll() }
        else if action == "hide" { hideCompanion() }
        else if action == "show_companion" { showCompanion() }
        else if action == "tasks" { open("?tasks=1") }
        else if action.hasPrefix("task:"), let id = UUID(uuidString: String(action.dropFirst(5))) { open("?task=" + id.uuidString.lowercased()) }
        else if action == "voice" { open("?voice=1") }
        else if action == "notification_status" { reportNotificationStatus() }
        else if action == "notification_permission" {
            UNUserNotificationCenter.current().requestAuthorization(options:[.alert,.sound]) { [weak self] _,_ in self?.reportNotificationStatus() }
        }
        else if action == "credential:groq" {
            let provider = String(action.dropFirst(11))
            let alert = NSAlert()
            alert.messageText = "Connect AI Engine"
            alert.informativeText = "Enter your provider key. It will be stored privately by Cado's local backend."
            alert.addButton(withTitle:"Save key"); alert.addButton(withTitle:"Cancel")
            let field = NSSecureTextField(frame:NSRect(x:0,y:0,width:310,height:24))
            field.placeholderString = "API key"
            alert.accessoryView = field
            alert.window.initialFirstResponder = field
            alert.beginSheetModal(for:mainWindow) { result in
                guard result == .alertFirstButtonReturn else { field.stringValue = ""; return }
                let key = field.stringValue.trimmingCharacters(in:.whitespacesAndNewlines)
                field.stringValue = ""
                var request = URLRequest(url:self.base.appendingPathComponent("api/providers/\(provider)/credential"))
                request.httpMethod = "PUT"
                request.setValue(self.token,forHTTPHeaderField:"X-Cado-Token")
                request.setValue("application/json",forHTTPHeaderField:"Content-Type")
                request.httpBody = try? JSONSerialization.data(withJSONObject:["key":key])
                request.timeoutInterval = 5
                URLSession.shared.dataTask(with:request) { _,response,_ in
                    let saved = (response as? HTTPURLResponse)?.statusCode == 200
                    let state = saved ? "configured" : "error"
                    let detail = saved ? "Key saved privately. Test connection to verify access." : "Could not save key. Check the raw credential and local storage permissions."
                    let result = ["provider":provider,"state":state,"message":detail]
                    guard let data = try? JSONSerialization.data(withJSONObject:result), let json = String(data:data,encoding:.utf8) else { return }
                    DispatchQueue.main.async { self.mainWeb.evaluateJavaScript("window.dispatchEvent(new CustomEvent('cado-credential-result', {detail: \(json)}))", completionHandler:nil) }
                }.resume()
            }
        }
        else if action == "reconnect_backend" { reconnectBackend() }
        else if action.hasPrefix("export:"), action.utf8.count <= 2_000_000 {
            let payload = Data(action.dropFirst(7).utf8)
            guard let item = try? JSONSerialization.jsonObject(with:payload) as? [String:String],
                  let name = item["name"], let text = item["text"] else { return }
            let panel = NSSavePanel()
            panel.nameFieldStringValue = URL(fileURLWithPath:name).lastPathComponent
            panel.canCreateDirectories = true
            panel.beginSheetModal(for:mainWindow) { result in
                if result == .OK, let destination = panel.url {
                    do { try text.write(to:destination, atomically:true, encoding:.utf8) }
                    catch { self.showError("Could not save the selected export.") }
                }
            }
        }
        else if action.hasPrefix("prompt:") {
            var components = URLComponents(url:base,resolvingAgainstBaseURL:false)!
            components.queryItems = [URLQueryItem(name:"prompt",value:String(action.dropFirst(7)))]
            if let url = components.url { mainWeb.load(URLRequest(url:url)); showMain() }
        }
        else { open("") }
    }
    func open(_ suffix:String) { mainWeb.load(URLRequest(url:URL(string:base.absoluteString+suffix)!)); showMain() }
    func reportNotificationStatus() {
        UNUserNotificationCenter.current().getNotificationSettings { settings in
            let allowed = settings.authorizationStatus == .authorized || settings.authorizationStatus == .provisional
            let state = allowed ? "Allowed" : settings.authorizationStatus == .denied ? "Denied in macOS Settings" : "Not determined"
            DispatchQueue.main.async { self.mainWeb.evaluateJavaScript("window.dispatchEvent(new CustomEvent('cado-notification-status', {detail: '\(state)'}))", completionHandler:nil) }
        }
    }
    @objc func showMain() { mainWindow.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps:true) }
    @objc func showCompanion() {
        companion.makeKeyAndOrderFront(nil)
        companion.makeFirstResponder(companionWeb)
    }
    @objc func hideCompanion() { voiceEngine.cancel(for: companionWeb); companion.orderOut(nil) }
    @objc func reconnectBackend() { if backend?.isRunning == true { loadPages(); return }; automaticRestartUsed = false; launchBackend() }
    @objc func quit() { NSApp.terminate(nil) }
    func showError(_ text:String) { let alert = NSAlert(); alert.messageText = "Cado could not start"; alert.informativeText = text; alert.beginSheetModal(for:mainWindow) { _ in } }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool { false }
    func applicationShouldHandleReopen(_ sender:NSApplication, hasVisibleWindows flag:Bool)->Bool { showMain(); return true }
    func applicationWillTerminate(_ notification:Notification) {
        voiceEngine.cancelAll(); macControl.stop(); terminating = true
        poll?.invalidate(); terminationSignal?.cancel()
        // Do not block AppKit waiting for a backend that is waiting for WebKit's
        // event streams to disconnect. Parent-PID monitoring and bounded server
        // shutdown finish the child once this process and its WebKit views exit.
        mainWeb?.stopLoading(); companionWeb?.stopLoading()
        if let backend = backend, backend.isRunning { backend.terminate() }
    }
}
@main
struct CadoMain {
    static func main() {
        let app = NSApplication.shared
        let delegate = CadoApp()
        app.delegate = delegate
        app.run()
    }
}
