import Foundation
import StoreKit
import SwiftUI

// StoreKit 2 billing shared by both iOS targets (compiled into each app; no shared data or runtime state).
// Every purchase is bound to the signed-in account through StoreKit's appAccountToken and is only unlocked after
// the backend has verified the transaction with the App Store Server API. Nothing here simulates a payment.

// SwiftUI also declares a Transaction type, so StoreKit's is named explicitly.
private typealias StoreTransaction = StoreKit.Transaction

enum BillingApp {
    case niknolig
    case defense

    /// The backend's name for this app's area; it appears in account exports and never mixes the two apps.
    var areaName: String { self == .defense ? "niknolig-defense" : "niknolig" }
}

enum BillingFailure: Error {
    case notConfigured
    case notSignedIn
    case unauthorized
    case notVerified
    case conflict
    case rateLimited
    case unavailable
    case invalid

    var message: String {
        switch self {
        case .notConfigured: return "Zahlungen sind in dieser Version nicht konfiguriert."
        case .notSignedIn: return "Bitte melden Sie sich zuerst mit Ihrem Konto an."
        case .unauthorized: return "Die Anmeldung ist abgelaufen oder ungültig. Bitte erneut anmelden."
        case .notVerified: return "Der Kauf konnte vom Server nicht bestätigt werden. Es wurde nichts freigeschaltet."
        case .conflict: return "Für dieses Konto besteht bereits ein aktiver Zugang, z. B. über einen anderen Store. Der Store-Kauf kann trotzdem berechnet worden sein. Prüfen Sie Ihre Store-Käufe und beantragen Sie gegebenenfalls eine Rückerstattung."
        case .rateLimited: return "Zu viele Anfragen. Bitte später erneut versuchen."
        case .unavailable: return "Der Dienst ist vorübergehend nicht erreichbar. Bitte später erneut versuchen."
        case .invalid: return "Ungültige Antwort des Servers."
        }
    }
}

struct DefenseEntitlement: Decodable, Equatable {
    let state: String
    let priceEuro: String?
    let trialDays: Int?
    let remainingSeconds: Int?
    let hardshipAvailable: Bool?
    let hardshipHours: Int?
    let purchaseRevoked: Bool?
    let appAccountToken: String?

    var hasAccess: Bool { ["trial", "hardship", "purchased"].contains(state) }
}

struct AISubscription: Decodable, Equatable {
    let active: Bool
    let state: String
    let autoRenewing: Bool
    let expiresAt: String?
    let priceEuro: String?
    let store: String?
    let manageUrl: String?
    let appAccountToken: String?
    let productId: String?

    /// The server only returns an account token when Apple purchase verification is configured.
    /// `productId` may describe the Google Play product and is not an Apple readiness signal.
    var appleVerificationReady: Bool { appAccountToken != nil }

    /// A paid subscription on either store may still renew or recover, so no second one is sold meanwhile.
    var blocksNewPurchase: Bool { active || state == "on_hold" }
}

struct AIUsage: Decodable, Equatable {
    let callsUsed: Int
    let callsLimit: Int
    let costUsedPercent: Int
    let resetsInSeconds: Int
    let plan: String
}

final class NoRedirectDelegate: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

struct BillingAPI {
    let origin: URL
    private let session: URLSession
    private let delegate = NoRedirectDelegate()

    init(origin: URL) {
        self.origin = origin
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 10
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        self.session = URLSession(configuration: configuration, delegate: delegate, delegateQueue: nil)
    }

    func send<T: Decodable>(_ method: String, _ path: String, token: String,
                            body: [String: String]? = nil, as type: T.Type) async throws -> T {
        let base = origin.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard let url = URL(string: base + path) else { throw BillingFailure.notConfigured }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body = body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let received: (Data, URLResponse)
        do {
            received = try await session.data(for: request)
        } catch {
            throw BillingFailure.unavailable
        }
        let (data, response) = received
        guard let http = response as? HTTPURLResponse, data.count <= 65_536 else { throw BillingFailure.invalid }
        switch http.statusCode {
        case 200:
            do { return try JSONDecoder().decode(T.self, from: data) } catch { throw BillingFailure.invalid }
        case 401, 403: throw BillingFailure.unauthorized
        case 402: throw BillingFailure.notVerified
        case 409: throw BillingFailure.conflict
        case 429: throw BillingFailure.rateLimited
        default: throw BillingFailure.unavailable
        }
    }
}

@MainActor
final class StoreBilling: ObservableObject {
    let app: BillingApp
    @Published private(set) var accessToken: String?
    @Published private(set) var entitlement: DefenseEntitlement?
    @Published private(set) var subscription: AISubscription?
    @Published private(set) var entitlementStatusKnown = false
    @Published private(set) var subscriptionStatusKnown = false
    @Published private(set) var usage: AIUsage?
    @Published private(set) var products: [String: Product] = [:]
    @Published private(set) var busy = false
    @Published private(set) var recoveryPending = false
    @Published private(set) var accountEmail: String?
    private var accountID: String?
    @Published private(set) var localCleanupPending = AccountLocalCleanup().isPending
    @Published var notice: String?
    @Published var info: String?

    private let api: BillingAPI?
    private let auth: AccountAuthClient
    private let accountBackend: AccountBackendClient
    private let credentials: AccountCredentialsStore
    private let linkScheme: String
    private var recoveryToken: String?
    private let defenseProductID: String
    private let subscriptionProductID: String
    private var updates: Task<Void, Never>?
    private var purchaseAccountToken: String?
    private var sessionGeneration = 0
    private var renewal: (token: String, generation: Int, task: Task<AccountAuthResult, Never>)?

    private enum RenewalResult {
        case renewed
        case rejected
        case failed(String)
        case superseded
    }

    deinit {
        updates?.cancel()
    }

