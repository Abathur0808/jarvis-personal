import SwiftUI
import WebKit
import Foundation
import UIKit
import AVFoundation

// Use an ordinary main-actor mailbox rather than SwiftUI @State.
// Newer SDK macro expansion may reference LazyState, missing on iOS 18.
// Buffer a cold-launch request until the native coordinator exists.
@MainActor
private enum LiveShortcutInbox {
    private static weak var coordinator: MobileSurface.Coordinator?
    private static var pending: UUID?

    static func receive(_ url: URL) {
        guard url.absoluteString == "cl.jarvis.personal.mobile://live"
              || url.absoluteString == "cl.jarvis.personal.mobile://live/" else { return }
        let request = UUID()
        if let coordinator {
            coordinator.requestShortcut(request)
        } else {
            pending = request
        }
    }

    static func attach(_ value: MobileSurface.Coordinator) {
        coordinator = value
        if let request = pending {
            pending = nil
            value.requestShortcut(request)
        }
    }

    static func detach(_ value: MobileSurface.Coordinator) {
        if coordinator === value { coordinator = nil }
    }
}

@main
struct JarvisMobileApp: App {
    var body: some Scene {
        WindowGroup {
            MobileSurface()
                .onOpenURL { url in
                    Task { @MainActor in LiveShortcutInbox.receive(url) }
                }
                .preferredColorScheme(.dark)
                .background(Color.black.ignoresSafeArea())
        }
    }
}

