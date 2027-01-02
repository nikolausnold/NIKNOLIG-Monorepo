import SwiftUI
import UniformTypeIdentifiers

/// JSON file handed to the system file exporter; the user decides where it is saved.
struct AccountExportDocument: FileDocument {
    static var readableContentTypes: [UTType] { [.json] }

    let data: Data

    init(data: Data) { self.data = data }

    init(configuration: ReadConfiguration) throws {
        data = configuration.file.regularFileContents ?? Data()
    }

    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
        FileWrapper(regularFileWithContents: data)
    }
}

/// Settings of one app: its own account, data export and permanent account deletion. The session object belongs to
/// exactly one app, so nothing here can reach the account, token or backend of the other app.
struct AccountSettingsView: View {
    @ObservedObject var billing: StoreBilling
    /// Removes the app-specific local data (learning profile, support queue and its key) after a deletion.
    let eraseLocalData: () throws -> Void

    @State private var exportDocument = AccountExportDocument(data: Data())
    @State private var exportFileName = "account-export.json"
    @State private var showingExporter = false
    @State private var showingDeletion = false
    @State private var understood = false
    @State private var password = ""
    @State private var showingFinalConfirmation = false
    @State private var working = false
    @State private var info: String?
    @State private var failure: String?
    @State private var deleted = false

    var body: some View {
        Form {
            Section("Konto") {
                if billing.localCleanupPending {
                    Text("Das Konto wurde auf dem Server gelöscht. Lokale Daten konnten nicht vollständig entfernt werden.")
                    if billing.localCleanupRequiresSignOut {
                        Text("Melden Sie sich zuerst ab. Die lokale Löschung entfernt anschließend die Daten dieser App auf diesem Gerät.")
                        Button("Abmelden") { billing.signOut() }
                    } else {
                        Button("Lokale Löschung erneut versuchen", role: .destructive) {
                            failure = nil
                            if billing.retryLocalCleanup(eraseLocalData) {
                                deleted = true
                                resetDeletion()
                            } else {
                                failure = "Lokale Daten konnten nicht vollständig entfernt werden. Bitte erneut versuchen."
                            }
                        }
                    }
                } else if billing.signedIn {
                    Text(billing.accountEmail.map { "Angemeldet als \($0)" } ?? "Kontodaten werden geladen …")
                    Button("Abmelden") { billing.signOut() }
                } else if deleted {
                    Text("Ihr Konto wurde gelöscht. Alle Kontodaten dieser App sind entfernt.")
                } else {
                    Text("Sie sind nicht angemeldet. Die Anmeldung finden Sie unter „Abo und KI-Verbrauch“.")
                        .foregroundStyle(.secondary)
                }
            }
            if billing.signedIn && !billing.localCleanupPending {
                exportSection
                deletionSection
            }
            if let info {
                Section { Text(info) }
            }
            if let failure {
                Section { Text(failure).foregroundStyle(.red) }
            }
        }
        .navigationTitle("Einstellungen")
        .disabled(working)
        .task {
            await billing.restoreSession(preserveRejectedCredentials: true)
            await billing.loadAccountProfile()
        }
        .fileExporter(isPresented: $showingExporter, document: exportDocument, contentType: .json,
                      defaultFilename: exportFileName) { result in
            exportDocument = AccountExportDocument(data: Data())
            switch result {
            case .success: info = "Der Export wurde gespeichert."
            case .failure(let error):
                if (error as? CocoaError)?.code != .userCancelled { failure = "Der Export konnte nicht gespeichert werden." }
            }
        }
        .confirmationDialog("Konto endgültig löschen?", isPresented: $showingFinalConfirmation,
                            titleVisibility: .visible) {
            Button("Konto endgültig löschen", role: .destructive) { deleteAccount() }
            Button("Abbrechen", role: .cancel) {}
        } message: {
            Text("Ihr Konto und alle zugehörigen Daten werden dauerhaft gelöscht. Das kann nicht rückgängig gemacht werden.")
        }
    }

    private var exportSection: some View {
        Section("Datenexport") {
            Text("Exportiert Ihre Kontodaten und die in dieser App gespeicherten Daten als JSON-Datei. Die Datei wird erst auf Ihrem Gerät gespeichert, wenn Sie einen Ort wählen.")
                .foregroundStyle(.secondary)
            Button("Meine Daten exportieren") { exportData() }
        }
    }

    private var deletionSection: some View {
        Section("Konto löschen") {
            if showingDeletion {
                Text("Das Konto, Ihre Daten auf dem Server dieser App und alle lokalen Daten auf diesem Gerät werden dauerhaft gelöscht. Käufe im App Store werden dadurch nicht erstattet; Abonnements kündigen Sie bei Apple.")
                SecureField("Passwort zur Bestätigung", text: $password).textContentType(.password)
                Toggle("Ich möchte mein Konto dauerhaft löschen.", isOn: $understood)
                Button("Konto löschen …", role: .destructive) { showingFinalConfirmation = true }
                    .disabled(!understood || password.isEmpty)
                Button("Abbrechen") { resetDeletion() }
            } else {
                Button("Konto löschen …", role: .destructive) {
                    info = nil
                    failure = nil
                    showingDeletion = true
                }
            }
        }
    }

    private func resetDeletion() {
        password = ""
        understood = false
        showingDeletion = false
    }

    private func exportData() {
        info = nil
        failure = nil
        working = true
        Task { @MainActor in
            defer { working = false }
            switch await billing.exportAccount() {
            case .ready(let file):
                exportDocument = AccountExportDocument(data: file.data)
                exportFileName = file.fileName
                showingExporter = true
            case .signedOut:
                failure = "Die Anmeldung ist abgelaufen. Bitte erneut anmelden."
            case .failed(let message):
                failure = message
            }
        }
    }

    private func deleteAccount() {
        let secret = password
        password = ""
        info = nil
        failure = nil
        working = true
        Task { @MainActor in
            defer { working = false }
            switch await billing.deleteAccount(password: secret, eraseLocalData: eraseLocalData) {
            case .deleted:
                deleted = true
                resetDeletion()
            case .localCleanupPending:
                resetDeletion()
                failure = "Das Konto wurde auf dem Server gelöscht. Bitte versuchen Sie die lokale Löschung erneut."
            case .signedOut:
                failure = "Die Anmeldung ist abgelaufen. Bitte erneut anmelden."
            case .failed(let message):
                failure = message
            }
        }
    }
}
