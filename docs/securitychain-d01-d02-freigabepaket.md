# SecurityChain-P0 D-01 und D-02: Freigabepaket je App

**Stand: 02.01.2027. Entscheidungsvorlage, nicht genehmigt.** Dieses Dokument
bereitet die menschlichen Entscheidungen zu D-01 (App-Grenzen) und D-02
(Authentifizierung) konkret vor. Es erteilt keine Freigabe, ändert keinen Status
in [Abschnitt 10 der Spezifikation](securitychain-p0-specification.md) oder im
[Gesamtstatus](securitychain-d01-d12-abschlussstatus.md) und lässt
SecurityChain-P0 auf **BLOCKED**. Preismodell, Produkt-IDs und Preise sind nicht
Gegenstand und bleiben unverändert. NIKNOLIG und NIKNOLIG Defense werden
getrennt entschieden; eine Freigabe gilt nie für die andere App.

Alle „Vorschläge" sind Entwürfe zur Bestätigung oder Ablehnung. Nicht
bestätigte Einträge gelten nicht als Allowlist.

## 1. Belegter technischer Ist-Stand (aus dem Repository)

| Aspekt | NIKNOLIG | NIKNOLIG Defense |
| --- | --- | --- |
| Android-Modul / Application-ID | `:niknolig` / `com.niknolig.app` | `:niknolig-defense` / `com.niknolig.defense` |
| iOS-Target / Bundle-ID | `NIKNOLIG` / `com.niknolig.app` | `NIKNOLIG Defense` / `com.niknolig.defense` |
| Android-Berechtigungen | `INTERNET`, `POST_NOTIFICATIONS` | `INTERNET`, `POST_NOTIFICATIONS` |
| Konto-Client | Supabase-Projekt der App (`NIKNOLIG_ACCOUNT_AUTH_*`) | eigenes Projekt (`NIKNOLIG_DEFENSE_ACCOUNT_AUTH_*`) |
| Backend-Token-Prüfung | `NIKNOLIG_AUTH_*`, Claim `app_area=niknolig` | `DEFENSE_AUTH_*`, Claim `app_area=niknolig-defense` |
| Zusätzliche Defense-Oberflächen | – | `SecurityDashboardActivity`, `EntitlementActivity`, `DefenseSecurityMonitor` |

Quellen: `apps/*/src/main/AndroidManifest.xml`, `apps/*/build.gradle.kts`,
`apps/ios/NIKNOLIG.xcodeproj/project.pbxproj`, `backend/authentication.py`.

Für D-02 bereits technisch abgesichert und getestet
(`backend/tests/test_authentication.py`, `test_app_authentication.py`,
`test_authorization.py`): Ablehnung fehlender, ungültiger, abgelaufener,
falsch ausgestellter (Issuer/Audience), falsch gescopter (`app_area`) Tokens;
Tokens gelten nur in der eigenen App; `app_area` nur serverseitig
(`app_metadata`); ein fehlgeschlagener notwendiger JWKS-Abruf führt zur
Ablehnung (fail-closed); nur HTTPS-Supabase-URLs. Der JWKS-Cache gilt 300
Sekunden: Tokens mit darin vorhandenen Schlüsseln können während eines
JWKS-Ausfalls weiterhin geprüft und akzeptiert werden.

**Technisch noch nicht möglich ohne Entscheidung (kein Code ergänzt):**

- Widerrufene Tokens/Sitzungen ablehnen: benötigt D-06 (TTL, Widerrufs-SLA).
- Rollen-/MFA-Durchsetzung: benötigt D-02-Rollen- und MFA-Entscheidung.
- Erfolgstests gegen Live-Dienst: nur mit genehmigten synthetischen Testidentitäten.
- iOS-Build/-Test: erfordert macOS/Xcode (`.github/workflows/ios-build.yml`);
  in dieser Umgebung nicht ausführbar, daher kein Build-Nachweis.

## 2. D-01 – App-Grenzen: Entscheidungsblatt je App

Bereits bestätigt (Prüfprotokoll): Produktzuordnung; keine Infrastruktur-Erkennung
in NIKNOLIG; Elektro-Engel-Erkennung/Reparaturhinweise nur in Defense. Offen sind
die folgenden Zeilen. Je App ein eigenes Blatt ausfüllen.