    nonisolated init(app: BillingApp) {
        self.app = app
        func setting(_ key: String) -> String {
            (Bundle.main.object(forInfoDictionaryKey: key) as? String)?.trimmingCharacters(in: .whitespaces) ?? ""
        }
        func https(_ value: String) -> URL? {
            guard let url = URL(string: value), url.scheme?.lowercased() == "https", url.host != nil else { return nil }
            return url
        }
        api = https(setting("BackendBaseURL")).map { BillingAPI(origin: $0) }
        accountBackend = AccountBackendClient(origin: https(setting("BackendBaseURL")))
        auth = AccountAuthClient(origin: https(setting("AccountAuthURL")), publicKey: setting("AccountAuthKey"))
        let scheme = Bundle.main.bundleIdentifier ?? ""
        linkScheme = scheme
        credentials = AccountCredentialsStore(bundleIdentifier: scheme)
        defenseProductID = setting("DefensePurchaseProductID")
        subscriptionProductID = setting("AISubscriptionProductID")
    }

    var isConfigured: Bool { api != nil && auth.isConfigured && !linkScheme.isEmpty }
    var signedIn: Bool { accessToken != nil }
    var defenseProduct: Product? { products[defenseProductID] }
    var backendOrigin: URL? { api?.origin }

    /// The extended-AI subscription costs exactly 4,99 EUR per month; any other App Store offer is never sold.
    var subscriptionProduct: Product? {
        guard let product = products[subscriptionProductID], Self.isAgreedSubscriptionPrice(product) else { return nil }
        return product
    }

    /// Selling starts only after the server confirmed it can verify Apple purchases for this account.
    var canOfferSubscription: Bool {
        signedIn && subscriptionStatusKnown && subscription?.appleVerificationReady == true
            && subscription?.blocksNewPurchase == false && subscriptionProduct != nil
    }

    private static func isAgreedSubscriptionPrice(_ product: Product) -> Bool {
        guard product.type == .autoRenewable, product.price == Decimal(string: "4.99"),
              product.priceFormatStyle.currencyCode == "EUR",
              let subscription = product.subscription, subscription.introductoryOffer == nil else { return false }
        let period = subscription.subscriptionPeriod
        return period.unit == .month && period.value == 1
    }

    private var productIDs: [String] {
        [app == .defense ? defenseProductID : "", subscriptionProductID].filter { !$0.isEmpty }
    }

    func start() {
        guard updates == nil else { return }
        updates = Task { [weak self] in
            for await result in StoreTransaction.updates {
                await self?.handle(result)
            }
        }
        Task { await self.loadProducts() }
    }

    private var confirmedRedirect: String { AccountRedirect.confirmation(origin: api?.origin) ?? "" }
    private var recoveryRedirect: String { "\(linkScheme)://auth/recovery" }

    /// Publishes a fresh session after the server rejected neither the token nor this sign-in attempt.
    private func establish(_ access: String, refresh: String?, generation: Int) async {
        guard sessionGeneration == generation else { return }
        if let refresh {
            guard credentials.saveRefreshToken(refresh) else {
                notice = AccountAuthResult.credentialStorageFailed.message
                return
            }
        } else {
            credentials.clearRefreshToken()
        }
        accessToken = access
        notice = nil
        await refreshStatus(token: access, generation: generation)
    }

    private func refreshStatus(token: String, generation: Int) async {
        await refresh()
        guard isCurrentSession(token, generation: generation) else { return }
        await replayUnfinishedTransactions()
    }

    func signIn(email: String, password: String) async {
        guard auth.isConfigured else { notice = BillingFailure.notConfigured.message; return }
        sessionGeneration += 1
        let generation = sessionGeneration
        accessToken = nil
        clearSessionState()
        info = nil
        busy = true
        defer { busy = false }
        let result = await auth.signIn(email: email.trimmingCharacters(in: .whitespaces), password: password)
        guard sessionGeneration == generation else { return }
        if case .success(let access, let refresh) = result {
            await establish(access, refresh: refresh, generation: generation)
        } else {
            notice = result.message
        }
    }

    func signUp(email: String, password: String, confirmation: String) async {
        info = nil
        if let problem = AccountAuthClient.inputError(email: email, password: password, confirmation: confirmation) {
            notice = problem
            return
        }
        busy = true
        defer { busy = false }
        let result = await auth.signUp(
            email: email.trimmingCharacters(in: .whitespaces), password: password, redirectTo: confirmedRedirect)
        report(result)
    }

    func resendConfirmation(email: String) async {
        info = nil
        guard !email.trimmingCharacters(in: .whitespaces).isEmpty else { notice = AccountAuthResult.invalidEmail.message; return }
        busy = true
        defer { busy = false }
        report(await auth.resendConfirmation(
            email: email.trimmingCharacters(in: .whitespaces), redirectTo: confirmedRedirect))
    }

    func requestPasswordReset(email: String) async {
        info = nil
        guard !email.trimmingCharacters(in: .whitespaces).isEmpty else { notice = AccountAuthResult.invalidEmail.message; return }
        guard let pair = PKCEPair.create() else { notice = AccountAuthResult.failed.message; return }
        guard !busy, credentials.stageVerifier(pair.verifier) else { notice = AccountAuthResult.failed.message; return }
        busy = true
        defer { busy = false }
        let result = await auth.recover(
            email: email.trimmingCharacters(in: .whitespaces), redirectTo: recoveryRedirect, challenge: pair.challenge)
        if credentials.loadVerifier(staged: true) == pair.verifier {
            if result == .recoverySent {
                if credentials.saveVerifier(pair.verifier) {
                    credentials.clearStagedVerifier()
                } else {
                    notice = AccountAuthResult.credentialStorageFailed.message
                    return
                }
            } else if [.invalidEmail, .rateLimited, .notConfigured, .configRejected, .requestRejected].contains(result) {
                credentials.clearStagedVerifier()
            }
        }
        report(result)
    }

