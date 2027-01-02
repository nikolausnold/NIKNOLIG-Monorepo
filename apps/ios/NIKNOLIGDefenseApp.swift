import Foundation
import SwiftUI

@main
struct NIKNOLIGDefenseApp: App {
    var body: some Scene {
        WindowGroup {
            DefenseHomeView()
        }
    }
}

private enum DefenseRoute: Hashable {
    case profile
    case support
    case billing
    case settings
}

/// Removes everything this app stored locally for the account: preferences (learning profile), the support queue and
/// its encryption key. Called only after the backend confirmed the account deletion.
private func eraseDefenseLocalData() throws {
    guard let bundle = Bundle.main.bundleIdentifier else { throw AccountLocalCleanup.Failure.missingBundleIdentifier }
    try AccountLocalCleanup.eraseSupportData(
        eraseQueue: { try UserDefaultsSupportTicketStore(key: "support_queue_v1").eraseAll() },
        deleteKey: { SecureSupportPayloadCipher().deleteKey() })
    UserDefaults.standard.removePersistentDomain(forName: bundle)
}

private enum NIKNOLIGDefenseOfficialWebsite {
    static let url = URL(string: "https://defense.niknolig.com/")
}

private enum DefenseHealthState: Equatable {
    case notChecked
    case notConfigured
    case checking
    case live
    case ready
    case timedOut
    case networkError
    case httpError(Int)
    case invalidResponse
}

private enum DefenseHealthEndpoint: String {
    case live
    case ready
}

private struct DefenseHomeView: View {
    @State private var path: [DefenseRoute] = []
    @StateObject private var billing = StoreBilling(app: .defense)

    var body: some View {
        NavigationStack(path: $path) {
            List {
                Section("Wichtig bei akuter Gefahr") {
                    Text("Diese Vorschau bietet keine Schutz- oder Notruffunktion und übermittelt keinen Standort. Sie ersetzt keinen örtlichen Notruf. Bei akuter Gefahr direkt die örtlichen Rettungsdienste unter der geltenden Notrufnummer kontaktieren.")
                        .foregroundStyle(.secondary)
                }
                Section("NIKNOLIG Defense") {
                    Text("Notfall- und Infrastruktur-Erkennungsfunktionen sind in dieser Version nicht verfügbar.")
                        .foregroundStyle(.secondary)
                    NavigationLink("Lernprofil", value: DefenseRoute.profile)
                    NavigationLink("Support", value: DefenseRoute.support)
                }
                Section("Defense-Zugang") {
                    Text("5 Tage kostenlos testen, danach einmalig 4,99 € (kein Abo). Zusätzlich gibt es einmalig einen kostenlosen Härtefallzugang für 48 Stunden nach Ablauf des Tests. Optional: erweiterte KI für 4,99 € pro Monat, jederzeit kündbar. Test, Kauf und Wiederherstellung sind an Ihr NIKNOLIG-Konto gebunden und werden serverseitig geprüft.")
                    NavigationLink("Zugang, Kauf und KI-Abo", value: DefenseRoute.billing)
                    Text("Sicherheits-, Notfall- und Infrastruktur-Erkennungsfunktionen sind in dieser Vorschau nicht verfügbar. Ein Kauf garantiert keine Notfallhilfe. Bei akuter Gefahr die örtliche Notrufnummer verwenden.")
                        .foregroundStyle(.secondary)
                }
                Section("Konto") {
                    NavigationLink("Einstellungen, Datenexport und Kontolöschung", value: DefenseRoute.settings)
                }
            }
            .navigationTitle("NIKNOLIG Defense")
            .navigationDestination(for: DefenseRoute.self) { route in
                switch route {
                case .profile: DefenseProfileView()
                case .support: DefenseSupportView()
                case .billing: BillingView(billing: billing)
                case .settings: AccountSettingsView(billing: billing, eraseLocalData: eraseDefenseLocalData)
                }
            }
        }
        .tint(Color(red: 0.66, green: 0.87, blue: 0.24))
        .onOpenURL { url in
            AccountLinkInbox.shared.pending = url
            if path.last != .billing { path.append(.billing) }
        }
    }
}

