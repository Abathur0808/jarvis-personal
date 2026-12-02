import Foundation
import Security

struct MobileError: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}
struct CloudTurnFailure: LocalizedError {
    let code: String
    let reference: String
    let partial: Bool
    init(_ event:[String:Any]) {
        code = event["code"] as? String ?? "internal"
        let ref = event["reference"] as? String ?? ""
        reference = ref.range(of:"^[a-f0-9]{12}$",options:.regularExpression) != nil ? ref : ""
        partial = event["partial"] as? Bool == true
    }
    var errorDescription: String? {
        let messages = [
            "quota":"El proveedor de IA alcanzó su límite de solicitudes o tokens.",
            "provider_auth":"La autorización del proveedor de IA falló.",
            "provider_http":"El proveedor de IA devolvió un error.",
            "timeout":"La operación cloud agotó el tiempo de espera.",
            "network":"El servidor perdió la conexión con un servicio externo.",
            "provider":"El proveedor no completó la respuesta.",
            "storage":"Falló una operación de almacenamiento.",
            "session":"HTTP 401: la autorización del dispositivo venció.",
            "internal":"El servidor no completó el turno."
        ]
        return (messages[code] ?? messages["internal"]!) +
            (partial ? " Respuesta parcial; no se reenviará automáticamente." : "") +
            (reference.isEmpty ? "" : " Referencia: "+reference)
    }
}
private struct Credential: Codable {
    let token: String
    let uid: String
}
private enum Vault {
    static let service = "cl.jarvis.personal.mobile.cloud"
    static var query: [String: Any] { [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: service,
        kSecAttrAccount as String: "device-v1"
    ] }
    static func load() -> Credential? {
        var q = query
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data else { return nil }
        return try? JSONDecoder().decode(Credential.self, from: data)
    }
    static func save(_ value: Credential) throws {
        let data = try JSONEncoder().encode(value)
        let attributes = [kSecValueData as String: data,
                          kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly] as [String: Any]
        let status = SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
        if status == errSecItemNotFound {
            var q = query
            attributes.forEach { q[$0.key] = $0.value }
            guard SecItemAdd(q as CFDictionary, nil) == errSecSuccess else {
                throw MobileError("No se pudo guardar la vinculación en Keychain.")
            }
        } else if status != errSecSuccess { throw MobileError("Keychain no disponible.") }
    }
    static func clear() { SecItemDelete(query as CFDictionary) }
}

private final class NoRedirect: NSObject, URLSessionTaskDelegate, Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