    private func report(_ result: AccountAuthResult) {
        switch result {
        case .signedUp, .confirmationResent, .recoverySent:
            notice = nil
            info = result.message
        default:
            notice = result.message
        }
    }

    /// Handles the redirect of the confirmation or recovery e-mail; returns false for links that are not ours.
    @discardableResult
    func handle(link url: URL) async -> Bool {
        guard let link = AccountLink.parse(url, scheme: linkScheme) else { return false }
        notice = nil
        info = nil
        switch link {
        case .confirmed:
            info = "Ihre E-Mail-Adresse ist bestätigt. Sie können sich jetzt anmelden."
        case .expired:
            notice = "Der Link ist abgelaufen oder wurde bereits verwendet. Bitte fordern Sie einen neuen an."
        case .invalid:
            notice = "Der Link ist ungültig. Bitte fordern Sie einen neuen an."
        case .recovery(let code):
            guard !busy else {
                notice = "Die Anfrage wird noch bearbeitet. Bitte versuchen Sie es erneut."
                return true
            }
            let verifiers = [credentials.loadVerifier(), credentials.loadVerifier(staged: true)].compactMap { $0 }
            guard !verifiers.isEmpty else {
                notice = "Dieser Link passt nicht zu einer Anfrage auf diesem Gerät. Bitte fordern Sie das Zurücksetzen in dieser App an."
                return true
            }
            busy = true
            defer { busy = false }
            for verifier in verifiers {
                let result = await auth.exchange(code: code, verifier: verifier)
                if case .success(let access, _) = result {
                    if credentials.loadVerifier() == verifier { credentials.clearVerifier() }
                    if credentials.loadVerifier(staged: true) == verifier { credentials.clearStagedVerifier() }
                    recoveryToken = access
                    recoveryPending = true
                    notice = nil
                    info = "Bitte wählen Sie ein neues Passwort."
                    break
                }
                notice = result.isRetryable || result == .notConfigured || result == .configRejected
                    ? result.message : "Der Link ist abgelaufen oder ungültig. Bitte fordern Sie einen neuen an."
                if result != .verifierMismatch { break }
            }
        }
        return true
    }

    func completePasswordReset(password: String, confirmation: String) async {
        guard let token = recoveryToken else { recoveryPending = false; return }
        if password.count < AccountAuthClient.minimumPasswordLength { notice = AccountAuthResult.weakPassword.message; return }
        if password != confirmation { notice = "Die Passwörter stimmen nicht überein."; return }
        busy = true
        defer { busy = false }
        let result = await auth.changePassword(accessToken: token, newPassword: password)
        if result == .passwordChanged {
            recoveryToken = nil
            recoveryPending = false
            await auth.signOut(accessToken: token)
            notice = nil
            info = result.message
        } else {
            notice = result.message
        }
    }

    func cancelPasswordReset() {
        let token = recoveryToken
        recoveryToken = nil
        recoveryPending = false
        if let token { Task { await auth.signOut(accessToken: token) } }
    }

    /// Restores the stored session after a restart; a rejected refresh token ends it, transport failures keep it.
    func restoreSession(preserveRejectedCredentials: Bool = false) async {
        guard accessToken == nil, !recoveryPending, let stored = credentials.refreshToken else { return }
        sessionGeneration += 1
        let generation = sessionGeneration
        switch await auth.refresh(stored) {
        case .success(let access, let refresh):
            await establish(access, refresh: refresh ?? stored, generation: generation)
        case .invalidCredentials:
            if !preserveRejectedCredentials, sessionGeneration == generation { credentials.clearRefreshToken() }
        default:
            break
        }
    }

    private func renewSession(expired token: String, generation: Int) async -> RenewalResult {
        guard sessionGeneration == generation else { return .superseded }
        guard accessToken == token else { return accessToken == nil ? .superseded : .renewed }
        guard let stored = credentials.refreshToken else { return .rejected }
        let task: Task<AccountAuthResult, Never>
        if let renewal, renewal.token == token, renewal.generation == generation {
            task = renewal.task
        } else {
            let auth = self.auth
            task = Task { await auth.refresh(stored) }
            renewal = (token, generation, task)
        }
        let result = await task.value
        guard sessionGeneration == generation else { return .superseded }
        guard accessToken == token else { return accessToken == nil ? .superseded : .renewed }
        guard credentials.refreshToken == stored else { return .superseded }
        if renewal?.token == token && renewal?.generation == generation { renewal = nil }
        switch result {
        case .success(let access, let refresh):
            guard credentials.saveRefreshToken(refresh ?? stored) else {
                return .failed(AccountAuthResult.credentialStorageFailed.message)
            }
            accessToken = access
            return .renewed
        case .invalidCredentials:
            return .rejected
        default:
            return .failed(result.message)
        }
    }

    func chatRenewal() -> (String) async throws -> String {
        let generation = sessionGeneration
        return { [weak self] token in
            guard let self else { throw ChatFailure.unauthorized }
            switch await self.renewSession(expired: token, generation: generation) {
            case .renewed:
                guard self.sessionGeneration == generation, let token = self.accessToken else {
                    throw ChatFailure.unauthorized
                }
                return token
            case .rejected:
                if self.isCurrentSession(token, generation: generation) { self.signOut() }
            case .failed(let message):
                if self.isCurrentSession(token, generation: generation) { self.notice = message }
                throw ChatFailure.renewalUnavailable(message)
            case .superseded:
                break
            }
            throw ChatFailure.unauthorized
        }
    }

    func signOut() {
        sessionGeneration += 1
        let token = accessToken
        accessToken = nil
        credentials.clearRefreshToken()
        clearSessionState()
        if let token { Task { await auth.signOut(accessToken: token) } }
    }

    // MARK: Account management (data export and deletion)