private struct DefenseProfileView: View {
    @AppStorage("learning_enabled") private var learningEnabled = false
    @AppStorage("response_style") private var responseStyle = "concise"
    @AppStorage("session_summary") private var sessionSummary = ""
    @AppStorage("helpful_count") private var helpfulCount = 0
    @AppStorage("unclear_count") private var unclearCount = 0
    @AppStorage("correction_count") private var correctionCount = 0
    @State private var showingClearConfirmation = false
    @State private var status = ""

    var body: some View {
        Form {
            Section("Lernsitzung") {
                Text("Die App sendet diese Zusammenfassung nicht an ein Backend.")
                    .foregroundStyle(.secondary)
                TextField("Zusammenfassung (max. 500 Zeichen)", text: $sessionSummary, axis: .vertical)
                    .lineLimit(3...6)
                    .onChange(of: sessionSummary) { value in
                        if value.count > 500 { sessionSummary = String(value.prefix(500)) }
                    }
                Button("Zusammenfassung speichern") {
                    status = sessionSummary.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                        ? "Keine Zusammenfassung gespeichert."
                        : "Auf diesem Gerät gespeichert."
                }
                Text(status).foregroundStyle(.secondary)
            }
            Section("Lernen") {
                Toggle("Lokales Feedback aktivieren", isOn: $learningEnabled)
                Picker("Antwortstil", selection: $responseStyle) {
                    Text("Kurz").tag("concise")
                    Text("Schritt für Schritt").tag("step_by_step")
                    Text("Ausführlich").tag("detailed")
                }
                .disabled(!learningEnabled)
                Text("Feedback: \(helpfulCount) hilfreich, \(unclearCount) unklar, \(correctionCount) Korrekturen")
                    .foregroundStyle(.secondary)
                Button("Hilfreich") { if learningEnabled { helpfulCount += 1 } }
                    .disabled(!learningEnabled)
                Button("Unklar") { if learningEnabled { unclearCount += 1 } }
                    .disabled(!learningEnabled)
                Button("Korrektur") { if learningEnabled { correctionCount += 1 } }
                    .disabled(!learningEnabled)
            }
            Section {
                Button("Lokale Lerndaten löschen", role: .destructive) {
                    showingClearConfirmation = true
                }
            }
        }
        .navigationTitle("Lernprofil")
        .confirmationDialog(
            "Alle lokalen Lerndaten löschen?",
            isPresented: $showingClearConfirmation,
            titleVisibility: .visible
        ) {
            Button("Löschen", role: .destructive) {
                learningEnabled = false
                responseStyle = "concise"
                sessionSummary = ""
                helpfulCount = 0
                unclearCount = 0
                correctionCount = 0
                status = "Lokale Lerndaten gelöscht."
            }
            Button("Abbrechen", role: .cancel) {}
        } message: {
            Text("Diese Aktion kann nicht rückgängig gemacht werden.")
        }
    }
}

private struct DefenseSupportView: View {
    @State private var healthState: DefenseHealthState = .notChecked
    @State private var showingEmailConfirmation = false
    @State private var emailMessage = ""
    @State private var question = ""
    @State private var answer = ""
    @State private var ticket: EscalationTicket?
    @State private var supportQueueReady = false
    @State private var previousQuestion = ""
    @State private var questionRequestKey = UUID().uuidString
    @State private var manualRequestKey = "MANUAL_\(UUID().uuidString)"
    @State private var payloadCipher = SecureSupportPayloadCipher()
    @State private var supportQueue = SupportEscalationQueue(
        store: UserDefaultsSupportTicketStore(key: "support_queue_v1")
    )
    @Environment(\.openURL) private var openURL

