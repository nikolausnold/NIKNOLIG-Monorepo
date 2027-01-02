import CryptoKit
import Foundation
import Security

// Account service client shared by both iOS targets (compiled into each app; no shared data or runtime state).
// Mirrors the Android flow: password sign-in, registration with e-mail confirmation, password reset through a
// PKCE-protected recovery link, and session renewal. Passwords are used once and never persisted; only the refresh
// token is kept, in a Keychain item that never leaves this device and is private to this app.

enum AccountAuthResult: Equatable {
    case success(accessToken: String, refreshToken: String?)
    case notConfigured
    case invalidCredentials
    case emailNotConfirmed
    case rateLimited
    case serverError
    case tlsError
    case timedOut
    case networkError
    case failed
    case signedUp
    case confirmationResent
    case recoverySent
    case weakPassword
    case invalidEmail
    case alreadyRegistered
    case passwordChanged
    case samePassword
    case credentialStorageFailed
    case requestRejected
    case verifierMismatch
    /// The account service refused this app's own configuration (key, project or provider), not the user's input.
    case configRejected
    /// The account record could not be read as a JSON object.
    case invalidResponse

    var message: String {
        switch self {
        case .success: return "Anmeldung erfolgreich."
        case .signedUp: return "Fast geschafft: Wir haben Ihnen eine E-Mail zur Bestätigung gesendet. Bitte öffnen Sie den Link darin und melden Sie sich danach an."
        case .notConfigured: return "Die Kontoanmeldung ist in dieser Version nicht konfiguriert."
        case .invalidCredentials: return "E-Mail oder Passwort ist nicht korrekt."
        case .emailNotConfirmed: return "Ihre E-Mail-Adresse ist noch nicht bestätigt. Öffnen Sie den Link in der Bestätigungs-E-Mail oder lassen Sie sie erneut senden."
        case .rateLimited: return "Zu viele Anfragen. Bitte warten Sie einen Moment und versuchen Sie es erneut."
        case .serverError: return "Der Kontodienst ist vorübergehend nicht verfügbar. Bitte später erneut versuchen."
        case .tlsError: return "Die sichere Verbindung zum Kontodienst konnte nicht aufgebaut werden."
        case .timedOut: return "Der Kontodienst antwortet nicht rechtzeitig. Bitte später erneut versuchen."
        case .networkError: return "Keine Verbindung zum Kontodienst. Bitte Netzwerk prüfen."
        case .failed: return "Die Anfrage ist fehlgeschlagen. Bitte später erneut versuchen."
        case .confirmationResent: return "Falls ein unbestätigtes Konto zu dieser Adresse existiert, wurde die Bestätigungs-E-Mail erneut gesendet."
        case .recoverySent: return "Falls ein Konto zu dieser Adresse existiert, wurde eine E-Mail zum Zurücksetzen des Passworts gesendet. Öffnen Sie den Link auf diesem Gerät."
        case .weakPassword: return "Das Passwort ist zu schwach. Bitte mindestens \(AccountAuthClient.minimumPasswordLength) Zeichen verwenden."
        case .invalidEmail: return "Bitte geben Sie eine gültige E-Mail-Adresse ein."
        case .alreadyRegistered: return "Zu dieser E-Mail-Adresse existiert bereits ein Konto. Bitte melden Sie sich an oder setzen Sie das Passwort zurück."
        case .passwordChanged: return "Ihr Passwort wurde geändert. Bitte melden Sie sich mit dem neuen Passwort an."
        case .samePassword: return "Das neue Passwort muss sich vom bisherigen unterscheiden."
        case .configRejected: return "Der Kontodienst hat die Konfiguration dieser App abgelehnt. Bitte die App aktualisieren oder den Support kontaktieren."
        case .credentialStorageFailed: return "Die Sitzung konnte nicht sicher auf diesem Gerät gespeichert werden. Bitte versuchen Sie es erneut."
        case .requestRejected: return "Die Anfrage wurde abgelehnt. Bitte später erneut versuchen."
        case .verifierMismatch: return "Der Link passt nicht zu dieser Anfrage."
        case .invalidResponse: return "Der Kontodienst hat eine unerwartete Antwort gesendet."
        }
    }

    /// Transport or server problems that leave a stored session and a pending recovery code worth keeping.
    var isRetryable: Bool {
        [.rateLimited, .serverError, .timedOut, .networkError, .tlsError].contains(self)
    }
}