    /// Runs an authenticated call and repeats it once with a renewed token when the first one was rejected.
    private func authorized<T>(_ call: (String) async -> T, rejected: (T) -> Bool) async -> T? {
        guard let token = accessToken else { return nil }
        let generation = sessionGeneration
        let first = await call(token)
        guard sessionGeneration == generation, signedIn else { return nil }
        guard rejected(first) else { return first }
        switch await renewSession(expired: token, generation: generation) {
        case .renewed:
            guard sessionGeneration == generation, let renewed = accessToken else { return nil }
            let second = await call(renewed)
            guard sessionGeneration == generation, signedIn else { return nil }
            return second
        case .rejected:
            return first
        case .failed:
            guard sessionGeneration == generation, signedIn else { return nil }
            return first
        case .superseded:
            return nil
        }
    }

    private func readAccountRecord() async -> AccountRecordResult? {
        let auth = self.auth
        return await authorized({ await auth.userRecord(accessToken: $0) }, rejected: { (result: AccountRecordResult) -> Bool in
            if case .failure(.invalidCredentials) = result { return true }
            return false
        })
    }

    /// Loads the e-mail address of the signed-in account for display and for confirming a deletion.
    func loadAccountProfile() async {
        guard signedIn, accountEmail == nil else { return }
        let generation = sessionGeneration
        let result = await readAccountRecord()
        guard sessionGeneration == generation, signedIn else { return }
        if case .record(let record)? = result, let email = record["email"] as? String, !email.isEmpty {
            accountEmail = email
            accountID = record["id"] as? String
        }
    }

    /// Builds the JSON export of this app's account data; nothing leaves the device until the user saves the file.
    func exportAccount() async -> AccountExportOutcome {
        guard signedIn else { return .signedOut }
        guard !busy else { return .failed("Eine andere Aktion läuft noch. Bitte einen Moment warten.") }
        busy = true
        defer { busy = false }
        let generation = sessionGeneration
        let backend = accountBackend
        let exported = await authorized({ await backend.export(accessToken: $0) }, rejected: { $0 == .unauthorized })
        guard sessionGeneration == generation, signedIn else { return .signedOut }
        guard let exported else { return .signedOut }
        guard case .success(let body) = exported else { return .failed(exported.message) }
        guard let record = await readAccountRecord() else { return .signedOut }
        guard sessionGeneration == generation, signedIn else { return .signedOut }
        guard case .record(let account) = record else {
            if case .failure(let failure) = record { return .failed(failure.message) }
            return .failed(AccountAuthResult.failed.message)
        }
        guard let data = AccountExport.document(app: app.areaName, exportedAt: Date(), account: account, backend: body)
        else { return .failed(AccountAuthResult.invalidResponse.message) }
        return .ready(AccountExportFile(data: data, fileName: AccountExport.fileName(app: app.areaName)))
    }

    /// Local cleanup starts only after the backend confirms deletion and can be retried independently.
    func deleteAccount(password: String, eraseLocalData: () throws -> Void) async -> AccountDeletionOutcome {
        guard !busy else { return .failed("Eine andere Aktion läuft noch. Bitte einen Moment warten.") }
        busy = true
        defer { busy = false }
        let generation = sessionGeneration

        if let pendingToken = credentials.pendingDeletionAuthorization {
            let result = await accountBackend.delete(accessToken: pendingToken)
            guard sessionGeneration == generation else { return .signedOut }
            guard case .success = result else {
                if result == .unavailable || result == .timedOut || result == .networkError ||
                    result == .tlsError || result == .serverError {
                    AccountLocalCleanup().markPending()
                    localCleanupPending = true
                }
                return .failed(result.message)
            }
            _ = await revokeTemporarySession(pendingToken)
            credentials.clearPendingDeletionAuthorization()
            sessionGeneration += 1
            accessToken = nil
            renewal = nil
            recoveryToken = nil
            recoveryPending = false
            clearSessionState()
            info = nil
            notice = nil
            return runLocalCleanup(eraseLocalData) ? .deleted : .localCleanupPending
        }

        guard signedIn else { return .signedOut }
        guard !password.isEmpty else { return .failed("Bitte geben Sie zur Bestätigung Ihr Passwort ein.") }
        await loadAccountProfile()
        guard sessionGeneration == generation, signedIn else { return .signedOut }
        guard let email = accountEmail else { return .failed("Die Kontodaten konnten nicht geladen werden. Bitte erneut versuchen.") }
        guard let currentAccountID = accountID else { return .failed("Die Kontodaten konnten nicht geladen werden. Bitte erneut versuchen.") }
        // A fresh sign-in proves that the person holding the device knows the password; the session it creates is
        // used only for this request and is revoked again if the deletion does not happen.
        let confirmed = await auth.signIn(email: email, password: password)
        guard sessionGeneration == generation, signedIn else {
            if case .success(let token, _) = confirmed { await revokeTemporarySession(token) }
            return .signedOut
        }
        guard case .success(let token, _) = confirmed else { return .failed(confirmed.message) }

        let temporaryRecord = await auth.userRecord(accessToken: token)
        guard sessionGeneration == generation, signedIn else {
            await revokeTemporarySession(token)
            return .signedOut
        }
        guard case .record(let record) = temporaryRecord,
              let temporaryAccountID = record["id"] as? String,
              temporaryAccountID == currentAccountID else {
            await revokeTemporarySession(token)
            return .failed("Das Passwort gehört nicht zum angemeldeten Konto.")
        }

        guard credentials.savePendingDeletionAuthorization(token) else {
            await revokeTemporarySession(token)
            return .failed(AccountAuthResult.credentialStorageFailed.message)
        }
        let result = await accountBackend.delete(accessToken: token)
        guard sessionGeneration == generation else {
            if case .success = result {
                AccountLocalCleanup().markPending()
                localCleanupPending = true
                await revokeTemporarySession(token)
                return .localCleanupPending
            }
            await revokeTemporarySession(token)
            return .signedOut
        }
        guard case .success = result else {
            if result == .unavailable || result == .timedOut || result == .networkError ||
                result == .tlsError || result == .serverError {
                AccountLocalCleanup().markPending()
                localCleanupPending = true
            } else {
                credentials.clearPendingDeletionAuthorization()
            }
            await revokeTemporarySession(token)
            return .failed(result.message)
        }
        credentials.clearPendingDeletionAuthorization()
        await revokeTemporarySession(token)
        AccountLocalCleanup().markPending()
        localCleanupPending = true
        sessionGeneration += 1
        accessToken = nil
        renewal = nil
        recoveryToken = nil
        recoveryPending = false
        clearSessionState()
        info = nil
        notice = nil
        return runLocalCleanup(eraseLocalData) ? .deleted : .localCleanupPending
    }