    var body: some View {
        Form {
            Section("Offline-Support") {
                Text("Begrenzte Offline-Antworten sind verfügbar. Es gibt keinen KI-Dienst und keine automatische E-Mail-Übermittlung. Dies ist kein Notfallkanal.")
                    .foregroundStyle(.secondary)
                TextField("Kurze Supportfrage (max. 500 Zeichen)", text: $question, axis: .vertical)
                    .lineLimit(2...4)
                    .onChange(of: question) { value in
                        if value.count > 500 { question = String(value.prefix(500)) }
                        if value != previousQuestion {
                            previousQuestion = value
                            questionRequestKey = UUID().uuidString
                        }
                    }
                    .accessibilityHint("Die eingegebene Frage wird bei neuen Vorgängen nicht gespeichert. Wiederhergestellte ältere Vorgänge können bis zur Migration verschlüsselten Fragetext enthalten.")
                Button("Offline-Antwort anzeigen", action: answerQuestion)
                if !answer.isEmpty {
                    Text(answer).accessibilityAddTraits(.updatesFrequently)
                }
            }
            Section("Backend-Verbindung") {
                Text(stateDescription)
                    .accessibilityAddTraits(.updatesFrequently)
                Button("API-Erreichbarkeit prüfen (Liveness)") { checkBackend(endpoint: .live) }
                    .disabled(healthState == .checking)
                Button("Backend-Bereitschaft prüfen (Readiness)") { checkBackend() }
                    .disabled(healthState == .checking)
            }
            if let websiteURL = NIKNOLIGDefenseOfficialWebsite.url {
                Section("Website") {
                    Link("Offizielle Website öffnen", destination: websiteURL)
                }
            }
            Section("E-Mail-Support") {
                Text("Bei neu angelegten Vorgängen wird der Fragetext weder gespeichert noch übertragen; verschlüsselt wird nur ein leerer Platzhalter. Wiederhergestellte ältere Vorgänge können bis zur Migration beim Öffnen des Supports oder bis zur Löschung noch verschlüsselten Fragetext enthalten. Die lokale Warteschlange liegt in einer app-privaten Datei, die von iCloud-Backups ausgeschlossen wird; vor der Migration erstellte Backups können alte verschlüsselte Payloads enthalten. Lokal bleiben Vorgangskennung, App, zufälliger Request-Key, feste Codes, Zeitpunkt, Versuche und Übergabestatus. Nach Bestätigung enthält der E-Mail-Entwurf nur Vorgangskennung, App und feste Codes, keinen Fragetext.")
                    .foregroundStyle(.secondary)
                Button("E-Mail-Entwurf öffnen") { showingEmailConfirmation = true }
                if let ticket {
                    Text("Vorgemerkt: \(ticket.id.uuidString). Versand ist nicht bestätigt.")
                        .font(.footnote)
                    if ticket.handoffState == .uncertain {
                        Text("Übergabestatus unklar. Prüfe zuerst die E-Mail-App, um doppelte Entwürfe zu vermeiden.")
                    }
                    if ticket.handoffState == .handedOff {
                        Text("An die E-Mail-App übergeben; dies bestätigt keinen Versand.")
                        Button("E-Mail wurde gesendet") { markTicketSent() }
                    }
                    Button("Lokalen Vorgang löschen", role: .destructive, action: deleteTicket)
                    Text("Löschen entfernt nur diesen lokalen Vorgang. Entwürfe oder gesendete E-Mails in der E-Mail-App werden nicht gelöscht oder zurückgerufen.")
                        .font(.footnote)
                }
            }
            if !emailMessage.isEmpty {
                Text(emailMessage).foregroundStyle(.secondary)
            }
        }
        .navigationTitle("Support")
        .onAppear(perform: loadTicket)
        .confirmationDialog(
            "E-Mail-Entwurf öffnen?",
            isPresented: $showingEmailConfirmation,
            titleVisibility: .visible
        ) {
            Button("E-Mail öffnen") { openSupportEmail() }
            Button("Abbrechen", role: .cancel) {}
        } message: {
            Text("Empfänger: n_nold@hotmail.com. Der Entwurf enthält nur eine zufällige Vorgangskennung, die App und feste Fehler- und Diagnosecodes. Frage, Lernprofil und Gesprächsdaten werden nicht übernommen. Nichts wird automatisch gesendet. Prüfe den Entwurf und sende selbst.")
        }
    }

