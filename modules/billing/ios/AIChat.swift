import Foundation
import SwiftUI

// Authenticated AI chat for both iOS targets (compiled into each app; no shared data or runtime state).
// Every request carries the signed-in account's access token. The server decides the plan (basic or extended),
// the daily limits and the monthly budget; the app only shows the server's answers and never grants anything itself.

struct ChatMessage: Decodable, Identifiable, Equatable {
    let id: String
    let seq: Int
    let role: String
    let content: String
}

struct ChatSafetyWarning: Decodable, Equatable, Identifiable {
    let code: String
    let severity: String

    var id: String { "\(code):\(severity)" }

    var message: String {
        switch code {
        case "SECRET_REDACTED":
            return "Elektro-Engel: Sensible Daten (z. B. Kartennummer, Passwort oder Schlüssel) wurden vor der Verarbeitung entfernt und nicht gespeichert."
        case "PHISHING_INDICATOR":
            return "Elektro-Engel: Die Nachricht enthält Merkmale eines Phishing-Versuchs. Öffne keine Links und gib keine Daten ein."
        case "CREDENTIAL_REQUEST":
            return "Elektro-Engel: Es wird nach Zugangsdaten gefragt. Gib Passwörter oder Codes nie weiter."
        case "PROMPT_INJECTION":
            return "Elektro-Engel: Die Eingabe versucht, die KI-Anweisungen zu überschreiben. Sie wurde als unzuverlässig behandelt."
        default:
            return "Elektro-Engel hat einen Hinweis zur Eingabe erkannt."
        }
    }
}

struct ChatReply: Decodable {
    let conversationId: String
    let userMessage: ChatMessage
    let assistantMessage: ChatMessage
    let warnings: [ChatSafetyWarning]?
    let usage: AIUsage?
}

struct ChatConversationSummary: Decodable, Identifiable, Equatable {
    let id: String
    let title: String
    let messageCount: Int
}

private struct ChatConversationList: Decodable {
    let conversations: [ChatConversationSummary]
}

private struct ChatConversationDetail: Decodable {
    let messages: [ChatMessage]
}

private struct ChatDeleted: Decodable {
    let deleted: Int
}

private struct ChatErrorEnvelope: Decodable {
    struct Detail: Decodable { let code: String }
    let error: Detail
}

enum ChatFailure: Error, Equatable {
    case unauthorized
    case entitlementRequired
    case dailyLimit
    case costLimit
    case budgetExhausted
    case rateLimited
    case disabled
    case providerUnavailable
    case conversationFull
    case notFound
    case validation
    case unavailable
    case invalid
    case renewalUnavailable(String)

    /// Failures after which the same message may be sent again with the same client message id.
    var isRetryable: Bool {
        switch self {
        case .rateLimited, .providerUnavailable, .unavailable, .renewalUnavailable: return true
        default: return false
        }
    }

    var message: String {
        switch self {
        case .unauthorized: return "Die Anmeldung ist abgelaufen oder ungültig. Bitte erneut anmelden."
        case .entitlementRequired: return "Für diese Funktion ist ein aktiver Zugang erforderlich."
        case .dailyLimit: return "Das Tageskontingent ist aufgebraucht. Es wird täglich zurückgesetzt; die erweiterte KI bietet ein größeres Kontingent."
        case .costLimit: return "Das tägliche Kostenlimit ist erreicht. Es wird täglich zurückgesetzt."
        case .budgetExhausted: return "Das KI-Monatsbudget des Dienstes ist aufgebraucht. Bitte später erneut versuchen."
        case .rateLimited: return "Zu viele Anfragen. Bitte kurz warten und erneut senden."
        case .disabled: return "Die KI ist derzeit deaktiviert."
        case .providerUnavailable: return "Die KI ist vorübergehend nicht erreichbar. Sie können die Nachricht erneut senden."
        case .conversationFull: return "Dieses Gespräch ist voll. Bitte starten Sie ein neues Gespräch."
        case .notFound: return "Das Gespräch wurde nicht gefunden."
        case .validation: return "Die Nachricht wurde abgelehnt. Bitte kürzen oder ändern Sie sie."
        case .unavailable: return "Der Dienst ist vorübergehend nicht erreichbar. Bitte später erneut versuchen."
        case .invalid: return "Ungültige Antwort des Servers."
        case .renewalUnavailable(let message): return message
        }
    }

    init(code: String) {
        switch code {
        case "UNAUTHENTICATED": self = .unauthorized
        case "ENTITLEMENT_REQUIRED": self = .entitlementRequired
        case "DAILY_LIMIT_REACHED": self = .dailyLimit
        case "COST_LIMIT_REACHED": self = .costLimit
        case "BUDGET_EXHAUSTED": self = .budgetExhausted
        case "RATE_LIMITED": self = .rateLimited
        case "AI_DISABLED": self = .disabled
        case "PROVIDER_UNAVAILABLE": self = .providerUnavailable
        case "CONVERSATION_FULL": self = .conversationFull
        case "NOT_FOUND": self = .notFound
        case "VALIDATION_FAILED", "PAYLOAD_TOO_LARGE": self = .validation
        default: self = .unavailable
        }
    }
}