    private func revokeTemporarySession(_ token: String) async {
        guard credentials.savePendingSessionRevocation(token) else { return }
        let result = await auth.signOut(accessToken: token)
        if case .success = result {
            _ = credentials.clearPendingSessionRevocation()
        }
    }

    @discardableResult
    func retryLocalCleanup(_ eraseLocalData: () throws -> Void) -> Bool {
        guard localCleanupPending else { return true }
        guard !signedIn, credentials.refreshToken == nil, !busy else { return false }
        sessionGeneration += 1
        accessToken = nil
        renewal = nil
        recoveryToken = nil
        recoveryPending = false
        clearSessionState()
        if let token = credentials.pendingSessionRevocation {
            let auth = self.auth
            Task {
                let result = await auth.signOut(accessToken: token)
                if case .success = result { _ = credentials.clearPendingSessionRevocation() }
            }
        }
        return runLocalCleanup(eraseLocalData)
    }

    private func runLocalCleanup(_ eraseLocalData: () throws -> Void) -> Bool {
        do {
            try AccountLocalCleanup().retry {
                try eraseLocalData()
                guard credentials.clearAll() else {
                    throw AccountAuthResult.credentialStorageFailed
                }
            }
            localCleanupPending = false
            return true
        } catch {
            localCleanupPending = true
            return false
        }
    }

    var localCleanupRequiresSignOut: Bool { signedIn || credentials.refreshToken != nil }

    private func clearSessionState() {
        accountEmail = nil
        accountID = nil
        entitlement = nil
        subscription = nil
        entitlementStatusKnown = false
        subscriptionStatusKnown = false
        usage = nil
        purchaseAccountToken = nil
    }

    private func isCurrentSession(_ token: String, generation: Int) -> Bool {
        sessionGeneration == generation && accessToken == token
    }

    func loadProducts() async {
        guard !productIDs.isEmpty else { return }
        do {
            let loaded = try await Product.products(for: productIDs)
            products = Dictionary(uniqueKeysWithValues: loaded.map { ($0.id, $0) })
        } catch {
            notice = "Produkte konnten nicht aus dem App Store geladen werden."
        }
    }

    func refresh(renewing: Bool = true) async {
        guard let api = api, let token = accessToken else { return }
        let generation = sessionGeneration
        if app == .defense { entitlementStatusKnown = false }
        if !subscriptionProductID.isEmpty { subscriptionStatusKnown = false }
        do {
            if app == .defense {
                let updated = try await api.send(
                    "GET", "/v1/entitlements/defense", token: token, as: DefenseEntitlement.self)
                guard isCurrentSession(token, generation: generation) else { return }
                entitlement = updated
                entitlementStatusKnown = true
                if let accountToken = updated.appAccountToken { purchaseAccountToken = accountToken }
            }
            if !subscriptionProductID.isEmpty {
                let updated = try await api.send(
                    "GET", "/v1/subscriptions/ai", token: token, as: AISubscription.self)
                guard isCurrentSession(token, generation: generation) else { return }
                subscription = updated
                subscriptionStatusKnown = true
                if let accountToken = updated.appAccountToken { purchaseAccountToken = accountToken }
            }
            let updatedUsage = try? await api.send("GET", "/v1/chat/usage", token: token, as: AIUsage.self)
            guard isCurrentSession(token, generation: generation) else { return }
            usage = updatedUsage
        } catch let failure as BillingFailure {
            guard sessionGeneration == generation else { return }
            if failure == .unauthorized {
                if renewing {
                    switch await renewSession(expired: token, generation: generation) {
                    case .renewed:
                        await refresh(renewing: false)
                    case .rejected:
                        if isCurrentSession(token, generation: generation) { signOut(); notice = failure.message }
                    case .failed(let message):
                        if isCurrentSession(token, generation: generation) { notice = message }
                    case .superseded:
                        break
                    }
                } else if isCurrentSession(token, generation: generation) {
                    notice = failure.message
                }
                return
            }
            if isCurrentSession(token, generation: generation) { notice = failure.message }
        } catch {
            if isCurrentSession(token, generation: generation) {
                notice = BillingFailure.unavailable.message
            }
        }
    }

    func startTrial() async { await post("/v1/entitlements/defense/trial") }
    func startHardship() async { await post("/v1/entitlements/defense/hardship") }

    private func post(_ path: String) async {
        guard let api = api, let token = accessToken, !busy else { return }
        let generation = sessionGeneration
        busy = true
        defer { busy = false }
        do {
            let updated = try await api.send("POST", path, token: token, as: DefenseEntitlement.self)
            guard isCurrentSession(token, generation: generation) else { return }
            entitlement = updated
            if let accountToken = updated.appAccountToken { purchaseAccountToken = accountToken }
            notice = nil
            await refresh()
        } catch let failure as BillingFailure {
            if isCurrentSession(token, generation: generation) { notice = failure.message }
        } catch {
            if isCurrentSession(token, generation: generation) {
                notice = BillingFailure.unavailable.message
            }
        }
    }