    private var stateDescription: String {
        switch healthState {
        case .notChecked: "Noch nicht geprüft. Die Health-Abfrage startet nur nach deiner Aktion."
        case .notConfigured: "Nicht konfiguriert. Es wurde keine Verbindung versucht."
        case .checking: "Verbindung wird geprüft …"
        case .live: "API-Prozess erreichbar. Dies bestätigt weder Datenbankbereitschaft noch KI- oder Produktfunktionen."
        case .ready: "Backend meldet Bereitschaft. Das bestätigt weder KI- noch Produktfunktionen."
        case .timedOut: "Zeitüberschreitung. Prüfe deine Internetverbindung und versuche es erneut."
        case .networkError: "Backend nicht erreichbar. Prüfe Internetverbindung und HTTPS-Verbindung; versuche es später erneut."
        case .httpError(let status): "Backend antwortet mit HTTP \(status). Versuche es später erneut oder nutze den E-Mail-Support."
        case .invalidResponse: "Backend-Antwort ungültig. Der Health-Vertrag wurde nicht bestätigt. Versuche es später erneut."
        }
    }

    private func checkBackend(endpoint: DefenseHealthEndpoint = .ready) {
        healthState = .checking
        Task {
            let result = await DefenseHealthClient.check(
                baseURL: Bundle.main.object(forInfoDictionaryKey: "BackendBaseURL") as? String ?? "",
                endpoint: endpoint
            )
            healthState = result
            if result != .ready && result != .live {
                let diagnostic: String
                switch result {
                case .notConfigured: diagnostic = "NOT_CONFIGURED"
                case .invalidResponse: diagnostic = "INVALID_RESPONSE"
                case .timedOut: diagnostic = "TIMED_OUT"
                case .httpError: diagnostic = "HTTP_ERROR"
                default: diagnostic = "NETWORK_ERROR"
                }
                if let encrypted = try? payloadCipher.encrypt("") {
                    enqueue(
                        issue: "BACKEND",
                        diagnostic: diagnostic,
                        requestKey: "BACKEND_\(diagnostic)",
                        encryptedPayload: encrypted
                    )
                }
            }
        }
    }