@MainActor
final class CloudClient {
    static let origin = "https://jarvis-personal.chilecentral.cloudapp.azure.com"
    private var credential = Vault.load()
    private var generation = 0
    var linked: Bool { credential != nil }
    private let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.httpShouldSetCookies = false
        c.httpCookieStorage = nil
        c.urlCache = nil
        c.timeoutIntervalForRequest = 30
        c.timeoutIntervalForResource = 90
        return URLSession(configuration: c, delegate: NoRedirect(), delegateQueue: nil)
    }()
    func unlink() {
        generation += 1
        credential = nil
        Vault.clear()
    }
    private func request(_ path: String, method: String = "GET", body: Data? = nil,
                         mime: String = "application/json", auth: Credential? = nil) async throws -> (Data, HTTPURLResponse) {
        let epoch = generation
        let url = URL(string: Self.origin + path)!
        var r = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: path == "/health" ? 6 : 30)
        r.httpMethod = method
        r.httpBody = body
        if body != nil { r.setValue(mime, forHTTPHeaderField: "Content-Type") }
        if let auth { r.setValue("Bearer " + auth.token, forHTTPHeaderField: "Authorization") }
        let (data, response) = try await session.data(for: r)
        guard epoch == generation, !Task.isCancelled else { throw MobileError("Operación cancelada.") }
        guard let http = response as? HTTPURLResponse, http.url == url else { throw MobileError("Respuesta cloud inválida.") }
        guard data.count <= 5 * 1024 * 1024 else { throw MobileError("Respuesta demasiado grande.") }
        if http.statusCode == 401, let auth, auth.token == credential?.token { unlink() }
        guard (200..<300).contains(http.statusCode) else {
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"] as? String
            throw MobileError("HTTP \(http.statusCode)" + (detail.map { ": " + String($0.prefix(200)) } ?? ""))
        }
        return (data,http)
    }
    private func object(_ data: Data) throws -> [String: Any] {
        guard let value = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw MobileError("Respuesta inválida.") }
        return value
    }
    private func require() throws -> Credential {
        guard let credential else { throw MobileError("Vincula tu cuenta primero.") }
        return credential
    }
    private func checked(_ data: Data, _ auth: Credential) throws -> [String: Any] {
        let value = try object(data)
        guard value["user_id"] as? String == auth.uid else { throw MobileError("La identidad cloud no coincide.") }
        return value
    }
    func health() async throws -> [String: Any] {
        let (data, _) = try await request("/health")
        let value = try object(data)
        guard value["ok"] as? Bool == true, value["mode"] as? String == "cloud" else { throw MobileError("Cloud no disponible.") }
        return ["online":true,"linked":linked]
    }
    func pair(_ code: String) async throws -> [String: Any] {
        guard credential == nil else { throw MobileError("Desvincula la cuenta anterior primero.") }
        guard code.range(of: "^[A-Za-z0-9_-]{43}$", options: .regularExpression) != nil else { throw MobileError("Código inválido.") }
        let body = try JSONSerialization.data(withJSONObject: ["code":code,"name":"JARVIS iPhone"])
        let (data, _) = try await request("/device/pair", method:"POST", body:body)
        return try await acceptCredential(data)
    }
    func googleAvailable() async throws {
        guard !linked else { throw MobileError("Desvincula la cuenta anterior primero.") }
        _ = try await health()
        do {
            let (data, _) = try await request("/auth/mobile/status")
            let value = try object(data)
            guard value["available"] as? Bool == true, value["version"] as? Int == 1 else { throw MobileError("Acceso móvil no habilitado.") }
        } catch { throw MobileError("Inicio con Google todavía no habilitado en el servidor. Usa el código del portal de Azure.") }
    }
    func googleExchange(code:String,verifier:String) async throws -> [String:Any] {
        guard !linked else { throw MobileError("Desvincula la cuenta anterior primero.") }
        let body = try JSONSerialization.data(withJSONObject:["code":code,"verifier":verifier])
        let (data, _) = try await request("/auth/mobile/exchange",method:"POST",body:body)
        return try await acceptCredential(data)
    }
    private func acceptCredential(_ data:Data) async throws -> [String:Any] {
        let value = try object(data)
        guard let token = value["device_token"] as? String, token.range(of: "^d_[A-Za-z0-9_-]{43}$", options: .regularExpression) != nil,
              let uid = value["user_id"] as? String, uid.range(of:"^g_[a-f0-9]{64}$",options:.regularExpression) != nil else { throw MobileError("Vinculación inválida.") }
        let candidate = Credential(token:token,uid:uid)
        let (snapshot, _) = try await request("/device/snapshot",auth:candidate)
        let verified = try checked(snapshot,candidate)
        try Vault.save(candidate)
        credential = candidate
        return verified
    }
    func snapshot() async throws -> [String: Any] {
        let auth = try require()
        let (data, _) = try await request("/device/snapshot",auth:auth)
        return try checked(data,auth)
    }
    func chat(_ text: String) async throws -> [String: Any] {
        let auth = try require()
        guard !text.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty, text.count <= 8000 else { throw MobileError("Texto inválido.") }
        let body = try JSONSerialization.data(withJSONObject:["message":text])
        let (data, _) = try await request("/device/chat/stream",method:"POST",body:body,auth:auth)
        guard let raw = String(data:data,encoding:.utf8) else { throw MobileError("Respuesta ilegible.") }
        var final: [String: Any]?
        for line in raw.split(separator:"\n") {
            let event = try object(Data(line.utf8))
            if event["type"] as? String == "error" {
                // Older servers omit identity on generic errors; never use
                // their untrusted text as diagnostics.
                if let owner = event["user_id"] as? String, owner != auth.uid {
                    throw MobileError("Identidad de respuesta inválida.")
                }
                let failure = CloudTurnFailure(event)
                if failure.code == "session",auth.token == credential?.token { unlink() }
                throw failure
            }
            guard event["user_id"] as? String == auth.uid else { throw MobileError("Identidad de respuesta inválida.") }
            if event["type"] as? String == "done" { final = event }
        }
        guard let final, let reply = final["reply"] as? String, !reply.isEmpty else { throw MobileError("Respuesta cloud incompleta; revisa el historial antes de repetir.") }
        return ["reply":reply,"provider":final["provider"] as? String ?? "cloud","user_id":auth.uid]
    }
    struct LiveReply: Sendable {
        let text: String
        let provider: String
    }
    // Existing authenticated NDJSON route: consume fragments as they arrive.
    func chatLive(_ text:String,onFragment:(String)->Void) async throws -> LiveReply {
        let auth = try require()
        let epoch = generation
        guard !text.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty,text.count <= 8000 else { throw MobileError("Texto inválido.") }
        let url = URL(string:Self.origin+"/device/chat/stream")!
        var request = URLRequest(url:url,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:60)
        request.httpMethod = "POST"
        request.httpBody = try JSONSerialization.data(withJSONObject:["message":text])
        request.setValue("application/json",forHTTPHeaderField:"Content-Type")
        request.setValue("Bearer "+auth.token,forHTTPHeaderField:"Authorization")
        let (bytes,response) = try await session.bytes(for:request)
        guard epoch == generation,let http = response as? HTTPURLResponse,http.url == url else { throw MobileError("Respuesta cloud inválida.") }
        if http.statusCode == 401,auth.token == credential?.token { unlink() }
        guard http.statusCode == 200 else { throw MobileError("HTTP \(http.statusCode): Chat Live no disponible.") }
        guard http.value(forHTTPHeaderField:"Content-Type")?.lowercased().hasPrefix("application/x-ndjson") == true else {
            throw MobileError("Formato de respuesta Live inválido.")
        }
        var line = Data()
        var total = 0
        var final:LiveReply?
        for try await byte in bytes {
            try Task.checkCancellation()
            guard epoch == generation else { throw MobileError("Sesión modificada.") }
            total += 1
            guard total <= 5*1024*1024,line.count <= 1024*1024 else { throw MobileError("Respuesta Live demasiado grande.") }
            if byte != 10 { line.append(byte);continue }
            if line.isEmpty { continue }
            let event = try object(line)
            line.removeAll(keepingCapacity:true)
            if event["type"] as? String == "error" {
                // Older servers omit identity on generic errors; never use
                // their untrusted text as diagnostics.
                if let owner = event["user_id"] as? String, owner != auth.uid {
                    throw MobileError("Identidad de respuesta inválida.")
                }
                let failure = CloudTurnFailure(event)
                if failure.code == "session",auth.token == credential?.token { unlink() }
                throw failure
            }
            guard event["user_id"] as? String == auth.uid else { throw MobileError("Identidad de respuesta inválida.") }
            switch event["type"] as? String {
            case "fragment":
                if let fragment = event["text"] as? String,!fragment.isEmpty { onFragment(fragment) }
            case "done":
                guard let reply = event["reply"] as? String,!reply.isEmpty else { throw MobileError("Respuesta Live vacía.") }
                final = LiveReply(text:reply,provider:event["provider"] as? String ?? "cloud")
            default: break
            }
            if let final { return final }
        }
        throw MobileError("Respuesta Live incompleta. Revisa el historial antes de repetir.")
    }
    func dailyBrief() async throws -> String {
        let auth = try require()
        let (data, _) = try await request("/device/brief",auth:auth)
        let value = try checked(data,auth)
        guard let reply = value["reply"] as? String,!reply.isEmpty,reply.count <= 4000 else {
            throw MobileError("Informe diario inválido.")
        }
        return reply
    }
    func voiceStatus() async throws -> [String: Any] {
        let auth = try require()
        let (data, _) = try await request("/device/voice/status",auth:auth)
        return try checked(data,auth)
    }
    func transcribe(_ audio: Data,mime:String = "audio/mp4") async throws -> String {
        let auth = try require()
        guard !audio.isEmpty, audio.count <= 2*1024*1024 else { throw MobileError("Grabación inválida.") }
        let (data, _) = try await request("/device/voice/stt",method:"POST",body:audio,mime:mime,auth:auth)
        let value = try checked(data,auth)
        guard let text = value["text"] as? String, !text.isEmpty else { throw MobileError("No se reconoció voz.") }
        return text
    }
    func synthesize(_ text: String) async throws -> Data {
        let auth = try require()
        guard !text.isEmpty, text.count <= 1200 else { throw MobileError("Texto demasiado largo para la prueba de voz.") }
        let body = try JSONSerialization.data(withJSONObject:["text":text])
        let (data, http) = try await request("/device/voice/tts",method:"POST",body:body,auth:auth)
        guard let mime = http.value(forHTTPHeaderField:"Content-Type"), ["audio/wav","audio/mpeg"].contains(mime.split(separator:";").first.map(String.init) ?? ""), !data.isEmpty else {
            throw MobileError("Fish no devolvió audio reproducible.")
        }
        return data
    }
}
