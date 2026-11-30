import SwiftUI
import WebKit
import Foundation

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
        config.userContentController.add(context.coordinator, name: "jarvis")
        let view = WKWebView(frame: .zero, configuration: config)
        view.isOpaque = false
        view.backgroundColor = .black
        view.scrollView.bounces = false
        view.navigationDelegate = context.coordinator
        context.coordinator.webView = view
        if let directory = Bundle.module.resourceURL?.appendingPathComponent("Web"),
           FileManager.default.fileExists(atPath: directory.appendingPathComponent("index.html").path) {
            let index = directory.appendingPathComponent("index.html")
            context.coordinator.entry = index
            view.loadFileURL(index, allowingReadAccessTo: directory)
        } else {
            view.loadHTMLString("<body style='background:black;color:white'>Interfaz no compilada.</body>", baseURL: nil)
        }
        return view
    }
    func updateUIView(_ uiView: WKWebView, context: Context) {}
    static func dismantleUIView(_ uiView: WKWebView, coordinator: Coordinator) {
        uiView.configuration.userContentController.removeScriptMessageHandler(forName: "jarvis")
        coordinator.pending?.cancel()
        uiView.navigationDelegate = nil
    }

    @MainActor
    final class Coordinator: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
        weak var webView: WKWebView?
        var entry: URL?
        var pending: Task<Void, Never>?

        func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            let url = navigationAction.request.url
            decisionHandler(url == entry || url?.absoluteString == "about:blank" ? .allow : .cancel)
        }

        func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.name == "jarvis", message.frameInfo.isMainFrame,
                  let entry, message.frameInfo.request.url == entry,
                  message.body as? String == "health", pending == nil else { return }
            pending = Task { [weak self] in
                var state = "offline"
                do {
                    let url = URL(string: "https://jarvis-personal.go.altare.global/health")!
                    var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10)
                    request.httpMethod = "GET"
                    let session = URLSession(configuration: .ephemeral)
                    defer { session.finishTasksAndInvalidate() }
                    let (data, response) = try await session.data(for: request)
                    if let http = response as? HTTPURLResponse, http.statusCode == 200,
                       http.url == url,
                       let object = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                       object["ok"] as? Bool == true, object["mode"] as? String == "cloud" {
                        state = "online"
                    }
                } catch {}
                guard !Task.isCancelled, let self else { return }
                self.pending = nil
                self.webView?.evaluateJavaScript("window.dispatchEvent(new CustomEvent('jarvis-cloud',{detail:'\(state)'}))", completionHandler: nil)
            }
        }
    }
}