    private func answerQuestion() {
        guard !question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            answer = "Bitte gib eine kurze Frage ein."
            return
        }
        let result = SupportAssistant.answer(question)
        answer = {
            switch result.code {
            case .backendHealth:
                "Der Verbindungstest prüft nur Backend-Erreichbarkeit, nicht die KI-Verfügbarkeit."
            case .privacy:
                "Fragen werden nur lokal beantwortet. Neue Vorgänge speichern oder übertragen keinen Fragetext und verschlüsseln nur einen leeren Platzhalter. Wiederhergestellte ältere Vorgänge können bis zur Migration beim Öffnen des Supports oder bis zur Löschung noch verschlüsselten Fragetext enthalten. Die Warteschlange liegt in einer app-privaten Datei außerhalb von iCloud-Backups; ältere Backups können noch alte verschlüsselte Payloads enthalten. E-Mail-Entwürfe enthalten keinen Fragetext."
            case .payment:
                "Zahlungsfragen können wir nicht bearbeiten. Wende dich an den Zahlungsanbieter oder Händler; sende keine Zahlungsdaten."
            case .troubleshooting:
                "Starte die App neu und wiederhole den Schritt. Prüfe bei Verbindungsproblemen den Backend-Status. Bleibt der Fehler bestehen, beschreibe ihn im E-Mail-Entwurf."
            case .accountUnavailable:
                "Konten und Passwort-Wiederherstellung sind derzeit nicht verfügbar. Sende niemals dein Passwort."
            case .unresolved:
                "Dafür gibt es keine verlässliche Offline-Antwort. Der Vorgang wird zur persönlichen Klärung vorgemerkt."
            }
        }()
        if result.escalationRequired {
            if let encrypted = try? payloadCipher.encrypt("") {
                enqueue(
                    issue: result.code.rawValue.uppercased(),
                    diagnostic: "UNRESOLVED",
                    requestKey: questionRequestKey,
                    encryptedPayload: encrypted
                )
            } else {
                emailMessage = "Die Anfrage konnte lokal nicht vorgemerkt werden."
            }
        }
    }

    private func enqueue(
        issue: String,
        diagnostic: String,
        requestKey: String,
        encryptedPayload: String
    ) {
        guard supportQueueReady else {
            emailMessage = "Die lokale Warteschlange konnte nicht sicher aktualisiert werden. Es wurde keine E-Mail geöffnet."
            return
        }
        do {
            ticket = try supportQueue.enqueue(
                app: .niknoligDefense,
                requestKey: requestKey,
                issueCode: issue,
                diagnosticCode: diagnostic,
                encryptedPayload: encryptedPayload
            )
        } catch {
            emailMessage = "Die Anfrage konnte nicht sicher vorgemerkt werden. Es wurde keine E-Mail geöffnet."
        }
    }

    private func loadTicket() {
        do {
            try supportQueue.migrateLegacyPayloads(using: payloadCipher)
            supportQueueReady = true
            ticket = try supportQueue.tickets().last(where: { $0.app == .niknoligDefense })
        } catch {
            supportQueueReady = false
            ticket = nil
            emailMessage = "Die lokale Warteschlange konnte nicht sicher aktualisiert werden. Es wurde keine E-Mail geöffnet."
        }
    }

    private func openSupportEmail() {
        guard supportQueueReady else {
            emailMessage = "Die lokale Warteschlange konnte nicht sicher aktualisiert werden. Es wurde keine E-Mail geöffnet."
            return
        }
        if ticket == nil {
            guard let encrypted = try? payloadCipher.encrypt("") else {
                emailMessage = "Die Anfrage konnte lokal nicht vorgemerkt werden."
                return
            }
            enqueue(
                issue: "MANUAL_REQUEST",
                diagnostic: healthState == .notConfigured ? "NOT_CONFIGURED" : "NO_MATCH",
                requestKey: manualRequestKey,
                encryptedPayload: encrypted
            )
        }
        guard let currentTicket = ticket, currentTicket.handoffState == .ready else {
            emailMessage = ticket?.handoffState == .handedOff
                ? "Dieser Vorgang wurde bereits übergeben. Prüfe die E-Mail-App, um doppelte Entwürfe zu vermeiden."
                : "Übergabestatus unklar oder Anfrage nicht vorgemerkt. Prüfe zuerst die E-Mail-App."
            return
        }
        guard currentTicket.canShareMetadata(for: .niknoligDefense) else {
            emailMessage = "Die Vorgangsmetadaten sind ungültig. Nichts wurde geöffnet."
            return
        }
        guard let started = try? supportQueue.beginHandoff(currentTicket.id) else {
            emailMessage = currentTicket.handoffAttempts >= SupportEscalationQueue.maxHandoffAttempts
                ? "Versuche ausgeschöpft. Schreibe manuell an n_nold@hotmail.com und nenne \(currentTicket.id.uuidString)."
                : "Die Warteschlange konnte nicht sicher gespeichert werden."
            return
        }
        var components = URLComponents()
        components.scheme = "mailto"
        components.path = "n_nold@hotmail.com"
        components.queryItems = [
            URLQueryItem(name: "subject", value: "NIKNOLIG Defense Support · \(started.id.uuidString)"),
            URLQueryItem(
                name: "body",
                value: """
                Vorgangskennung: \(started.id.uuidString)
                App: \(started.app.rawValue)
                Fehlerklasse: \(started.issueCode)
                Diagnose: \(started.diagnosticCode)

                Kein Fragetext oder Gesprächsinhalt wurde übernommen. Du musst diese E-Mail selbst prüfen und senden.
                """
            )
        ]
        guard let url = components.url else {
            ticket = try? supportQueue.finishHandoff(started.id, launched: false)
            emailMessage = "Der E-Mail-Entwurf konnte nicht vorbereitet werden."
            return
        }
        openURL(url) { accepted in
            let updated = try? supportQueue.finishHandoff(started.id, launched: accepted)
            guard ticket?.id == started.id else { return }
            ticket = updated
            emailMessage = accepted
                ? "E-Mail-App geöffnet. Nichts wurde gesendet. Prüfe den Entwurf und sende selbst."
                : "Keine E-Mail-App verfügbar. Der Vorgang bleibt vorgemerkt und kann begrenzt erneut versucht werden."
        }
    }

    private func markTicketSent() {
        guard let ticket, (try? supportQueue.complete(ticket.id)) == true else { return }
        self.ticket = nil
        loadTicket()
        emailMessage = "Vorgang auf diesem Gerät abgeschlossen."
    }

    private func deleteTicket() {
        guard let ticket else { return }
        do {
            guard try supportQueue.remove(ticket.id, app: .niknoligDefense) else { return }
            self.ticket = nil
            question = ""
            answer = ""
            loadTicket()
            emailMessage = "Lokaler Vorgang gelöscht. Externe E-Mail-Entwürfe und gesendete E-Mails wurden nicht gelöscht oder zurückgerufen."
        } catch {
            emailMessage = "Der lokale Vorgang konnte nicht gelöscht werden."
        }
    }
}