    private func accountToken(for productID: String) -> UUID? {
        if let purchaseAccountToken, let token = UUID(uuidString: purchaseAccountToken) { return token }
        let text = productID == subscriptionProductID ? subscription?.appAccountToken : entitlement?.appAccountToken
        return text.flatMap { UUID(uuidString: $0) }
    }

    func buy(_ product: Product) async {
        guard !busy else { return }
        if product.id == subscriptionProductID {
            guard Self.isAgreedSubscriptionPrice(product) else {
                notice = "Dieses Abonnement entspricht nicht dem vereinbarten Preis von 4,99 € pro Monat und wird nicht angeboten."
                return
            }
        }
        guard let sessionToken = accessToken else { notice = BillingFailure.notSignedIn.message; return }
        let generation = sessionGeneration
        busy = true
        defer { busy = false }
        guard await checkPurchaseEligibility(product.id, token: sessionToken, generation: generation) else { return }
        guard sessionGeneration == generation, accessToken != nil else { return }
        guard let token = accountToken(for: product.id) else {
            notice = BillingFailure.unavailable.message
            await refresh()
            return
        }
        do {
            switch try await product.purchase(options: [.appAccountToken(token)]) {
            case .success(let verification):
                if case .verified(let transaction) = verification {
                    _ = await redeem(transaction)
                } else {
                    notice = "Der Kauf konnte nicht von Apple verifiziert werden. Es wurde nichts freigeschaltet."
                }
            case .pending:
                notice = "Der Kauf wartet auf Genehmigung (z. B. Familienfreigabe). Der Zugang wird nach Bestätigung freigeschaltet."
            case .userCancelled:
                break
            @unknown default:
                break
            }
        } catch {
            notice = "Der Kauf konnte nicht abgeschlossen werden."
        }
    }

    private func checkPurchaseEligibility(_ productID: String, token: String, generation: Int, renewing: Bool = true) async -> Bool {
        guard let api = api else {
            notice = BillingFailure.notConfigured.message
            return false
        }
        do {
            if productID == subscriptionProductID {
                subscriptionStatusKnown = false
                let updated = try await api.send(
                    "GET", "/v1/subscriptions/ai", token: token, as: AISubscription.self)
                guard isCurrentSession(token, generation: generation) else { return false }
                subscription = updated
                subscriptionStatusKnown = true
                if let accountToken = updated.appAccountToken { purchaseAccountToken = accountToken }
                guard updated.appleVerificationReady else {
                    notice = "Erweiterte KI kann derzeit nicht gekauft werden, weil der Server Apple-Käufe noch nicht prüfen kann. Es wurde nichts berechnet."
                    return false
                }
                guard !updated.blocksNewPurchase else {
                    notice = BillingFailure.conflict.message
                    return false
                }
            } else if app == .defense, productID == defenseProductID {
                entitlementStatusKnown = false
                let updated = try await api.send(
                    "GET", "/v1/entitlements/defense", token: token, as: DefenseEntitlement.self)
                guard isCurrentSession(token, generation: generation) else { return false }
                entitlement = updated
                entitlementStatusKnown = true
                if let accountToken = updated.appAccountToken { purchaseAccountToken = accountToken }
                guard !updated.hasAccess else {
                    notice = BillingFailure.conflict.message
                    return false
                }
            } else {
                notice = BillingFailure.notConfigured.message
                return false
            }
            return true
        } catch let failure as BillingFailure {
            guard sessionGeneration == generation else { return false }
            if failure == .unauthorized, renewing {
                switch await renewSession(expired: token, generation: generation) {
                case .renewed:
                    guard let current = accessToken, sessionGeneration == generation else { return false }
                    return await checkPurchaseEligibility(productID, token: current, generation: generation, renewing: false)
                case .rejected:
                    if isCurrentSession(token, generation: generation) { signOut(); notice = failure.message }
                case .failed(let message):
                    if isCurrentSession(token, generation: generation) { notice = message }
                case .superseded:
                    break
                }
                return false
            }
            guard isCurrentSession(token, generation: generation) else { return false }
            notice = failure.message
            return false
        } catch {
            if isCurrentSession(token, generation: generation) {
                notice = BillingFailure.unavailable.message
            }
            return false
        }
    }

    // Finishes the StoreKit transaction only after the backend accepted it, so an outage is retried on next launch.
    private func redeem(_ transaction: StoreTransaction, renewing: Bool = true) async -> Bool {
        guard let api = api, let token = accessToken else { return false }
        let generation = sessionGeneration
        guard transaction.revocationDate == nil else {
            if isCurrentSession(token, generation: generation) { await refresh() }
            return false
        }
        guard let account = accountToken(for: transaction.productID),
              transaction.appAccountToken == account else { return false }
        let isSubscription = transaction.productID == subscriptionProductID
        let reference = String(transaction.originalID)
        let body = ["productId": transaction.productID, "purchaseToken": "apple:" + reference]
        do {
            if isSubscription {
                let updated = try await api.send(
                    "POST", "/v1/subscriptions/ai/purchase", token: token, body: body, as: AISubscription.self)
                await transaction.finish()
                guard isCurrentSession(token, generation: generation) else { return true }
                subscription = updated
                if let accountToken = updated.appAccountToken { purchaseAccountToken = accountToken }
            } else {
                let updated = try await api.send(
                    "POST", "/v1/entitlements/defense/purchase", token: token, body: body,
                    as: DefenseEntitlement.self)
                await transaction.finish()
                guard isCurrentSession(token, generation: generation) else { return true }
                entitlement = updated
                if let accountToken = updated.appAccountToken { purchaseAccountToken = accountToken }
            }
            notice = nil
            await refresh()
            return true
        } catch let failure as BillingFailure {
            if failure == .unauthorized, renewing, sessionGeneration == generation {
                switch await renewSession(expired: token, generation: generation) {
                case .renewed:
                    guard sessionGeneration == generation, accessToken != nil,
                          accountToken(for: transaction.productID) == account else { return false }
                    return await redeem(transaction, renewing: false)
                case .rejected:
                    if isCurrentSession(token, generation: generation) { signOut(); notice = failure.message }
                case .failed(let message):
                    if isCurrentSession(token, generation: generation) { notice = message }
                case .superseded:
                    break
                }
                return false
            }
            if isCurrentSession(token, generation: generation) { notice = failure.message }
            return false
        } catch {
            if isCurrentSession(token, generation: generation) {
                notice = BillingFailure.unavailable.message
            }
            return false
        }
    }

