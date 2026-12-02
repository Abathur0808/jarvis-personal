import SwiftUI
import WebKit
import Foundation
import UIKit
import AVFoundation

@main
struct JarvisMobileApp: App {
    var body: some Scene {
        WindowGroup {
            MobileSurface()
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
        if let directory = Bundle.module.resourceURL?.appendingPathComponent("Web"),
           FileManager.default.fileExists(atPath:directory.appendingPathComponent("index.html").path) {
            let index = directory.appendingPathComponent("index.html")
            context.coordinator.entry = index
            view.loadFileURL(index,allowingReadAccessTo:directory)
        } else {
            view.loadHTMLString("<body style='background:black;color:white'>Interfaz no compilada.</body>",baseURL:nil)
        }
        return view
    }
    func updateUIView(_ uiView: WKWebView,context:Context) {}
    static func dismantleUIView(_ uiView:WKWebView,coordinator:Coordinator) {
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
        let googleAuth = MobileGoogleAuth()
        var pending:Task<Void,Never>?
        private var observer:NSObjectProtocol?
        private var interruptionObserver:NSObjectProtocol?
        private var voiceTask:Task<Void,Never>?
        private var voicePhase = "off"
        private var previousIdleTimer = false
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
            pending?.cancel()
            voiceTask?.cancel()
            audio.reset()
        }
        private func setVoicePhase(_ phase:String) {
            voicePhase = phase
            emit("jarvis-voice-mode",["mode":phase])
        }
        private func startVoice(_ wake:Bool) {
            previousIdleTimer = UIApplication.shared.isIdleTimerDisabled
            UIApplication.shared.isIdleTimerDisabled = true
            setVoicePhase(wake ? "armed" : "active")
            voiceTask = Task { [weak self] in
                guard let self else { return }
                defer {
                    self.audio.reset()
                    UIApplication.shared.isIdleTimerDisabled = self.previousIdleTimer
                    self.voiceTask = nil
                    self.setVoicePhase("off")
                }
                do { try await self.voiceLoop(wake:wake) }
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
            if command == "voiceStop" {
                voiceTask?.cancel()
                audio.reset()
                emit("jarvis-reply",["id":id,"ok":true,"value":[:]])
                return
            }
            if command == "voiceStart" {
                guard pending == nil,voiceTask == nil,cloud.linked,
                      UIApplication.shared.applicationState == .active,
                      value == "wake" || value == "direct" else {
                    emit("jarvis-reply",["id":id,"ok":false,"error":"Vincula tu cuenta y detén cualquier captura antes de activar la voz."])
                    return
                }
                audio.reset()
                startVoice(value == "wake")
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