private enum DefenseHealthClient {
    static func check(baseURL: String, endpoint: DefenseHealthEndpoint = .ready) async -> DefenseHealthState {
        let value = baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard var components = URLComponents(string: value),
              components.scheme?.lowercased() == "https",
              let host = components.host?.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: ".")),
              !host.isEmpty,
              components.user == nil,
              components.password == nil,
              components.path.isEmpty || components.path == "/",
              components.query == nil,
              components.fragment == nil,
              components.port.map({ (1...65535).contains($0) }) ?? true,
              host != "localhost",
              !host.hasSuffix(".localhost"),
              host != "backend.invalid",
              !host.hasSuffix(".invalid"),
              host != "127.0.0.1",
              host != "::1" else {
            return .notConfigured
        }
        components.path = "/health/\(endpoint.rawValue)"
        guard let url = components.url else { return .notConfigured }
        return await withCheckedContinuation { continuation in
            let probe = DefenseHealthProbe(endpoint: endpoint) { state in continuation.resume(returning: state) }
            let configuration = URLSessionConfiguration.ephemeral
            configuration.timeoutIntervalForRequest = 5
            configuration.timeoutIntervalForResource = 5
            configuration.httpShouldSetCookies = false
            configuration.httpCookieStorage = nil
            configuration.urlCredentialStorage = nil
            configuration.urlCache = nil
            let session = URLSession(configuration: configuration, delegate: probe, delegateQueue: nil)
            probe.session = session
            var request = URLRequest(url: url)
            request.setValue("application/json", forHTTPHeaderField: "Accept")
            session.dataTask(with: request).resume()
        }
    }
}

private final class DefenseHealthProbe: NSObject, URLSessionDataDelegate, URLSessionTaskDelegate {
    var session: URLSession?
    private let completion: (DefenseHealthState) -> Void
    private var response: HTTPURLResponse?
    private var data = Data()
    private var completed = false
    private let endpoint: DefenseHealthEndpoint

    init(endpoint: DefenseHealthEndpoint, completion: @escaping (DefenseHealthState) -> Void) {
        self.endpoint = endpoint
        self.completion = completion
    }

    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }

    func urlSession(
        _ session: URLSession,
        dataTask: URLSessionDataTask,
        didReceive response: URLResponse,
        completionHandler: @escaping (URLSession.ResponseDisposition) -> Void
    ) {
        guard let http = response as? HTTPURLResponse else {
            complete(.invalidResponse)
            completionHandler(.cancel)
            return
        }
        guard http.statusCode == 200 else {
            complete(.httpError(http.statusCode))
            completionHandler(.cancel)
            return
        }
        guard http.mimeType?.lowercased() == "application/json" else {
            complete(.invalidResponse)
            completionHandler(.cancel)
            return
        }
        self.response = http
        completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive chunk: Data) {
        guard data.count + chunk.count <= 4_096 else {
            complete(.invalidResponse)
            dataTask.cancel()
            return
        }
        data.append(chunk)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard !completed else { return }
        if let error = error as? URLError {
            complete(error.code == .timedOut ? .timedOut : .networkError)
            return
        }
        guard error == nil,
              response?.statusCode == 200,
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              object.count == 1,
              object["status"] as? String == endpoint.rawValue else {
            complete(.invalidResponse)
            return
        }
        complete(endpoint == .live ? .live : .ready)
    }

    private func complete(_ state: DefenseHealthState) {
        guard !completed else { return }
        completed = true
        completion(state)
        session?.finishTasksAndInvalidate()
    }
}