    private func handle(_ result: VerificationResult<StoreTransaction>) async {
        guard case .verified(let transaction) = result, productIDs.contains(transaction.productID) else { return }
        if signedIn { _ = await redeem(transaction) }
    }

    private func replayUnfinishedTransactions() async {
        guard let token = accessToken else { return }
        let generation = sessionGeneration
        for await result in StoreTransaction.unfinished {
            guard isCurrentSession(token, generation: generation) else { return }
            await handle(result)
        }
    }

    func restore() async {
        guard signedIn else { notice = BillingFailure.notSignedIn.message; return }
        guard !busy else { return }
        busy = true
        defer { busy = false }
        do {
            try await AppStore.sync()
        } catch {
            notice = "Der App Store konnte nicht erreicht werden."
            return
        }
        var restored = false
        for await result in StoreTransaction.currentEntitlements {
            if case .verified(let transaction) = result, productIDs.contains(transaction.productID) {
                if await redeem(transaction) { restored = true }
            }
        }
        await refresh()
        if restored { notice = "Käufe wurden wiederhergestellt." }
        else if notice == nil { notice = "Es wurden keine Käufe für dieses Konto gefunden." }
    }
}

/// Carries confirmation and recovery links from the app's URL handler to the billing screen.
@MainActor
final class AccountLinkInbox: ObservableObject {
    static let shared = AccountLinkInbox()
    @Published var pending: URL?
}

private enum AccountMode {
    case signIn
    case register
    case reset
}

struct BillingView: View {
    @ObservedObject private var billing: StoreBilling
    @ObservedObject private var inbox = AccountLinkInbox.shared
    @State private var mode = AccountMode.signIn
    @State private var email = ""
    @State private var password = ""
    @State private var confirmation = ""

    /// The session object is owned by the app's root view so that billing and settings share one session.
    init(billing: StoreBilling) {
        self.billing = billing
    }

    var body: some View {
        List {
            accountSection
            if billing.signedIn {
                if billing.app == .defense { defenseSection }
                aiSection
                legalSection
            }
            if let info = billing.info {
                Section { Text(info) }
            }
            if let notice = billing.notice {
                Section { Text(notice).foregroundStyle(.red) }
            }
        }
        .navigationTitle("Zahlungen")
        .task {
            billing.start()
            if billing.signedIn { await billing.refresh() } else { await billing.restoreSession() }
        }
        .onReceive(inbox.$pending) { _ in
            Task { @MainActor in await processPendingLink() }
        }
        .onChange(of: billing.busy) { busy in
            if !busy { Task { @MainActor in await processPendingLink() } }
        }
        .disabled(billing.busy)
    }

    /// The link stays in the inbox while another action runs: its single-use code cannot be requested again.
    @MainActor
    private func processPendingLink() async {
        guard !billing.busy, let url = inbox.pending else { return }
        inbox.pending = nil
        await billing.handle(link: url)
    }

    private var accountSection: some View {
        Section("Konto") {
            if billing.recoveryPending {
                Text("Neues Passwort festlegen (mindestens \(AccountAuthClient.minimumPasswordLength) Zeichen).")
                SecureField("Neues Passwort", text: $password).textContentType(.newPassword)
                SecureField("Neues Passwort wiederholen", text: $confirmation).textContentType(.newPassword)
                Button("Passwort speichern") {
                    let secret = password, repeated = confirmation
                    password = ""
                    confirmation = ""
                    Task { await billing.completePasswordReset(password: secret, confirmation: repeated) }
                }
                .disabled(password.isEmpty || confirmation.isEmpty)
                Button("Abbrechen") {
                    password = ""
                    confirmation = ""
                    billing.cancelPasswordReset()
                }
            } else if billing.signedIn {
                Button("Abmelden") { billing.signOut() }
            } else if billing.isConfigured {
                Text("Käufe werden an Ihr NIKNOLIG-Konto gebunden. Bitte melden Sie sich an oder registrieren Sie sich; NIKNOLIG ist kostenlos.")
                TextField("E-Mail", text: $email)
                    .textContentType(.username)
                    .keyboardType(.emailAddress)
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(.never)
                switch mode {
                case .signIn:
                    SecureField("Passwort", text: $password).textContentType(.password)
                    Button("Anmelden") {
                        let mail = email, secret = password
                        password = ""
                        Task { await billing.signIn(email: mail, password: secret) }
                    }
                    .disabled(email.isEmpty || password.isEmpty)
                    Button("Konto erstellen") { switchMode(.register) }
                    Button("Passwort vergessen?") { switchMode(.reset) }
                    Button("Bestätigungs-E-Mail erneut senden") {
                        let mail = email
                        Task { await billing.resendConfirmation(email: mail) }
                    }
                    .disabled(email.isEmpty)
                case .register:
                    SecureField("Passwort (mindestens \(AccountAuthClient.minimumPasswordLength) Zeichen)", text: $password)
                        .textContentType(.newPassword)
                    SecureField("Passwort wiederholen", text: $confirmation).textContentType(.newPassword)
                    Text("Mit der Registrierung erhalten Sie eine E-Mail zur Bestätigung Ihrer Adresse. Erst danach ist die Anmeldung möglich.")
                        .foregroundStyle(.secondary)
                    Button("Registrieren") {
                        let mail = email, secret = password, repeated = confirmation
                        password = ""
                        confirmation = ""
                        Task { await billing.signUp(email: mail, password: secret, confirmation: repeated) }
                    }
                    .disabled(email.isEmpty || password.isEmpty || confirmation.isEmpty)
                    Button("Ich habe bereits ein Konto") { switchMode(.signIn) }
                case .reset:
                    Text("Wir senden Ihnen einen Link zum Zurücksetzen des Passworts. Öffnen Sie ihn auf diesem Gerät.")
                        .foregroundStyle(.secondary)
                    Button("Link zum Zurücksetzen senden") {
                        let mail = email
                        Task { await billing.requestPasswordReset(email: mail) }
                    }
                    .disabled(email.isEmpty)
                    Button("Zurück zur Anmeldung") { switchMode(.signIn) }
                }
            } else {
                Text(BillingFailure.notConfigured.message)
            }
        }
    }