struct AIChatAPI {
    static let maxMessageCharacters = 2000
    static let maxMessageBytes = 6000

    let origin: URL
    private let session: URLSession
    private let delegate = NoRedirectDelegate()

    init(origin: URL) {
        self.origin = origin
        let configuration = URLSessionConfiguration.ephemeral
        // A completion may take several seconds at the provider.
        configuration.timeoutIntervalForRequest = 60
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        self.session = URLSession(configuration: configuration, delegate: delegate, delegateQueue: nil)
    }

    func send<T: Decodable>(_ method: String, _ path: String, token: String,
                            body: [String: String]? = nil, as type: T.Type) async throws -> T {
        let base = origin.absoluteString.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard let url = URL(string: base + path) else { throw ChatFailure.unavailable }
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
            throw ChatFailure.unavailable
        }
        let (data, response) = received
        guard let http = response as? HTTPURLResponse, data.count <= 262_144 else { throw ChatFailure.invalid }
        if http.statusCode == 200 {
            do { return try JSONDecoder().decode(T.self, from: data) } catch { throw ChatFailure.invalid }
        }
        if let envelope = try? JSONDecoder().decode(ChatErrorEnvelope.self, from: data) {
            throw ChatFailure(code: envelope.error.code)
        }
        throw http.statusCode == 401 ? ChatFailure.unauthorized : ChatFailure.unavailable
    }

    func usage(token: String) async throws -> AIUsage {
        try await send("GET", "/v1/chat/usage", token: token, as: AIUsage.self)
    }

    func conversations(token: String) async throws -> [ChatConversationSummary] {
        try await send("GET", "/v1/chat/conversations", token: token, as: ChatConversationList.self).conversations
    }

    func messages(token: String, conversation: String) async throws -> [ChatMessage] {
        try await send("GET", "/v1/chat/conversations/\(conversation)", token: token,
                       as: ChatConversationDetail.self).messages
    }

    func delete(token: String, conversation: String) async throws {
        _ = try await send("DELETE", "/v1/chat/conversations/\(conversation)", token: token, as: ChatDeleted.self)
    }

    func post(token: String, conversation: String, clientMessage: String, text: String) async throws -> ChatReply {
        try await send("POST", "/v1/chat/messages", token: token,
                       body: ["conversationId": conversation, "clientMessageId": clientMessage, "message": text],
                       as: ChatReply.self)
    }
}

@MainActor
final class AIChatModel: ObservableObject {
    @Published private(set) var messages: [ChatMessage] = []
    @Published private(set) var conversations: [ChatConversationSummary] = []
    @Published private(set) var usage: AIUsage?
    @Published private(set) var sending = false
    @Published private(set) var changingConversation = false
    @Published private(set) var safetyWarningsByMessage: [String: [ChatSafetyWarning]] = [:]
    @Published var input = ""
    @Published var notice: String?

    private let api: AIChatAPI
    private var token: String
    private let onUnauthorized: (String) async throws -> String
    private var conversationID = UUID().uuidString.lowercased()
    // Re-sending after a transient failure reuses the id so the server answers a duplicate exactly once.
    private var pending: (clientID: String, text: String)?

    init(origin: URL, token: String, onUnauthorized: @escaping (String) async throws -> String) {
        api = AIChatAPI(origin: origin)
        self.token = token
        self.onUnauthorized = onUnauthorized
    }

    var remainingCharacters: Int { AIChatAPI.maxMessageCharacters - input.unicodeScalars.count }
    var canSend: Bool {
        !sending && !changingConversation
            && !input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && remainingCharacters >= 0
            && input.utf8.count <= AIChatAPI.maxMessageBytes
    }

    private var canChangeConversation: Bool { !sending && !changingConversation }

    private func request<T>(_ operation: (String) async throws -> T) async throws -> T {
        let used = token
        do {
            return try await operation(used)
        } catch ChatFailure.unauthorized {
            let renewed = try await onUnauthorized(used)
            token = renewed
            return try await operation(renewed)
        }
    }

    func load() async {
        do {
            usage = try await request { try await api.usage(token: $0) }
            conversations = try await request { try await api.conversations(token: $0) }
        } catch {
            fail(error)
        }
    }

    func startNewConversation() {
        guard canChangeConversation else { return }
        resetConversation()
    }

    private func resetConversation() {
        conversationID = UUID().uuidString.lowercased()
        messages = []
        pending = nil
        safetyWarningsByMessage = [:]
        notice = nil
    }

