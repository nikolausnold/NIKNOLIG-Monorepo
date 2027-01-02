import Foundation

// Data export and account deletion against this app's own backend (`GET /v1/account/export`, `DELETE /v1/account`),
// shared by both iOS targets (compiled into each app; no shared data or runtime state). Mirrors the Android
// `AccountManagement.kt`. Both routes are authenticated only by the account token of this app; the backend rejects
// tokens of the other app, so an account of one app can never be exported or deleted through the other.

enum AccountBackendResult: Equatable {
    case success(Data)
    case notConfigured
    case unauthorized
    /// The backend reports that account deletion is not enabled; nothing was deleted.
    case unavailable
    case rateLimited
    case serverError
    case tlsError
    case timedOut
    case networkError
    case failed

    var message: String {
        switch self {
        case .success: return "Die Anfrage war erfolgreich."
        case .notConfigured: return "Die Kontoverwaltung ist in dieser Version nicht konfiguriert."
        case .unauthorized: return "Die Anmeldung ist abgelaufen oder ungültig. Bitte erneut anmelden."
        case .unavailable: return "Die Kontolöschung ist derzeit nicht verfügbar. Es wurde nichts gelöscht."
        case .rateLimited: return "Zu viele Anfragen. Bitte später erneut versuchen."
        case .serverError: return "Der Dienst ist vorübergehend nicht verfügbar. Bitte später erneut versuchen."
        case .tlsError: return "Die sichere Verbindung zum Dienst konnte nicht aufgebaut werden."
        case .timedOut: return "Der Dienst antwortet nicht rechtzeitig. Bitte später erneut versuchen."
        case .networkError: return "Keine Verbindung zum Dienst. Bitte Netzwerk prüfen."
        case .failed: return "Die Anfrage ist fehlgeschlagen. Bitte später erneut versuchen."
        }
    }
}

private final class AccountBackendNoRedirectDelegate: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

struct AccountBackendClient {
    static let deleteConfirmation = "DELETE_ACCOUNT"
    static let maxResponseBytes = 4 * 1024 * 1024

    let origin: URL?
    private let session: URLSession

    /// `protocolClasses` lets tests answer requests without a network; production uses the system stack only.
    init(origin: URL?, protocolClasses: [AnyClass]? = nil) {
        self.origin = origin
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 10
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.urlCache = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        if let protocolClasses { configuration.protocolClasses = protocolClasses }
        session = URLSession(configuration: configuration, delegate: AccountBackendNoRedirectDelegate(),
                             delegateQueue: nil)
    }

    var isConfigured: Bool { origin?.scheme?.lowercased() == "https" && origin?.host?.isEmpty == false }

    /// The body is the backend's export document of this app's data for this account.
    func export(accessToken: String) async -> AccountBackendResult {
        let result = await call("GET", "/v1/account/export", accessToken: accessToken, body: nil)
        guard case .success(let data) = result else { return result }
        let object = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        return object != nil ? result : .failed
    }

    /// Success is reported only when the backend confirms the deletion explicitly.
    func delete(accessToken: String) async -> AccountBackendResult {
        let body = try? JSONSerialization.data(withJSONObject: ["confirm": Self.deleteConfirmation])
        let result = await call("DELETE", "/v1/account", accessToken: accessToken, body: body)
        guard case .success(let data) = result else { return result }
        let status = ((try? JSONSerialization.jsonObject(with: data)) as? [String: Any])?["status"] as? String
        return status == "deleted" ? result : .failed
    }

    private func call(_ method: String, _ path: String, accessToken: String, body: Data?) async -> AccountBackendResult {
        guard isConfigured, let origin, var components = URLComponents(url: origin, resolvingAgainstBaseURL: false)
        else { return .notConfigured }
        let base = components.path.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        components.path = base.isEmpty ? path : "/" + base + path
        components.query = nil
        components.fragment = nil
        guard let url = components.url else { return .notConfigured }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("Bearer \(accessToken)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        do {
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse else { return .failed }
            switch http.statusCode {
            case 200:
                return data.count <= Self.maxResponseBytes ? .success(data) : .failed
            case 401, 403: return .unauthorized
            case 429: return .rateLimited
            case 503: return Self.errorCode(data) == "ACCOUNT_DELETION_UNAVAILABLE" ? .unavailable : .serverError
            case 500...599: return .serverError
            default: return .failed
            }
        } catch let error as URLError {
            switch error.code {
            case .timedOut: return .timedOut
            case .secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate,
                 .serverCertificateHasUnknownRoot, .serverCertificateNotYetValid, .clientCertificateRejected,
                 .appTransportSecurityRequiresSecureConnection:
                return .tlsError
            default: return .networkError
            }
        } catch {
            return .failed
        }
    }

    private static func errorCode(_ data: Data) -> String? {
        let object = (try? JSONSerialization.jsonObject(with: Data(data.prefix(8_192)))) as? [String: Any]
        return (object?["error"] as? [String: Any])?["code"] as? String
    }
}

/// One JSON document with the account record, the backend data of this app area and the metadata of the export.
enum AccountExport {
    static func document(app: String, exportedAt: Date, account: [String: Any], backend: Data) -> Data? {
        guard let backendObject = (try? JSONSerialization.jsonObject(with: backend)) as? [String: Any] else { return nil }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let document: [String: Any] = [
            "app": app,
            "exportedAt": formatter.string(from: exportedAt),
            "account": account,
            "backend": backendObject,
        ]
        return try? JSONSerialization.data(withJSONObject: document, options: [.prettyPrinted, .sortedKeys])
    }

    static func fileName(app: String) -> String { "\(app)-account-export.json" }
}

struct AccountExportFile: Equatable {
    let data: Data
    let fileName: String
}

enum AccountExportOutcome: Equatable {
    case ready(AccountExportFile)
    case signedOut
    case failed(String)
}

enum AccountDeletionOutcome: Equatable {
    /// The backend confirmed the deletion and all local account data of this app was removed.
    case deleted
    case signedOut
    /// Nothing was deleted; the session and local data are unchanged.
    case failed(String)
}