struct MobileSurface: UIViewRepresentable {
    func makeCoordinator() -> Coordinator { Coordinator() }
    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.add(context.coordinator, name:"jarvis")
        let view = WKWebView(frame:.zero,configuration:config)
        view.isOpaque = false
        view.backgroundColor = .black
        view.scrollView.bounces = false
        view.navigationDelegate = context.coordinator
        context.coordinator.webView = view
        context.coordinator.audio.signal = { [weak coordinator = context.coordinator] state,level in
            coordinator?.emit("jarvis-audio", ["state":state,"level":level])
        }
        context.coordinator.duplex.signal = { [weak coordinator = context.coordinator] state,level in
            coordinator?.emit("jarvis-audio", ["state":state,"level":level])
        }
        if let directory = Bundle.module.resourceURL?.appendingPathComponent("Web"),
           FileManager.default.fileExists(atPath:directory.appendingPathComponent("index.html").path) {
            let index = directory.appendingPathComponent("index.html")
            context.coordinator.entry = index
            view.loadFileURL(index,allowingReadAccessTo:directory)
        } else {
            view.loadHTMLString("<body style='background:black;color:white'>Interfaz no compilada.</body>",baseURL:nil)
        }
        LiveShortcutInbox.attach(context.coordinator)
        return view
    }
    func updateUIView(_ uiView: WKWebView,context:Context) {}
    static func dismantleUIView(_ uiView:WKWebView,coordinator:Coordinator) {
        LiveShortcutInbox.detach(coordinator)
        coordinator.cancel()
        uiView.configuration.userContentController.removeScriptMessageHandler(forName:"jarvis")
        uiView.navigationDelegate = nil
    }
    @MainActor
    final class Coordinator:NSObject,WKScriptMessageHandler,WKNavigationDelegate {
        weak var webView:WKWebView?
        var entry:URL?
        let cloud = CloudClient()
        let audio = NativeAudio()
        let duplex = DuplexAudio()
        private var liveTurn:Task<Void,Error>?
        let googleAuth = MobileGoogleAuth()
        var pending:Task<Void,Never>?
        private var observer:NSObjectProtocol?
        private var interruptionObserver:NSObjectProtocol?
        private var voiceTask:Task<Void,Never>?
        private var voicePhase = "off"
        private var previousIdleTimer = false
        private var shortcutReady = false
        private var lastShortcut: UUID?
        private var shortcutTask: Task<Void,Never>?
        override init() {
            super.init()
            observer = NotificationCenter.default.addObserver(forName:UIApplication.didEnterBackgroundNotification,object:nil,queue:.main) { [weak self] _ in
                Task { @MainActor [weak self] in self?.cancel() }
            }
            interruptionObserver = NotificationCenter.default.addObserver(forName:AVAudioSession.interruptionNotification,object:nil,queue:.main) { [weak self] note in
                let began = (note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt) == AVAudioSession.InterruptionType.began.rawValue
                if began { Task { @MainActor [weak self] in self?.cancel() } }
            }
        }
        func cancel() {
            shortcutTask?.cancel()
            pending?.cancel()
            voiceTask?.cancel()
            liveTurn?.cancel()
            duplex.stop()
            audio.reset()
        }
        private func setVoicePhase(_ phase:String) {
            voicePhase = phase
            emit("jarvis-voice-mode",["mode":phase])
        }
        func requestShortcut(_ request:UUID?) {
            guard let request,request != lastShortcut else { return }
            lastShortcut = request
            guard voiceTask == nil,shortcutTask == nil else { return }
            shortcutTask = Task { [weak self] in
                guard let self else { return }
                defer { self.shortcutTask = nil }
                do {
                    // Wait for foreground activation and for the Web UI to
                    // finish its initial authenticated status/snapshot calls.
                    let deadline = ProcessInfo.processInfo.systemUptime + 20
                    while !self.shortcutReady || self.pending != nil
                        || UIApplication.shared.applicationState != .active {
                        try Task.checkCancellation()
                        guard ProcessInfo.processInfo.systemUptime < deadline else {
                            throw MobileError("No se pudo preparar la activación Live.")
                        }
                        try await Task.sleep(for:.milliseconds(80))
                    }
                    guard self.voiceTask == nil else { return }
                    guard self.cloud.linked else { throw MobileError("Vincula tu cuenta antes de activar Live.") }
                    guard !self.audio.isRecording,!self.audio.isPlaying else {
                        throw MobileError("Detén la captura o reproducción manual primero.")
                    }
                    _ = try await self.cloud.health()
                    let status = try await self.cloud.voiceStatus()
                    try Task.checkCancellation()
                    guard status["stt_configured"] as? Bool == true,
                          status["tts_configured"] as? Bool == true else {
                        throw MobileError("Verifica Groq y Fish Audio.")
                    }
                    guard self.voiceTask == nil,self.pending == nil,
                          !self.audio.isRecording,!self.audio.isPlaying,
                          UIApplication.shared.applicationState == .active else { return }
                    self.audio.reset()
                    self.startVoice(false,live:true,greeting:true)
                } catch {
                    if !Task.isCancelled {
                        self.emit("jarvis-voice-error",["message":error.localizedDescription])
                    }
                }
            }
        }
        private func startVoice(_ wake:Bool,live:Bool = false,greeting:Bool = false) {
            previousIdleTimer = UIApplication.shared.isIdleTimerDisabled
            UIApplication.shared.isIdleTimerDisabled = true
            setVoicePhase(wake ? "armed" : "active")
            voiceTask = Task { [weak self] in
                guard let self else { return }
                defer {
                    self.duplex.stop()
                    self.audio.reset()
                    UIApplication.shared.isIdleTimerDisabled = self.previousIdleTimer
                    self.voiceTask = nil
                    self.setVoicePhase("off")
                }
                do {
                    if live { try await self.liveLoop(wake:wake,greeting:greeting) }
                    else { try await self.voiceLoop(wake:wake) }
                }
                catch {
                    if !Task.isCancelled {
                        self.emit("jarvis-voice-error",["message":error.localizedDescription])
                    }
                }
            }
        }
        private func captureUtterance() async throws -> Data? {
            try Task.checkCancellation()
            try await audio.start(automatic:true)
            while audio.isRecording { try await Task.sleep(for:.milliseconds(80)) }
            try Task.checkCancellation()
            guard audio.hadSpeech else { return nil }
            return try audio.captureData()
        }
        private func voiceLoop(wake:Bool) async throws {
            if wake { _ = try await audio.prepareLocalSpeech() }
            var armed = wake
            var missedLocal = 0
            while !Task.isCancelled {
                guard UIApplication.shared.applicationState == .active else { return }
                setVoicePhase(armed ? "armed" : "active")
                guard let data = try await captureUtterance() else {
                    if !armed && wake { armed = true }
                    else if !wake { return }
                    continue
                }
                var prompt = ""
                if armed {
                    // Standby never invokes remote transcription. Only a matching
                    // local wake phrase may open a conversation.
                    let local:String
                    do {
                        local = try await audio.localTranscript()
                        missedLocal = 0
                    } catch {
                        try Task.checkCancellation()
                        missedLocal += 1
                        if missedLocal >= 3 { throw error }
                        continue
                    }
                    try Task.checkCancellation()
                    let normalized = local.folding(options:[.diacriticInsensitive,.caseInsensitive],locale:Locale(identifier:"es-CL"))
                    guard let match = normalized.range(of:#"\b(yarbis|jarvis|yarvis|jarbis)\b"#,options:.regularExpression) else { continue }
                    prompt = String(normalized[match.upperBound...]).trimmingCharacters(in:CharacterSet.whitespacesAndNewlines.union(.punctuationCharacters))
                    armed = false
                    setVoicePhase("active")
                    if prompt.isEmpty { continue }
                } else {
                    audio.signal?("processing",0)
                    prompt = try await cloud.transcribe(data).trimmingCharacters(in:.whitespacesAndNewlines)
                    try Task.checkCancellation()
                    if prompt.isEmpty { continue }
                }
                audio.signal?("thinking",0)
                emit("jarvis-voice-message",["role":"user","text":prompt])
                let result = try await cloud.chat(prompt)
                try Task.checkCancellation()
                guard let reply = result["reply"] as? String,!reply.isEmpty else { throw MobileError("Respuesta vacía.") }
                emit("jarvis-voice-message",["role":"assistant","text":reply,"provider":result["provider"] as? String ?? "cloud"])
                // The authenticated TTS endpoint accepts at most 1200 characters.
                // Keep chunks short enough for its response size limit and wait
                // for playback before reopening the microphone (no echo loop).
                var remaining = reply[...]
                while !remaining.isEmpty {
                    try Task.checkCancellation()
                    let limit = remaining.index(remaining.startIndex,offsetBy:min(240,remaining.count))
                    let head = remaining[..<limit]
                    let cut = limit == remaining.endIndex ? limit : (head.lastIndex(where:{$0.isWhitespace || $0.isPunctuation}).map { remaining.index(after:$0) } ?? limit)
                    let chunk = String(remaining[..<cut]).trimmingCharacters(in:.whitespacesAndNewlines)
                    remaining = remaining[cut...]
                    if chunk.isEmpty { continue }
                    // The server rate-limits TTS requests. Respect its interval.
                    audio.signal?("thinking",0)
                    let bytes = try await cloud.synthesize(chunk)
                    try Task.checkCancellation()
                    try audio.play(bytes)
                    while audio.isPlaying { try await Task.sleep(for:.milliseconds(80)) }
                    if !remaining.isEmpty { try await Task.sleep(for:.seconds(2)) }
                }
            }
        }
        // Reuse the local-only wake path before opening the duplex microphone.
        private func awaitWake() async throws -> String {
            _ = try await audio.prepareLocalSpeech()
            setVoicePhase("armed")
            var failures = 0
            while !Task.isCancelled {
                guard UIApplication.shared.applicationState == .active else { throw CancellationError() }
                guard let _ = try await captureUtterance() else { continue }
                let text:String
                do { text = try await audio.localTranscript();failures = 0 }
                catch {
                    try Task.checkCancellation()
                    failures += 1
                    if failures >= 3 { throw error }
                    continue
                }
                try Task.checkCancellation()
                if let match = text.range(of:#"\b(yarbis|jarvis|yarvis|jarbis)\b"#,options:[.regularExpression,.caseInsensitive]) {
                    let prompt = String(text[match.upperBound...]).trimmingCharacters(in:CharacterSet.whitespacesAndNewlines.union(.punctuationCharacters))
                    audio.reset()
                    return prompt
                }
            }
            throw CancellationError()
        }

        private func liveLoop(wake:Bool,greeting:Bool = false) async throws {
            duplex.onBargeIn = { [weak self] in self?.liveTurn?.cancel() }
            defer { duplex.onBargeIn = nil;liveTurn?.cancel();liveTurn = nil;duplex.stop() }
            repeat {
                var prompt = wake ? try await awaitWake() : ""
                try Task.checkCancellation()
                setVoicePhase("active")
                try await duplex.start()
                if greeting && prompt.isEmpty {
                    // Fetch live facts in parallel with the short spoken greeting.
                    duplex.beginResponse()
                    let welcome = Task {
                        async let report = self.cloud.dailyBrief()
                        try await self.playWelcomeChunk("A su servicio, señor.")
                        let reply: String
                        do { reply = try await report }
                        catch {
                            try Task.checkCancellation()
                            reply = "No pude obtener el informe actualizado. Estoy escuchando."
                        }
                        var remaining = reply.trimmingCharacters(in:.whitespacesAndNewlines)
                        while !remaining.isEmpty {
                            try Task.checkCancellation()
                            let limit = remaining.index(remaining.startIndex,offsetBy:min(220,remaining.count))
                            let head = remaining[..<limit]
                            let cut = limit == remaining.endIndex ? limit : (head.lastIndex(where:{$0.isWhitespace || $0.isPunctuation}).map{remaining.index(after:$0)} ?? limit)
                            let chunk = String(remaining[..<cut]).trimmingCharacters(in:.whitespacesAndNewlines)
                            remaining = String(remaining[cut...]).trimmingCharacters(in:.whitespacesAndNewlines)
                            if !chunk.isEmpty { try await self.playWelcomeChunk(chunk) }
                        }
                    }
                    liveTurn = welcome
                    do { try await welcome.value }
                    catch {
                        if Task.isCancelled { welcome.cancel();throw CancellationError() }
                        if !duplex.interrupted {
                            emit("jarvis-voice-error",["message":"No se pudo reproducir el saludo. Live sigue escuchando."])
                        }
                    }
                    liveTurn = nil
                    duplex.finishResponse()
                }
                var deadline = ProcessInfo.processInfo.systemUptime + 30
                var recoveries = 0
                while !Task.isCancelled {
                    guard UIApplication.shared.applicationState == .active else { return }
                    if !duplex.isRunning {
                        // Only rebuild outside an active cloud turn. Never
                        // replay a question automatically; it may be saved.
                        let diagnostic = duplex.diagnostic
                        guard recoveries < 2 else { throw MobileError("Live se detuvo tras dos recuperaciones: "+diagnostic) }
                        recoveries += 1
                        duplex.signal?("reconnecting",0)
                        print("[JARVIS-LIVE] recuperación \(recoveries)/2: \(diagnostic)")
                        try await duplex.start()
                        deadline = ProcessInfo.processInfo.systemUptime + 30
                        continue
                    }
                    if prompt.isEmpty {
                        if let data = duplex.takeUtterance() {
                            duplex.signal?("processing",0)
                            do {
                                prompt = try await transcribeLive(data).trimmingCharacters(in:.whitespacesAndNewlines)
                            } catch {
                                try Task.checkCancellation()
                                if error.localizedDescription == "No se reconoció voz." {
                                    duplex.listen()
                                    deadline = ProcessInfo.processInfo.systemUptime + 30
                                    continue
                                }
                                throw error
                            }
                            try Task.checkCancellation()
                            if prompt.isEmpty {
                                duplex.listen()
                                deadline = ProcessInfo.processInfo.systemUptime + 30
                                continue
                            }
                        } else {
                            if !duplex.inUtterance && ProcessInfo.processInfo.systemUptime > deadline { break }
                            try await Task.sleep(for:.milliseconds(40))
                            continue
                        }
                    }
                    let question = prompt
                    prompt = ""
                    emit("jarvis-voice-message",["role":"user","text":question])
                    duplex.beginResponse()
                    let turn = Task { try await self.speakLive(question) }
                    liveTurn = turn
                    do { try await turn.value }
                    catch {
                        if Task.isCancelled { turn.cancel();throw CancellationError() }
                        if !duplex.interrupted {
                            // Keep Live available after a recoverable failed
                            // turn; never repeat a possibly persisted request.
                            guard cloud.linked,duplex.isRunning,
                                  UIApplication.shared.applicationState == .active else { throw error }
                            if error.localizedDescription.contains("Identidad") { throw error }
                            let detail = error is URLError
                                ? "Conexión interrumpida. No se reenviará el turno automáticamente."
                                : error.localizedDescription
                            emit("jarvis-voice-error",["message":detail])
                            duplex.listen()
                        }
                    }
                    liveTurn = nil
                    duplex.finishResponse()
                    deadline = ProcessInfo.processInfo.systemUptime + 30
                }
                duplex.stop()
            } while wake && !Task.isCancelled
        }

        @MainActor
        private final class FragmentQueue {
            var pieces:[String] = []
            var done = false
            var result:CloudClient.LiveReply?
            var error:Error?
            // At most one prepared clip ahead of playback. Synthesis is serial
            // and never competes with a second TTS request for the cloud slot.
            var prepared:Data?
            var synthesisDone = false
            var synthesisError:Error?
        }
        private var lastLiveTTSStart = -100.0

        private func speakLive(_ question:String) async throws {
            let queue = FragmentQueue()
            let producer = Task {
                defer { queue.done = true }
                do {
                    queue.result = try await cloud.chatLive(question) { fragment in
                        queue.pieces.append(fragment)
                    }
                } catch { queue.error = error }
            }
            // Separate serial synthesis from playback, retaining just one
            // ready WAV. The next request can run while the speaker is active.
            let synthesizer = Task {
                defer { queue.synthesisDone = true }
                do {
                    var remaining = ""
                    var sawText = false
                    while true {
                        try Task.checkCancellation()
                        guard !duplex.interrupted else { throw CancellationError() }
                        guard duplex.isRunning else { throw MobileError("Audio Live detenido durante respuesta: "+duplex.diagnostic) }
                        if queue.prepared != nil {
                            try await Task.sleep(for:.milliseconds(25))
                            continue
                        }
                        if remaining.isEmpty {
                            if !queue.pieces.isEmpty {
                                remaining = queue.pieces.removeFirst().trimmingCharacters(in:.whitespacesAndNewlines)
                                if remaining.isEmpty { continue }
                                sawText = true
                            } else if queue.done {
                                if let error = queue.error { throw error }
                                guard let result = queue.result else { throw MobileError("Respuesta Live incompleta.") }
                                if sawText { break }
                                remaining = result.text.trimmingCharacters(in:.whitespacesAndNewlines)
                                sawText = true
                                if remaining.isEmpty { break }
                            } else {
                                try await Task.sleep(for:.milliseconds(25))
                                continue
                            }
                        }
                        // Preserve the quick first fragment. Coalesce already
                        // available later short fragments, reducing TTS calls.
                        if sawText && lastLiveTTSStart > 0 {
                            while remaining.count < 160,let next = queue.pieces.first,
                                  remaining.count + next.count + 1 <= 220 {
                                remaining += " " + queue.pieces.removeFirst()
                            }
                        }
                        let limit = remaining.index(remaining.startIndex,offsetBy:min(220,remaining.count))
                        let head = remaining[..<limit]
                        let cut = limit == remaining.endIndex ? limit : (head.lastIndex(where:{$0.isWhitespace || $0.isPunctuation}).map{remaining.index(after:$0)} ?? limit)
                        let chunk = String(remaining[..<cut]).trimmingCharacters(in:.whitespacesAndNewlines)
                        remaining = String(remaining[cut...]).trimmingCharacters(in:.whitespacesAndNewlines)
                        if chunk.isEmpty { continue }
                        let bytes = try await synthesizeLiveChunk(chunk)
                        try Task.checkCancellation()
                        guard !duplex.interrupted else { throw CancellationError() }
                        queue.prepared = bytes
                    }
                } catch { queue.synthesisError = error }
            }
            defer { producer.cancel();synthesizer.cancel();queue.prepared = nil }
            while !queue.synthesisDone || queue.prepared != nil {
                try Task.checkCancellation()
                guard !duplex.interrupted else { throw CancellationError() }
                guard duplex.isRunning else { throw MobileError("Audio Live detenido durante respuesta: "+duplex.diagnostic) }
                guard let bytes = queue.prepared else {
                    try await Task.sleep(for:.milliseconds(20))
                    continue
                }
                // Free the single look-ahead slot immediately, allowing the
                // next synthesis to begin during this clip's playback.
                queue.prepared = nil
                try duplex.play(bytes)
                while duplex.isPlaying {
                    try Task.checkCancellation()
                    guard !duplex.interrupted else { throw CancellationError() }
                    guard duplex.isRunning else { throw MobileError("Audio Live detenido durante reproducción: "+duplex.diagnostic) }
                    try await Task.sleep(for:.milliseconds(20))
                }
            }
            try Task.checkCancellation()
            if let error = queue.synthesisError { throw error }
            if let error = queue.error { throw error }
            guard let result = queue.result else { throw MobileError("Respuesta Live incompleta.") }
            emit("jarvis-voice-message",["role":"assistant","text":result.text,"provider":result.provider])
        }

        private func playWelcomeChunk(_ text:String) async throws {
            let bytes = try await synthesizeLiveChunk(text)
            try Task.checkCancellation()
            guard !duplex.interrupted else { throw CancellationError() }
            try duplex.play(bytes)
            while duplex.isPlaying {
                try Task.checkCancellation()
                guard !duplex.interrupted else { throw CancellationError() }
                try await Task.sleep(for:.milliseconds(20))
            }
        }

        private func transcribeLive(_ data:Data) async throws -> String {
            // After barge-in a cancelled prefetch might still occupy the
            // server's per-account voice slot. Retry only the explicit local
            // busy rejection (not provider quota errors or ambiguous failures).
            for attempt in 0...4 {
                try Task.checkCancellation()
                do { return try await cloud.transcribe(data,mime:"audio/wav") }
                catch {
                    try Task.checkCancellation()
                    guard attempt < 4,error.localizedDescription.hasPrefix("HTTP 429: Otra operación de voz") else { throw error }
                    try await Task.sleep(for:.milliseconds(500))
                }
            }
            throw MobileError("No se pudo transcribir el audio Live.")
        }

        private func synthesizeLiveChunk(_ text:String) async throws -> Data {
            // Preserve the server's 2-second per-account TTS start interval.
            let delay = 2.15 - (ProcessInfo.processInfo.systemUptime-lastLiveTTSStart)
            if delay > 0 { try await Task.sleep(for:.milliseconds(Int(delay*1000)+1)) }
            try Task.checkCancellation()
            guard !duplex.interrupted else { throw CancellationError() }
            guard duplex.isRunning else { throw MobileError("Audio Live detenido antes de sintetizar: "+duplex.diagnostic) }
            lastLiveTTSStart = ProcessInfo.processInfo.systemUptime
            let bytes = try await cloud.synthesize(text)
            try Task.checkCancellation()
            return bytes
        }

        func emit(_ event:String,_ value:[String:Any]) {
            guard let data = try? JSONSerialization.data(withJSONObject:value,options:[.fragmentsAllowed]),
                  let json = String(data:data,encoding:.utf8) else { return }
            let encoded = Data(json.utf8).base64EncodedString()
            webView?.evaluateJavaScript("window.dispatchEvent(new CustomEvent('\(event)',{detail:JSON.parse(new TextDecoder().decode(Uint8Array.from(atob('\(encoded)'),c=>c.charCodeAt(0))))}))",completionHandler:nil)
        }
        func webView(_ webView:WKWebView,decidePolicyFor navigationAction:WKNavigationAction) async -> WKNavigationActionPolicy {
            let url = navigationAction.request.url
            if let url, url.absoluteString == "about:blank" { return .allow }
            guard let url, url.isFileURL, let entry, url.standardizedFileURL == entry.standardizedFileURL else { return .cancel }
            return .allow
        }
        private var didShowStartupFailure = false
        private func showStartupFailure(_ message: String) {
            guard !didShowStartupFailure else { return }
            didShowStartupFailure = true
            webView?.loadHTMLString("<html><meta name='viewport' content='width=device-width,initial-scale=1'><body style='background:#03060d;color:#9dccff;font:16px system-ui;padding:32px 20px'>JARVIS · "+message+"</body></html>",baseURL:nil)
        }
        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            showStartupFailure("No se pudo cargar la interfaz (WKNavigation).")
        }
        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            showStartupFailure("No se pudo abrir el recurso local (WKProvisional).")
        }
        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            showStartupFailure("El proceso gráfico de WebKit se detuvo. Cierra y abre la app.")
        }
        func userContentController(_ controller:WKUserContentController,didReceive message:WKScriptMessage) {
            guard message.name == "jarvis",message.frameInfo.isMainFrame,let entry,
                  message.frameInfo.request.url?.standardizedFileURL == entry.standardizedFileURL,
                  let raw = message.body as? String,raw.utf8.count <= 40000,
                  let data = raw.data(using:.utf8),
                  let object = try? JSONSerialization.jsonObject(with:data) as? [String:Any],
                  let id = object["id"] as? Int,let command = object["command"] as? String else { return }
            let value = object["value"] as? String ?? ""
            if command == "shortcutReady" {
                shortcutReady = true
                emit("jarvis-reply",["id":id,"ok":true,"value":[:]])
                return
            }
            if command == "voiceStop" {
                shortcutTask?.cancel()
                voiceTask?.cancel()
                liveTurn?.cancel()
                duplex.stop()
                audio.reset()
                emit("jarvis-reply",["id":id,"ok":true,"value":[:]])
                return
            }
            if command == "voiceStart" {
                guard pending == nil,voiceTask == nil,shortcutTask == nil,cloud.linked,
                      UIApplication.shared.applicationState == .active,
                      ["wake","direct","live","liveWake"].contains(value) else {
                    emit("jarvis-reply",["id":id,"ok":false,"error":"Vincula tu cuenta y detén cualquier captura antes de activar la voz."])
                    return
                }
                audio.reset()
                startVoice(value == "wake" || value == "liveWake",live:value == "live" || value == "liveWake",greeting:value == "live" || value == "liveWake")
                emit("jarvis-reply",["id":id,"ok":true,"value":[:]])
                return
            }
            if voiceTask != nil {
                emit("jarvis-reply",["id":id,"ok":false,"error":"Detén el modo conversación antes de usar controles manuales."])
                return
            }
            if command == "stop" {
                do {
                    if audio.isRecording { _ = try audio.finish() } else { audio.stopPlayback() }
                    audio.signal?(audio.hasCapture ? "recorded" : "idle",0)
                    emit("jarvis-reply",["id":id,"ok":true,"value":["recorded":audio.hasCapture]])
                } catch { emit("jarvis-reply",["id":id,"ok":false,"error":error.localizedDescription]) }
                return
            }
            // Independent operations: a failing health request must never block audio or Safari.
            if command == "portal" || command == "health" || command == "google" {
                Task { [weak self] in
                    guard let self else { return }
                    do {
                        let result = try await self.execute(command,value)
                        self.emit("jarvis-reply",["id":id,"ok":true,"value":result])
                    } catch {
                        self.emit("jarvis-reply",["id":id,"ok":false,"error":error.localizedDescription])
                    }
                }
                return
            }
            guard pending == nil else {
                emit("jarvis-reply",["id":id,"ok":false,"error":"Hay otra operación en curso."])
                return
            }
            pending = Task { [weak self] in
                guard let self else { return }
                defer { self.pending = nil }
                do {
                    let result = try await self.execute(command,value)
                    guard !Task.isCancelled else { throw MobileError("Operación cancelada.") }
                    self.emit("jarvis-reply",["id":id,"ok":true,"value":result])
                } catch {
                    if command == "finish" || command == "speak" || command == "transcribe" { self.audio.signal?(self.audio.hasCapture ? "recorded" : "idle",0) }
                    self.emit("jarvis-reply",["id":id,"ok":false,"error":error.localizedDescription])
                }
            }
        }
        private func execute(_ command:String,_ value:String) async throws -> [String:Any] {
            switch command {
            case "health": return try await cloud.health()
            case "snapshot": return try await cloud.snapshot()
            case "pair": return try await cloud.pair(value)
            case "unlink": cloud.unlink();audio.reset();return [:]
            case "google":
                try await cloud.googleAvailable()
                guard let window = webView?.window else { throw MobileError("Ventana no disponible.") }
                let proof = try await googleAuth.authorize(window:window)
                return try await cloud.googleExchange(code:proof.code,verifier:proof.verifier)
            case "portal":
                guard await UIApplication.shared.open(URL(string:CloudClient.origin+"/account/devices")!, options: [:]) else {
                    throw MobileError("No se pudo abrir el portal de cuenta.")
                }
                return [:]
            case "voiceStatus": return try await cloud.voiceStatus()
            case "chat": return try await cloud.chat(value)
            case "record": try await audio.start();return [:]
            case "finish":
                let data = audio.isRecording ? try audio.finish() : try audio.captureData()
                audio.signal?("recorded",0)
                return ["recorded":true,"bytes":data.count]
            case "transcribe":
                let data = try audio.captureData()
                audio.signal?("processing",0)
                defer { audio.signal?("recorded",0) }
                if value == "cloud" {
                    return ["text":try await cloud.transcribe(data),"source":"Groq"]
                }
                if value == "local" {
                    return ["text":try await audio.localTranscript(),"source":"iOS local"]
                }
                return ["recorded":true]
            case "replay": try audio.replay();return [:]
            case "speak": try audio.play(try await cloud.synthesize(value));return [:]
            default: throw MobileError("Operación no disponible.")
            }
        }
    }
}