    private func switchMode(_ newMode: AccountMode) {
        password = ""
        confirmation = ""
        billing.notice = nil
        billing.info = nil
        mode = newMode
    }

    private var defenseSection: some View {
        Section("NIKNOLIG Defense") {
            if billing.entitlementStatusKnown, let entitlement = billing.entitlement {
                Text(defenseStatus(entitlement))
                if entitlement.state == "trial_available" {
                    Button("5 Tage kostenlos testen") { Task { await billing.startTrial() } }
                }
                if entitlement.hardshipAvailable == true {
                    Button("Härtefallzugang: 48 Stunden kostenlos") { Task { await billing.startHardship() } }
                }
                if !entitlement.hasAccess, let product = billing.defenseProduct {
                    Button("Freischalten – \(product.displayPrice) einmalig") { Task { await billing.buy(product) } }
                }
            } else {
                Text("Status wird geladen …")
            }
            Button("Käufe wiederherstellen") { Task { await billing.restore() } }
        }
    }

    private func defenseStatus(_ entitlement: DefenseEntitlement) -> String {
        let days = max(1, (entitlement.remainingSeconds ?? 0) / 86_400 + 1)
        switch entitlement.state {
        case "purchased": return "Freigeschaltet (Einmalkauf)."
        case "trial": return "Testzeitraum aktiv, noch ca. \(days) Tag(e)."
        case "hardship": return "Härtefallzugang aktiv, endet in ca. \((entitlement.remainingSeconds ?? 0) / 3_600) Stunde(n)."
        case "expired": return "Testzeitraum abgelaufen. Defense kostet 4,99 € einmalig."
        default: return "5 Tage kostenlos testen, danach 4,99 € einmalig."
        }
    }

    private var aiSection: some View {
        Section("Erweiterte KI") {
            Text("Die Basis-KI ist kostenlos. Die erweiterte KI kostet 4,99 € pro Monat, wird über Ihre Apple-ID abgerechnet und erst freigeschaltet, nachdem der Server den Kauf bei Apple bestätigt hat.")
            if let subscription = billing.subscription {
                Text(subscriptionStatus(subscription))
                if let expires = subscription.expiresAt, subscription.active { Text("Gültig bis: \(expires)") }
            }
            if billing.canOfferSubscription, let product = billing.subscriptionProduct {
                Button("Erweiterte KI abonnieren – \(product.displayPrice) pro Monat") {
                    Task { await billing.buy(product) }
                }
            } else if billing.signedIn, billing.subscriptionStatusKnown, billing.subscription?.blocksNewPurchase == false {
                Text("Das Abonnement ist derzeit nicht verfügbar, bis der Server Apple-Käufe prüfen kann.")
            }
            if let usage = billing.usage {
                let tier = usage.plan == "extended" ? "erweiterte" : "Basis"
                Text("KI-Nutzung heute: \(usage.callsUsed) von \(usage.callsLimit) Anfragen, Tageskontingent zu \(usage.costUsedPercent) % genutzt (\(tier)-KI).")
            }
            if let origin = billing.backendOrigin, let token = billing.accessToken {
                NavigationLink("KI-Assistent öffnen") {
                    AIChatView(origin: origin, token: token, onUnauthorized: billing.chatRenewal())
                }
            }
            if let manage = billing.subscription?.manageUrl, let url = URL(string: manage) {
                Link("Abo verwalten oder kündigen", destination: url)
            }
            Button("Käufe wiederherstellen") { Task { await billing.restore() } }
        }
    }

    private func subscriptionStatus(_ subscription: AISubscription) -> String {
        let store = subscription.store == "apple" ? "Apple" : "Google Play"
        if !subscription.active { return "Kein aktives Abo (Status: \(subscription.state))." }
        return subscription.autoRenewing
            ? "Abo aktiv, verlängert sich automatisch über \(store)."
            : "Abo gekündigt, läuft bis zum Ablauf der bezahlten Laufzeit über \(store)."
    }

    private var legalSection: some View {
        Section("Preise und Rechtliches") {
            Text("Preise inkl. gesetzlicher Umsatzsteuer; Zahlung und Abrechnung erfolgen über Ihre Apple-ID. Rückerstattungen beantragen Sie bei Apple; erstattete oder abgelaufene Käufe werden automatisch gesperrt. Für digitale Inhalte, die sofort bereitgestellt werden, kann das Widerrufsrecht erlöschen, wenn Sie dem ausdrücklich zustimmen.")
            if let url = URL(string: "https://reportaproblem.apple.com") {
                Link("Rückerstattung bei Apple beantragen", destination: url)
            }
            if let url = URL(string: "https://niknolig.com/") {
                Link("AGB, Datenschutz und Widerruf (niknolig.com)", destination: url)
            }
        }
    }
}