    func open(_ summary: ChatConversationSummary) async {
        guard canChangeConversation else { return }
        changingConversation = true
        defer { changingConversation = false }
        do {
            let loaded = try await request { try await api.messages(token: $0, conversation: summary.id) }
            conversationID = summary.id
            messages = loaded
            pending = nil
            safetyWarningsByMessage = [:]
            notice = nil
        } catch {
            fail(error)
        }
    }

    func delete(_ summary: ChatConversationSummary) async {
        guard canChangeConversation else { return }
        changingConversation = true
        defer { changingConversation = false }
        do {
            try await request { try await api.delete(token: $0, conversation: summary.id) }
            if summary.id == conversationID { resetConversation() }
            conversations = try await request { try await api.conversations(token: $0) }
        } catch {
            fail(error)
        }
    }

    func send() async {
        let draft = input
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard canSend else { return }
        let clientID: String
        if let pending, pending.text == text {
            clientID = pending.clientID
        } else {
            clientID = UUID().uuidString.lowercased()
        }
        pending = (clientID, text)
        sending = true
        notice = nil
        defer { sending = false }
        do {
            let reply = try await request {
                try await api.post(token: $0, conversation: conversationID, clientMessage: clientID, text: text)
            }
            pending = nil
            if input == draft { input = "" }
            conversationID = reply.conversationId
            if let warnings = reply.warnings, !warnings.isEmpty {
                safetyWarningsByMessage[reply.assistantMessage.id] = warnings
            }
            for message in [reply.userMessage, reply.assistantMessage] where !messages.contains(message) {
                messages.append(message)
            }
            if let updated = reply.usage { usage = updated }
            conversations = (try? await request { try await api.conversations(token: $0) }) ?? conversations
        } catch {
            if let failure = error as? ChatFailure, !failure.isRetryable { pending = nil }
            fail(error)
        }
    }

    private func fail(_ error: Error) {
        let failure = (error as? ChatFailure) ?? .unavailable
        notice = failure.message
    }
}

struct AIChatView: View {
    @StateObject private var model: AIChatModel

    init(origin: URL, token: String, onUnauthorized: @escaping (String) async throws -> String) {
        _model = StateObject(wrappedValue: AIChatModel(origin: origin, token: token, onUnauthorized: onUnauthorized))
    }

    var body: some View {
        VStack(spacing: 0) {
            List {
                if let usage = model.usage {
                    Section {
                        let tier = usage.plan == "extended" ? "Erweiterte KI" : "Basis-KI"
                        Text("\(tier): \(usage.callsUsed) von \(usage.callsLimit) Anfragen heute, Tageskontingent zu \(usage.costUsedPercent) % genutzt.")
                            .font(.footnote)
                    }
                }
                Section("Gespräch") {
                    if model.messages.isEmpty {
                        Text("Stellen Sie eine Frage. Geben Sie keine Passwörter oder Zahlungsdaten ein.")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(model.messages) { message in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(message.role == "user" ? "Sie" : "KI")
                                .font(.caption).foregroundStyle(.secondary)
                            Text(message.content)
                            if let warnings = model.safetyWarningsByMessage[message.id] {
                                ForEach(warnings) { warning in
                                    Text(warning.message)
                                        .font(.footnote)
                                        .foregroundStyle(.orange)
                                }
                            }
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
                if !model.conversations.isEmpty {
                    Section("Frühere Gespräche") {
                        ForEach(model.conversations) { summary in
                            Button(summary.title.isEmpty ? "Gespräch" : summary.title) {
                                Task { await model.open(summary) }
                            }
                            .disabled(model.sending || model.changingConversation)
                            .swipeActions {
                                Button("Löschen", role: .destructive) { Task { await model.delete(summary) } }
                                    .disabled(model.sending || model.changingConversation)
                            }
                        }
                    }
                }
                if let notice = model.notice {
                    Section { Text(notice).foregroundStyle(.red) }
                }
            }
            Divider()
            VStack(alignment: .leading, spacing: 8) {
                TextField("Nachricht", text: $model.input, axis: .vertical)
                    .lineLimit(1...5)
                    .textFieldStyle(.roundedBorder)
                HStack {
                    Text("\(max(model.remainingCharacters, 0)) Zeichen übrig")
                        .font(.caption)
                        .foregroundStyle(model.remainingCharacters < 0 ? .red : .secondary)
                    Spacer()
                    Button("Neues Gespräch") { model.startNewConversation() }
                        .disabled(model.sending || model.changingConversation)
                    Button(model.sending ? "Senden …" : "Senden") { Task { await model.send() } }
                        .buttonStyle(.borderedProminent)
                        .disabled(!model.canSend)
                }
            }
            .padding()
        }
        .navigationTitle("KI-Assistent")
        .task { await model.load() }
    }
}