extension AccountAuthResult: Error {}

/// The account record as read from the account service, or the typed reason it could not be read.
enum AccountRecordResult {
    case record([String: Any])
    case failure(AccountAuthResult)
}

/// Outcome of reading a redirect from the confirmation or recovery e-mail.
enum AccountLink: Equatable {
    case confirmed
    case recovery(code: String)
    case expired
    case invalid

    static func parse(_ url: URL, scheme: String) -> AccountLink? {
        guard url.scheme?.lowercased() == scheme.lowercased(), url.host?.lowercased() == "auth" else { return nil }
        let action = url.path.trimmingCharacters(in: CharacterSet(charactersIn: "/")).lowercased()
        guard action == "confirmed" || action == "recovery" else { return .invalid }
        var parameters: [String: String] = [:]
        for source in [url.query, url.fragment] {
            for pair in (source ?? "").split(separator: "&") {
                let parts = pair.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
                guard parts.count == 2,
                      let key = String(parts[0]).removingPercentEncoding,
                      let value = String(parts[1]).replacingOccurrences(of: "+", with: " ").removingPercentEncoding
                else { continue }
                parameters[key] = value
            }
        }
        let errorCode = parameters["error_code"]
        if errorCode == "otp_expired" || errorCode == "flow_state_expired" { return .expired }
        if parameters["error"] != nil || errorCode != nil { return .invalid }
        if action == "confirmed" { return .confirmed }
        guard let code = parameters["code"], !code.isEmpty, code.count <= 512 else { return .invalid }
        return .recovery(code: code)
    }
}

/// Redirect target of registration and confirmation e-mails. The account service's default template appends session
/// tokens to this target, so it must be an HTTPS page on the backend origin and never this app's custom URL scheme.
enum AccountRedirect {
    static let confirmationPath = "/account/confirmed"

    static func confirmation(origin: URL?) -> String? {
        guard let origin, origin.scheme?.lowercased() == "https", let host = origin.host, !host.isEmpty,
              origin.user == nil, origin.password == nil else { return nil }
        var components = URLComponents()
        components.scheme = "https"
        components.host = host.lowercased()
        components.port = origin.port
        components.path = confirmationPath
        return components.url?.absoluteString
    }

    static func isVerifiedHTTPS(_ value: String) -> Bool {
        guard let url = URL(string: value), url.scheme?.lowercased() == "https", url.host?.isEmpty == false,
              url.user == nil, url.password == nil, url.path == confirmationPath else { return false }
        return true
    }
}

/// PKCE pair: only the challenge leaves the device with the reset request, the verifier stays in the Keychain.
struct PKCEPair {
    let verifier: String
    let challenge: String

    static func create() -> PKCEPair? {
        var bytes = [UInt8](repeating: 0, count: 48)
        guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else { return nil }
        let verifier = base64URL(Data(bytes))
        return PKCEPair(verifier: verifier, challenge: challenge(for: verifier))
    }

    static func challenge(for verifier: String) -> String {
        base64URL(Data(SHA256.hash(data: Data(verifier.utf8))))
    }

    private static func base64URL(_ data: Data) -> String {
        data.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }
}

/// Small Keychain wrapper; items are available only while the device is unlocked and are never synced or backed up.
struct AccountKeychain {
    let service: String

    private func query(_ account: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
    }