| Punkt | Vorschlag NIKNOLIG | Vorschlag NIKNOLIG Defense | Entscheidung |
| --- | --- | --- | --- |
| Akteure | Endnutzer; Support (nur vom Nutzer bestätigter E-Mail-Entwurf) | Endnutzer; Support wie NIKNOLIG; Gründerrollen nur nach `founder-roles-and-account-requirements.md`, ohne Inhalts-/Sensorzugriff | OFFEN |
| Ressourcen/Daten | Konto, lokales Profil, Aufgaben, Nachrichten, Support-Entwurf | wie NIKNOLIG plus lokale Sicherheits-/Diagnosedaten | OFFEN |
| Erlaubte Aktionen | lesen/schreiben eigener Daten, Health-Abfrage | wie NIKNOLIG plus lokale Sicherheitsanzeige; keine automatische Reparatur | OFFEN |
| OS-Rechte | nur `INTERNET`, `POST_NOTIFICATIONS` | wie NIKNOLIG; keine Sensor-/BLE-/Mikrofonrechte | OFFEN |
| Richtung/Ziel: Backend | App ↔ eigenes Backend | App ↔ eigenes Backend; kein Cross-App-Datenfluss | NIKNOLIG: OFFEN; Defense: OFFEN |
| Richtung/Ziel: Identitätsanbieter (Android) | App ↔ eigenes Supabase-Projekt über `ACCOUNT_AUTH_URL`, einschließlich Anmeldedaten | App ↔ eigenes Supabase-Projekt über `ACCOUNT_AUTH_URL`, einschließlich Anmeldedaten | NIKNOLIG: OFFEN; Defense: OFFEN |
| Richtung/Ziel: Support (Android) | App → externer E-Mail-Client: nach Nutzerbestätigung Übergabe eines Support-Entwurfs | App → externer E-Mail-Client: nach Nutzerbestätigung Übergabe eines Support-Entwurfs | NIKNOLIG: OFFEN; Defense: OFFEN |
| Richtung/Ziel: Firebase/FCM-Autoinitialisierung (Android) | Bei vorhandener Firebase-Konfiguration Initialisierung beim Prozessstart; FCM-Autoinitialisierung ist nicht abgeschaltet. Token sowie Identifikations- und Konfigurationsdaten können an Firebase übertragen werden, auch bei deaktiviertem Push oder ohne Geräteverbindung | Entsprechende Initialisierung und möglicher Datenfluss zum eigenen Firebase-Projekt | NIKNOLIG: OFFEN; Defense: OFFEN |
| Richtung/Ziel: Firebase/FCM (Android) | Bei konfiguriertem und aktiviertem Push sowie verfügbarer Geräteverbindung: FCM-Token vom eigenen Firebase-Projekt beziehen und beim eigenen Backend registrieren; Backend → FCM → App: Daten-Wake-up für Synchronisierung | Entsprechender Token- und Wake-up-Fluss über das eigene Firebase-Projekt und Backend | NIKNOLIG: OFFEN; Defense: OFFEN |
| Automatische Aktionen/Notfall | keine | keine freigegeben; Auslöser, Bestätigung, Abbruch, Offline je Aktion zu definieren | OFFEN |
| Datenschutz | Rechtsgrundlage, Region, Aufbewahrung, Löschung | zusätzlich Einwilligung für Sicherheitsdaten | OFFEN |

Die Bedingungen für die Backend-Registrierung sind keine Opt-in-Grenze für die
Firebase-Autoinitialisierung (siehe [Firebase-Dokumentation](https://firebase.google.cn/docs/cloud-messaging/android/get-started?hl=en)).

Belege für die Android-Datenflüsse: `apps/*/src/main/java/com/niknolig/*/DeviceLinkActivity.kt`,
`DeviceLinkSupport.kt`, `SupportActivity.kt`, `PushRegistration.kt`,
`FirebaseSetup.kt`, `NiknoligApplication.kt` bzw. `DefenseApplication.kt`,
`BackgroundSync.kt`, `apps/niknolig-defense/src/main/java/com/niknolig/defense/DefenseSecurityMonitor.kt`
und `backend/push.py`. Die Wake-ups enthalten `type` und `kind`, aber keine
Nachrichtentexte, Namen oder Sicherheitsbefunde; sie lösen bei aktiven Push- und
Sync-Einstellungen eine Synchronisierung über die eigene Geräteverbindung aus.

Erforderliche Bestätigungen: Produktverantwortliche **je App**, Security,
Datenschutz/Recht. Rolle, Datum und Dokumentversion sind festzuhalten.

## 3. D-02 – Authentifizierung: Entscheidungsblatt je App

| Punkt | Vorschlag (Entwurf) | Entscheidung NIKNOLIG | Entscheidung Defense |
| --- | --- | --- | --- |
| Identitätsanbieter | Bestehenden Supabase-Client beibehalten, je App eigenes Projekt (bereits so implementiert) | OFFEN | OFFEN |
| Issuer / Audience | `https://<projekt>.supabase.co/auth/v1` / je App eigene Audience; im Code auf `*.supabase.co` beschränkt | OFFEN | OFFEN |
| Rollen | getrennte App-Rollen; kein gemeinsamer Account | OFFEN | OFFEN |
| MFA | für Hochrisiko-Rollen verpflichtend (Spezifikation Abschnitt 4), Normalnutzer zu entscheiden | OFFEN | OFFEN |
| Recovery | Passwort-Reset per PKCE-Code; Bestätigungs-Mail über HTTPS-Seite | OFFEN | OFFEN |
| Token-Vertrag | ES256/RS256, Pflichtclaims `exp/iss/aud/sub`, `app_metadata.app_area` | OFFEN | OFFEN |
| Laufzeit/Erneuerung/Widerruf | gehört zu D-06 | OFFEN | OFFEN |
| Datenregion, Betreiber | Supabase-Region und verantwortliche Stelle benennen | OFFEN | OFFEN |

Erforderliche Bestätigungen: Produkt (je App), unabhängige Security-Prüfung,
Datenschutz. Tests für Erfolgsfälle nur mit schriftlich genehmigten synthetischen
Identitäten.

## 4. Konkrete nächste Schritte (nach Freigabe, je App getrennt)

1. Ausgefüllte Blätter aus Abschnitt 2 und 3 im Freigabenachweis-Format des
   Gesamtstatus ablegen (ein Nachweis je App und Entscheidungspunkt).
2. Nach D-01-Allowlist: Autorisierungstests je Aktion und Ressource ergänzen.
3. Nach D-02-Entscheidung: Rollen-/MFA-Claims im Backend prüfen; Android- und
   iOS-Client je App gegen genehmigte Testidentitäten testen.
4. Android: `android-build.yml` (Assemble, Unit-Tests, Lint) je App.
   iOS: `ios-build.yml` auf macOS/Xcode; Simulator- und Gerätetest.
5. Unabhängige Abnahme (D-12) an Commit und Artefakt binden.

Bis dahin: kein Merge, keine Produktivfreigabe, kein Umgehen von Stop-Gates.
