import Foundation
import AuthenticationServices
import CryptoKit
import Security
import UIKit

@MainActor
final class MobileGoogleAuth: NSObject, ASWebAuthenticationPresentationContextProviding {
    private var session: ASWebAuthenticationSession?
    private weak var window: UIWindow?
    private static let scheme = "cl.jarvis.personal.mobile"

    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        window ?? ASPresentationAnchor()
    }
    private func base64url(_ data: Data) -> String {
        data.base64EncodedString().replacingOccurrences(of:"+",with:"-").replacingOccurrences(of:"/",with:"_").replacingOccurrences(of:"=",with:"")
    }
    private func secret() throws -> String {
        var bytes = [UInt8](repeating:0,count:32)
        let status = bytes.withUnsafeMutableBytes { buffer in
            SecRandomCopyBytes(kSecRandomDefault,buffer.count,buffer.baseAddress!)
        }
        guard status == errSecSuccess else { throw MobileError("No se pudo iniciar sesión de forma segura.") }
        return base64url(Data(bytes))
    }
    func authorize(window: UIWindow) async throws -> (code:String,verifier:String) {
        guard session == nil else { throw MobileError("Ya hay un inicio de sesión abierto.") }
        self.window = window
        let verifier = try secret()
        let state = try secret()
        let challenge = base64url(Data(SHA256.hash(data:Data(verifier.utf8))))
        var start = URLComponents(string:CloudClient.origin+"/auth/mobile/start")!
        start.queryItems = [URLQueryItem(name:"challenge",value:challenge),URLQueryItem(name:"app_state",value:state)]
        defer { session = nil; self.window = nil }
        let callback: URL = try await withCheckedThrowingContinuation { continuation in
            let auth = ASWebAuthenticationSession(url:start.url!,callbackURLScheme:Self.scheme) { url,error in
                if let url { continuation.resume(returning:url) }
                else { continuation.resume(throwing:error ?? MobileError("Inicio de sesión cancelado.")) }
            }
            auth.presentationContextProvider = self
            auth.prefersEphemeralWebBrowserSession = true
            session = auth
            if !auth.start() {
                session = nil
                continuation.resume(throwing:MobileError("No se pudo abrir Google."))
            }
        }
        guard let parts = URLComponents(url:callback,resolvingAgainstBaseURL:false),
              parts.scheme == Self.scheme,parts.host == "oauth",
              parts.path.isEmpty,parts.fragment == nil,
              let items = parts.queryItems,
              items.count == 2,
              items.filter({$0.name=="state"}).count == 1,
              items.first(where:{$0.name=="state"})?.value == state,
              let code = items.first(where:{$0.name=="code"})?.value,
              code.range(of:"^[A-Za-z0-9_-]{43}$",options:.regularExpression) != nil
        else { throw MobileError("Respuesta de Google inválida.") }
        return (code,verifier)
    }
}