    func load(_ account: String) -> String? {
        var request = query(account)
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        guard SecItemCopyMatching(request as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data, let text = String(data: data, encoding: .utf8), !text.isEmpty
        else { return nil }
        return text
    }

    @discardableResult
    func save(_ account: String, _ value: String) -> Bool {
        let data = Data(value.utf8)
        let status = SecItemUpdate(query(account) as CFDictionary, [kSecValueData as String: data] as CFDictionary)
        if status == errSecSuccess { return true }
        guard status == errSecItemNotFound else { return false }
        var request = query(account)
        request[kSecValueData as String] = data
        request[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        return SecItemAdd(request as CFDictionary, nil) == errSecSuccess
    }

    @discardableResult
    func delete(_ account: String) -> Bool {
        let status = SecItemDelete(query(account) as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }
}

/// Refresh token and pending recovery verifier of this app only.
struct AccountCredentialsStore {
    private static let refreshAccount = "refresh_token"
    private static let verifierAccount = "recovery_verifier"
    private static let stagedVerifierAccount = "recovery_verifier_staged"
    private static let pendingDeletionAuthorizationAccount = "pending_deletion_authorization"
    private static let pendingSessionRevocationAccount = "pending_session_revocation"
    private static let verifierLifetime: TimeInterval = 3_600
    private let keychain: AccountKeychain

    init(bundleIdentifier: String) {
        keychain = AccountKeychain(service: bundleIdentifier + ".account")
    }

    var refreshToken: String? { keychain.load(Self.refreshAccount) }
    func saveRefreshToken(_ token: String) -> Bool { keychain.save(Self.refreshAccount, token) }
    @discardableResult
    func clearRefreshToken() -> Bool { keychain.delete(Self.refreshAccount) }

    func saveVerifier(_ verifier: String, now: Date = Date()) -> Bool {
        keychain.save(Self.verifierAccount, "\(Int(now.timeIntervalSince1970))|\(verifier)")
    }

    func stageVerifier(_ verifier: String, now: Date = Date()) -> Bool {
        keychain.save(Self.stagedVerifierAccount, "\(Int(now.timeIntervalSince1970))|\(verifier)")
    }

    func loadVerifier(now: Date = Date(), staged: Bool = false) -> String? {
        let account = staged ? Self.stagedVerifierAccount : Self.verifierAccount
        guard let stored = keychain.load(account) else { return nil }
        let parts = stored.split(separator: "|", maxSplits: 1)
        guard parts.count == 2, let issued = TimeInterval(parts[0]),
              now.timeIntervalSince1970 - issued >= 0, now.timeIntervalSince1970 - issued <= Self.verifierLifetime
        else {
            keychain.delete(account)
            return nil
        }
        return String(parts[1])
    }

    @discardableResult
    func clearVerifier() -> Bool { keychain.delete(Self.verifierAccount) }
    @discardableResult
    func clearStagedVerifier() -> Bool { keychain.delete(Self.stagedVerifierAccount) }

    var pendingDeletionAuthorization: String? { keychain.load(Self.pendingDeletionAuthorizationAccount) }
    @discardableResult
    func savePendingDeletionAuthorization(_ token: String) -> Bool {
        keychain.save(Self.pendingDeletionAuthorizationAccount, token)
    }
    @discardableResult
    func clearPendingDeletionAuthorization() -> Bool {
        keychain.delete(Self.pendingDeletionAuthorizationAccount)
    }

    var pendingSessionRevocation: String? { keychain.load(Self.pendingSessionRevocationAccount) }
    @discardableResult
    func savePendingSessionRevocation(_ token: String) -> Bool {
        keychain.save(Self.pendingSessionRevocationAccount, token)
    }
    @discardableResult
    func clearPendingSessionRevocation() -> Bool {
        keychain.delete(Self.pendingSessionRevocationAccount)
    }

    /// Removes every credential of this app after the account is deleted or the session is ended for good.
    @discardableResult
    func clearAll() -> Bool {
        var success = true
        if !clearRefreshToken() { success = false }
        if !clearVerifier() { success = false }
        if !clearStagedVerifier() { success = false }
        return success
    }
}

private final class AccountNoRedirectDelegate: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

/// Supabase-compatible account service calls over HTTPS with the app's public key.
struct AccountAuthClient {
    static let minimumPasswordLength = 8

    private static let configurationRejections: Set<String> = [
        "invalid_api_key", "no_authorization", "signup_disabled", "email_provider_disabled",
    ]
    private static let credentialRejections: Set<String> = [
        "invalid_credentials", "refresh_token_not_found", "refresh_token_already_used",
        "session_not_found", "session_expired", "bad_jwt", "user_not_found",
    ]

    /// Account fields that belong in a data export; tokens and identities of other providers are left out.
    static let exportUserFields: Set<String> = [
        "id", "email", "phone", "created_at", "updated_at", "last_sign_in_at", "email_confirmed_at",
        "new_email", "app_metadata", "user_metadata",
    ]

    let origin: URL?
    let publicKey: String
    private let session: URLSession

    /// `protocolClasses` lets tests answer requests without a network; production uses the system stack only.
    init(origin: URL?, publicKey: String, protocolClasses: [AnyClass]? = nil) {
        self.origin = origin
        self.publicKey = publicKey
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 10
        configuration.httpCookieStorage = nil
        configuration.urlCache = nil
        if let protocolClasses { configuration.protocolClasses = protocolClasses }
        session = URLSession(configuration: configuration, delegate: AccountNoRedirectDelegate(), delegateQueue: nil)
    }

    var isConfigured: Bool { origin != nil && !publicKey.isEmpty }

    static func inputError(email: String, password: String, confirmation: String) -> String? {
        let trimmed = email.trimmingCharacters(in: .whitespaces)
        if trimmed.isEmpty || password.isEmpty { return "Bitte E-Mail und Passwort eingeben." }
        if trimmed.range(of: "^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", options: .regularExpression) == nil {
            return AccountAuthResult.invalidEmail.message
        }
        if password.count < minimumPasswordLength { return AccountAuthResult.weakPassword.message }
        if password != confirmation { return "Die Passwörter stimmen nicht überein." }
        return nil
    }

    func signIn(email: String, password: String) async -> AccountAuthResult {
        await token("password", ["email": email, "password": password], rejection: .failed, credentialsAnswer: true)
    }

    /// A rejected refresh token maps to `invalidCredentials`; only real transport loss is retryable.
    func refresh(_ refreshToken: String) async -> AccountAuthResult {
        await token("refresh_token", ["refresh_token": refreshToken], rejection: .failed, credentialsAnswer: true)
    }

    /// Redeems the PKCE code from a recovery link; the verifier proves that this app instance asked for it.
    func exchange(code: String, verifier: String) async -> AccountAuthResult {
        await token("pkce", ["auth_code": code, "code_verifier": verifier], rejection: .failed, credentialsAnswer: false)
    }

    func signUp(email: String, password: String, redirectTo: String) async -> AccountAuthResult {
        guard AccountRedirect.isVerifiedHTTPS(redirectTo) else { return .notConfigured }
        return await post("/auth/v1/signup", ["email": email, "password": password], redirectTo: redirectTo,
                   success: .signedUp)
    }

    /// The answer never reveals whether the address exists.
    func resendConfirmation(email: String, redirectTo: String) async -> AccountAuthResult {
        guard AccountRedirect.isVerifiedHTTPS(redirectTo) else { return .notConfigured }
        return await post("/auth/v1/resend", ["type": "signup", "email": email], redirectTo: redirectTo,
                   success: .confirmationResent)
    }

    /// The answer never reveals whether the address exists.
    func recover(email: String, redirectTo: String, challenge: String) async -> AccountAuthResult {
        await post("/auth/v1/recover",
                   ["email": email, "code_challenge": challenge, "code_challenge_method": "s256"],
                   redirectTo: redirectTo, success: .recoverySent, rejection: .requestRejected)
    }

    func changePassword(accessToken: String, newPassword: String) async -> AccountAuthResult {
        await post("/auth/v1/user", ["password": newPassword], method: "PUT", bearer: accessToken,
                   success: .passwordChanged)
    }

    /// Reads the signed-in user's own record for the data export.
    func userRecord(accessToken: String) async -> AccountRecordResult {
        guard isConfigured else { return .failure(.notConfigured) }
        guard let request = makeRequest("/auth/v1/user", query: [], method: "GET", body: [:], bearer: accessToken)
        else { return .failure(.failed) }
        switch await send(request, rejection: .failed, credentialsAnswer: true) {
        case .success(let data):
            guard let object = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
                return .failure(.invalidResponse)
            }
            return .record(object.filter { Self.exportUserFields.contains($0.key) })
        case .failure(let failure):
            return .failure(failure)
        }
    }

    /// Revokes the session server-side; the caller has already forgotten it locally.
    func signOut(accessToken: String) async -> AccountAuthResult {
        await post("/auth/v1/logout", [:], query: [URLQueryItem(name: "scope", value: "local")],
                   bearer: accessToken,
                   success: .success(accessToken: "", refreshToken: nil))
    }

    private func makeRequest(_ path: String, query: [URLQueryItem], method: String, body: [String: String],
                         bearer: String?) -> URLRequest? {
        guard let origin, !publicKey.isEmpty,
              var components = URLComponents(url: origin, resolvingAgainstBaseURL: false)
        else { return nil }
        let base = components.path.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        components.path = base.isEmpty ? path : "/" + base + path
        components.queryItems = query.isEmpty ? nil : query
        guard let url = components.url, let data = try? JSONSerialization.data(withJSONObject: body) else { return nil }
        var request = URLRequest(url: url)
        request.httpMethod = method
        if method != "GET" { request.httpBody = data }
        request.setValue(publicKey, forHTTPHeaderField: "apikey")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if let bearer { request.setValue("Bearer \(bearer)", forHTTPHeaderField: "Authorization") }
        return request
    }

    private func post(_ path: String, _ body: [String: String], redirectTo: String? = nil,
                      query: [URLQueryItem] = [], method: String = "POST", bearer: String? = nil,
                      success: AccountAuthResult, rejection: AccountAuthResult = .failed) async -> AccountAuthResult {
        guard isConfigured else { return .notConfigured }
        var items = query
        if let redirectTo { items.append(URLQueryItem(name: "redirect_to", value: redirectTo)) }
        guard let request = makeRequest(path, query: items, method: method, body: body, bearer: bearer) else {
            return .failed
        }
        return await perform(request, rejection: rejection, credentialsAnswer: false) { _ in success }
    }

    private func token(_ grant: String, _ body: [String: String], rejection: AccountAuthResult,
                       credentialsAnswer: Bool) async -> AccountAuthResult {
        guard isConfigured else { return .notConfigured }
        guard let request = makeRequest("/auth/v1/token", query: [URLQueryItem(name: "grant_type", value: grant)],
                                    method: "POST", body: body, bearer: nil)
        else { return .failed }
        return await perform(request, rejection: rejection, credentialsAnswer: credentialsAnswer) { data in
            guard let object = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
                  let access = object["access_token"] as? String, !access.isEmpty
            else { return .failed }
            let refresh = (object["refresh_token"] as? String).flatMap { $0.isEmpty ? nil : $0 }
            return .success(accessToken: access, refreshToken: refresh)
        }
    }

    private func perform(_ request: URLRequest, rejection: AccountAuthResult, credentialsAnswer: Bool,
                         onSuccess: (Data) -> AccountAuthResult) async -> AccountAuthResult {
        switch await send(request, rejection: rejection, credentialsAnswer: credentialsAnswer) {
        case .success(let data): return onSuccess(data)
        case .failure(let failure): return failure
        }
    }

    private func send(_ request: URLRequest, rejection: AccountAuthResult,
                      credentialsAnswer: Bool) async -> Result<Data, AccountAuthResult> {
        do {
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse else { return .failure(.failed) }
            switch http.statusCode {
            case 200, 204:
                return .success(data)
            case 400, 401, 403, 422:
                return .failure(Self.classify(status: http.statusCode, body: data, fallback: rejection,
                                              credentialsAnswer: credentialsAnswer))
            case 429: return .failure(.rateLimited)
            case 500...599: return .failure(.serverError)
            default: return .failure(.failed)
            }
        } catch let error as URLError {
            switch error.code {
            case .timedOut: return .failure(.timedOut)
            case .secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate,
                 .serverCertificateHasUnknownRoot, .serverCertificateNotYetValid, .clientCertificateRejected,
                 .appTransportSecurityRequiresSecureConnection:
                return .failure(.tlsError)
            default: return .failure(.networkError)
            }
        } catch {
            return .failure(.failed)
        }
    }

    /// Wrong credentials are only reported when the service says so; a rejected API key or disabled provider is a
    /// configuration problem, never a wrong password.
    static func classify(status: Int, body: Data, fallback: AccountAuthResult,
                         credentialsAnswer: Bool) -> AccountAuthResult {
        let error = (try? JSONSerialization.jsonObject(with: Data(body.prefix(8_192)))) as? [String: Any] ?? [:]
        let code = error["error_code"] as? String
        let message = ["msg", "message", "error_description"].compactMap { error[$0] as? String }.first ?? ""
        switch true {
        case code == "email_not_confirmed" || message.caseInsensitiveCompare("Email not confirmed") == .orderedSame:
            return .emailNotConfirmed
        case code == "weak_password": return .weakPassword
        case code == "user_already_exists" || code == "email_exists": return .alreadyRegistered
        case code == "same_password": return .samePassword
        case code == "bad_code_verifier": return .verifierMismatch
        case code == "validation_failed" || code == "email_address_invalid": return .invalidEmail
        case code == "over_email_send_rate_limit" || code == "over_request_rate_limit": return .rateLimited
        case code.map { configurationRejections.contains($0) } == true || message.lowercased().contains("api key"):
            return .configRejected
        case credentialsAnswer && (code.map { credentialRejections.contains($0) } == true
                                   || error["error"] as? String == "invalid_grant"):
            return .invalidCredentials
        case code == nil && status == 401 && fallback != .invalidCredentials: return .configRejected
        default: return fallback
        }
    }
}
