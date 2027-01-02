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

Diese Entscheidungsvorlage kann nach menschlicher Prüfung gemergt werden;
Automerge ist ausgeschlossen. Ein Dokumentations-Merge ist weder eine
Implementierungs- noch eine Produktivfreigabe und schließt D-12 nicht ab.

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
- Erfolgstests gegen einen nichtproduktiven Dienst: nur mit genehmigten
  synthetischen Testidentitäten; keine produktiven Schlüssel, Tokens oder Nutzerdaten.
- iOS-Build/-Test: erfordert macOS/Xcode (`.github/workflows/ios-build.yml`);
  in dieser Umgebung nicht ausführbar, daher kein Build-Nachweis.

## 2. D-01 – App-Grenzen: Entscheidungsblatt je App

Bereits bestätigt (Prüfprotokoll): Produktzuordnung; keine Infrastruktur-Erkennung
in NIKNOLIG; Elektro-Engel-Erkennung/Reparaturhinweise nur in Defense. Offen sind
die folgenden Zeilen. Je App ein eigenes Blatt ausfüllen.

Für jede Zeile sind Akteur, konkrete Daten/Ressource, Aktion und Zweck sowie
Quelle, Ziel/Empfänger und Aufbewahrung getrennt zu bestätigen. Eine Entscheidung
für eine App oder Aktion gilt nicht für andere Zeilen.

| App / Akteur | Daten, Aktion und Zweck | Richtung, Ziel/Empfänger und Auslöser | Entscheidung |
| --- | --- | --- | --- |
| NIKNOLIG / Endnutzer | Eigene Konten-/Profildaten ansehen; Zweck und genaue Felder festlegen | Anzeige in der App; Datenquelle und Aufbewahrung je Feld festlegen | OFFEN |
| NIKNOLIG / Endnutzer | Eigene Profil-/Aufgabendaten anlegen oder ändern; Zweck und genaue Felder festlegen | App → jeweiliger lokaler oder Backend-Speicher; Felder und Sync-Auslöser festlegen | OFFEN |
| NIKNOLIG / Endnutzer | Eigene Konto-/Profildaten löschen; Umfang und Zweck festlegen | App → jeweiliger Speicher; Löschung/Backups und Fristen festlegen | OFFEN |
| NIKNOLIG / Endnutzer | Bei aktivierter Kontolöschung die Weitergabe der Konto-ID an Supabase zur Entscheidung stellen | Backend → Auth-Admin-API des für NIKNOLIG konfigurierten Supabase-Projekts; getrennt von lokaler und eigener Backend-Löschung sowie deren Fristen festlegen | OFFEN |
| NIKNOLIG / Endnutzer | Gedächtnis-Freitext: Einwilligung erteilen/widerrufen, Inhalte speichern, abrufen und löschen sowie deren Nutzung als Assistenzkontext; Geltungsbereich und Folgen des Widerrufs festlegen | App ↔ Backend; Einwilligungsbeleg, Speicher-/Abrufberechtigung, Kontextnutzung, Löschung und Aufbewahrung festlegen | OFFEN |
| NIKNOLIG / Endnutzer (Android) | Kontodaten als JSON exportieren; Umfang je aktivierter Funktion (einschließlich Geräte-, Chat- und Gedächtnisdaten) festlegen | Nutzerinitiierter Export → vom Nutzer gewählter Dokumentanbieter; Ziel, Zugriff, Aufbewahrung und Löschung festlegen | OFFEN |
| NIKNOLIG / Endnutzer | Eigene Geräteverbindungsnachrichten und Aktivitätseinträge ansehen; Kommunikationszweck und Datenumfang festlegen | App zeigt app-eigene Einträge; lokaler Speicher und Backend-Sync je Datentyp festlegen | OFFEN |
| NIKNOLIG / Endnutzer | Nachricht an ein verbundenes Gerät senden; Empfänger, Zweck und Inhalt festlegen | NIKNOLIG → bestätigte Zielinstallation; derzeitige Geräteverbindung ist nicht als freigegeben vorausgesetzt | OFFEN |
| NIKNOLIG / Endnutzer (Android) | Nachrichten zunächst lokal im Postausgang ablegen und verzögert synchronisieren; Zugriff, Aufbewahrung und Löschung im Postausgang und Backend getrennt festlegen | Bei aktivem `alerts:send`-Grant: Android-App → Backend als `message`-Ereignis für die Zielinstallation; Zugriff, Fristen und Löschung je Speicher entscheiden | OFFEN |
| NIKNOLIG / Endnutzer (Android) | App-Installation registrieren, Geräte koppeln oder trennen; zulässige Akteure, Installations-/Gerätekennungen und Zweck festlegen | NIKNOLIG-Installation ↔ konkrete Zielinstallation über gemeinsames Backend; Registrierung, Kopplung und Trennung als getrennte Aktionen bestätigen | OFFEN |
| NIKNOLIG / Endnutzer (Android) | Lokale Kopplungsangebote suchen und ein Angebot ankündigen; App-Bereich und Gerätename (Hersteller/Modell) als offengelegte Daten bestätigen | Android-NSD/mDNS im lokalen Netzwerk; Ankündigung vor Bestätigung eines Zielgeräts; Suche und Ankündigung getrennt bewerten | OFFEN |
| NIKNOLIG / Endnutzer (Android) | Gerichtete Geräteberechtigungen erteilen oder widerrufen; Aktionen, Ressourcen, Datenfelder und Zweck festlegen | Quellinstallation → konkret benannte Zielinstallation; Berechtigungsrichtung, Grant-Erstellung, Widerruf und Wirksamkeit festlegen | OFFEN |
| NIKNOLIG / Endnutzer (Android) | Eigene App-Installation widerrufen; Beendigung aller Gerätesitzungen und Verbindungen sowie Löschung registrierter Push-Tokens bestätigen | NIKNOLIG-Installation → gemeinsames Backend; Umfang, Auslöser, Wirksamkeit und Fristen für Sitzungen, Verbindungen und Push-Tokens festlegen | OFFEN |
| NIKNOLIG Defense / Endnutzer | Eigene Konten-/Profildaten ansehen; Zweck und genaue Felder festlegen | Anzeige in der App; Datenquelle und Aufbewahrung je Feld festlegen | OFFEN |
| NIKNOLIG Defense / Endnutzer | Eigene Profil-/Aufgabendaten anlegen oder ändern; Zweck und genaue Felder festlegen | App → jeweiliger lokaler oder Backend-Speicher; Felder und Sync-Auslöser festlegen | OFFEN |
| NIKNOLIG Defense / Endnutzer | Eigene Konto-/Profildaten löschen; Umfang und Zweck festlegen | App → jeweiliger Speicher; Löschung/Backups und Fristen festlegen | OFFEN |
| NIKNOLIG Defense / Endnutzer | Bei aktivierter Kontolöschung die Weitergabe der Konto-ID an Supabase zur Entscheidung stellen | Backend → Auth-Admin-API des für Defense konfigurierten Supabase-Projekts; getrennt von lokaler und eigener Backend-Löschung sowie deren Fristen festlegen | OFFEN |
| NIKNOLIG Defense / Endnutzer | Gedächtnis-Freitext: Einwilligung erteilen/widerrufen, Inhalte speichern, abrufen und löschen sowie deren Nutzung als Assistenzkontext; Geltungsbereich und Folgen des Widerrufs festlegen | App ↔ Backend; Einwilligungsbeleg, Speicher-/Abrufberechtigung, Kontextnutzung, Löschung und Aufbewahrung festlegen | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android) | Kontodaten als JSON exportieren; Umfang je aktivierter Funktion (einschließlich Geräte-, Chat-, Gedächtnisdaten und Defense-Freischaltstatus) festlegen | Nutzerinitiierter Export → vom Nutzer gewählter Dokumentanbieter; Ziel, Zugriff, Aufbewahrung und Löschung festlegen | OFFEN |
| NIKNOLIG Defense / Endnutzer | Eigene Geräteverbindungsnachrichten und Aktivitätseinträge ansehen; Kommunikationszweck und Datenumfang festlegen | App zeigt app-eigene Einträge; lokaler Speicher und Backend-Sync je Datentyp festlegen | OFFEN |
| NIKNOLIG Defense / Endnutzer | Nachricht an ein verbundenes Gerät senden; Empfänger, Zweck und Inhalt festlegen | Defense → bestätigte Zielinstallation; derzeitige Geräteverbindung ist nicht als freigegeben vorausgesetzt | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android) | Nachrichten zunächst lokal im Postausgang ablegen und verzögert synchronisieren; Zugriff, Aufbewahrung und Löschung im Postausgang und Backend getrennt festlegen | Bei aktivem `alerts:send`-Grant: Android-App → Backend als `message`-Ereignis für die Zielinstallation; Zugriff, Fristen und Löschung je Speicher entscheiden | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android) | App-Installation registrieren, Geräte koppeln oder trennen; zulässige Akteure, Installations-/Gerätekennungen und Zweck festlegen | Defense-Installation ↔ konkrete Zielinstallation über gemeinsames Backend; Registrierung, Kopplung und Trennung als getrennte Aktionen bestätigen | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android) | Lokale Kopplungsangebote suchen und ein Angebot ankündigen; App-Bereich und Gerätename (Hersteller/Modell) als offengelegte Daten bestätigen | Android-NSD/mDNS im lokalen Netzwerk; Ankündigung vor Bestätigung eines Zielgeräts; Suche und Ankündigung getrennt bewerten | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android) | Gerichtete Geräteberechtigungen erteilen oder widerrufen; Aktionen, Ressourcen, Datenfelder und Zweck festlegen | Quellinstallation → konkret benannte Zielinstallation; Berechtigungsrichtung, Grant-Erstellung, Widerruf und Wirksamkeit festlegen | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android) | Eigene App-Installation widerrufen; Beendigung aller Gerätesitzungen und Verbindungen sowie Löschung registrierter Push-Tokens bestätigen | Defense-Installation → gemeinsames Backend; Umfang, Auslöser, Wirksamkeit und Fristen für Sitzungen, Verbindungen und Push-Tokens festlegen | OFFEN |
| NIKNOLIG / Endnutzer | Health-Status abfragen; nur Erreichbarkeit/Bereitschaft anzeigen | App → gemeinsamer Backend-Host `https://api.niknolig.com`; konkrete Umgebung und Protokollierung festlegen | OFFEN |
| NIKNOLIG / Endnutzer (Android) | Nur `INTERNET` und `POST_NOTIFICATIONS` deklariert; keine Sensor-/BLE-/Mikrofonberechtigung. Netzabrufe bzw. Benachrichtigungen je Zweck festlegen | Android-Berechtigungen; Notwendigkeit und Nutzererwartung bestätigen | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android) | Nur `INTERNET` und `POST_NOTIFICATIONS` deklariert; keine Sensor-/BLE-/Mikrofonberechtigung. Netzabrufe bzw. Benachrichtigungen je Zweck festlegen | Android-Berechtigungen; Notwendigkeit und Nutzererwartung bestätigen | OFFEN |
| NIKNOLIG / Endnutzer | Sensorrechte je Plattform und Zweck festlegen; Infrastruktur-Erkennung bleibt ausgeschlossen | Keine Infrastruktur-Erkennung; Sensoren, Eingaben, Ergebnisse und etwaige lokale Speicherung bestätigen | OFFEN |
| NIKNOLIG Defense / Endnutzer | Zulässige Sensorrechte und Infrastruktur-Erkennung konkret festlegen; Eingaben, Ergebnisse sowie Lese-/Schreibrechte je Zweck bestimmen | On-device-Erkennung; zulässige Infrastruktur, Sensoren, Auslöser und Aufbewahrung festlegen | OFFEN |
| NIKNOLIG Defense / Endnutzer | Elektro-Engels Reparaturhinweise: zulässige Eingaben, Ergebnisse sowie Lese-/Schreib- und Sensorrechte je Zweck festlegen | Elektro-Engel in Defense; Datenquellen, etwaige Sensoren, Verarbeitung und Aufbewahrung bestätigen | OFFEN |
| NIKNOLIG Defense / Endnutzer | Lokale Sicherheitsbefunde ansehen; Diagnosezweck und lokale Aufbewahrung festlegen | On-device-Anzeige; lokale Löschung und Aufbewahrung festlegen | OFFEN |
| NIKNOLIG Defense / Endnutzer | Lokale Sicherheitsprüfung auslösen/planen; nur freigegebene Prüfungen | On-device; Auslöser, Häufigkeit und lokale Aufbewahrung festlegen | OFFEN |
| NIKNOLIG Defense / Endnutzer | Neue lokale Sicherheitsbefunde synchronisieren; Ereignistext kann als `security_warning` übertragen werden | Neue Befunde werden lokal eingereiht; bei aktivierter Synchronisierung und aktiviertem Backend-Geräte-API Defense-App → gemeinsames Backend/Event-Log. Backend-Aufbewahrung und Löschung sind nicht bestätigt | OFFEN |
| NIKNOLIG / gekoppelte Endnutzer-Installation | Ereignisse von Defense abrufen; Ereignistypen und zulässige Felder einschließlich Detailfeld festlegen | Defense → konkret benannte NIKNOLIG-Zielinstallation über aktiven gerichteten `events:read`-Grant; Zielbindung und Aufbewahrung festlegen | OFFEN |
| NIKNOLIG Defense / gekoppelte Endnutzer-Installation | Ereignisse von NIKNOLIG abrufen; Ereignistypen und zulässige Felder einschließlich Detailfeld festlegen | NIKNOLIG → konkret benannte Defense-Zielinstallation über aktiven gerichteten `events:read`-Grant; Zielbindung und Aufbewahrung festlegen | OFFEN |
| NIKNOLIG / Endnutzer | Defense-Diagnosestatus abrufen; Zweck und zurückzugebende Felder bestimmen | Implementierter, nicht freigegebener Android-Abruf über Geräteverbindung und aktiven `status:read`-Grant; NIKNOLIG fragt Defense-Status über den gemeinsamen Backend-Host ab | OFFEN |
| NIKNOLIG Defense / Endnutzer | Defense-Diagnosestatus für NIKNOLIG bereitstellen; konkrete Felder und Zweck bestimmen | Gemeinsames Backend → NIKNOLIG; nur bei ausdrücklich bestätigter, gerichteter Freigabe | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android) | Diagnosestatus und -detail beim Aktualisieren der Geräteverbindungen übertragen, wenn eine ausgehende Lesefreigabe aktiv ist; Auslöser und Felder begrenzen | Defense-Installation → gemeinsames Backend; Upload gesondert vom Abruf genehmigen | OFFEN |
| NIKNOLIG Defense / Backend-Betreiber | Diagnosestatus und -detail in `device_status` speichern; Zweck, Zugriff, Löschung und Frist festlegen | Backend-Statusspeicher; Aufbewahrungsfrist und Löschverfahren einschließlich Backups festlegen | OFFEN |
| NIKNOLIG Defense / Backend-Betreiber | Separates `status_changed`-Ereignis mit Statuswert in `device_events` speichern; Zweck, Zugriff, Löschung und Frist festlegen | Backend-Ereignisspeicher; unabhängig von `device_status` entscheiden, einschließlich Aufbewahrungsfrist und Löschverfahren für Backups | OFFEN |
| NIKNOLIG / Endnutzer (Android und iOS) | Anmeldung/Registrierung; Zugangsdaten an den konfigurierten Supabase-Identitätsanbieter übermitteln | App → konfigurierte Supabase-Projekt-URL; tatsächliches Zielprojekt und Datenregion bestätigen | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android und iOS) | Anmeldung/Registrierung; Zugangsdaten an den konfigurierten Supabase-Identitätsanbieter übermitteln | App → konfigurierte Supabase-Projekt-URL; tatsächliches Zielprojekt und Datenregion bestätigen | OFFEN |
| NIKNOLIG / Endnutzer (Android und iOS) | Passwort-Reset anfordern und abschließen; E-Mail-Adresse, Prüfwert, Weiterleitungsziel und neues Passwort als Daten festlegen | App → konfiguriertes Supabase-Projekt; Reset-Anforderung und spätere Passwortübermittlung getrennt bestätigen | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android und iOS) | Passwort-Reset anfordern und abschließen; E-Mail-Adresse, Prüfwert, Weiterleitungsziel und neues Passwort als Daten festlegen | App → konfiguriertes Supabase-Projekt; Reset-Anforderung und spätere Passwortübermittlung getrennt bestätigen | OFFEN |
| NIKNOLIG / Endnutzer (Android und iOS) | Bei aktivierter E-Mail-Bestätigung bei Registrierung oder erneuter Anforderung E-Mail versenden lassen; E-Mail-Adresse, Bestätigungswert und Weiterleitungsziel festlegen | Supabase/konfigurierter Maildienst → Nutzer; Weiterleitung auf die HTTPS-Seite `/account/confirmed` des Backends; Maildienst, Daten und Aufbewahrung bestätigen | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android und iOS) | Bei aktivierter E-Mail-Bestätigung bei Registrierung oder erneuter Anforderung E-Mail versenden lassen; E-Mail-Adresse, Bestätigungswert und Weiterleitungsziel festlegen | Supabase/konfigurierter Maildienst → Nutzer; Weiterleitung auf die HTTPS-Seite `/account/confirmed` des Backends; Maildienst, Daten und Aufbewahrung bestätigen | OFFEN |
| NIKNOLIG / Endnutzer (Android und iOS) | Lokal gespeichertes Refresh-Token zur Erneuerung und Access-Token zur Abmeldung übermitteln; Sitzungsspeicherung und Widerruf festlegen | App ↔ konfiguriertes Supabase-Projekt; Android unterstützt Abmeldung lokal/auf anderen Geräten/global, iOS nur lokal; Umfang und Aufbewahrung getrennt entscheiden | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android und iOS) | Lokal gespeichertes Refresh-Token zur Erneuerung und Access-Token zur Abmeldung übermitteln; Sitzungsspeicherung und Widerruf festlegen | App ↔ konfiguriertes Supabase-Projekt; Android unterstützt Abmeldung lokal/auf anderen Geräten/global, iOS nur lokal; Umfang und Aufbewahrung getrennt entscheiden | OFFEN |
| NIKNOLIG / Endnutzer (Android und iOS) | Support-Entwurf anfordern; nur Vorgangskennung, App-Kennung, Fehlerklasse und Diagnosecode, kein Fragetext/Gesprächsinhalt | Nach Nutzerbestätigung App → externer E-Mail-Client; Nutzer prüft und sendet selbst. Mail-Anbieter, Region und Aufbewahrung offen | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android und iOS) | Support-Entwurf anfordern; nur Vorgangskennung, App-Kennung, Fehlerklasse und Diagnosecode, kein Fragetext/Gesprächsinhalt | Nach Nutzerbestätigung App → externer E-Mail-Client; Nutzer prüft und sendet selbst. Mail-Anbieter, Region und Aufbewahrung offen | OFFEN |
| NIKNOLIG / Endnutzer (Android und iOS) | Ticket-Metadaten lokal in der Ticket-Warteschlange ablegen, auch ohne E-Mail-Entwurf; Inhalt, Zugriff, Aufbewahrung und Löschung festlegen | Lokale App-Warteschlange; unabhängig von Öffnen oder Versand einer E-Mail entscheiden | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android und iOS) | Ticket-Metadaten lokal in der Ticket-Warteschlange ablegen, auch ohne E-Mail-Entwurf; Inhalt, Zugriff, Aufbewahrung und Löschung festlegen | Lokale App-Warteschlange; unabhängig von Öffnen oder Versand einer E-Mail entscheiden | OFFEN |
| NIKNOLIG / Endnutzer (Android und iOS) | KI-Chat anfordern; vorbereitete Chat-Inhalte zur Antwortverarbeitung | App → Backend → bei aktiviertem Dienst an den konfigurierten Anbieter: OpenAI Responses API (`AI_PROVIDER=openai`, Standard) oder Cloudflare Workers AI (`AI_PROVIDER=cloudflare`); tatsächlichen Empfänger, zulässige Daten, Region und Aufbewahrung bestätigen. `store=false` bezieht sich auf OpenAI-Responses und belegt keine freigegebene Aufbewahrung | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android und iOS) | KI-Chat anfordern; vorbereitete Chat-Inhalte zur Antwortverarbeitung | App → Backend → bei aktiviertem Dienst an den konfigurierten Anbieter: OpenAI Responses API (`AI_PROVIDER=openai`, Standard) oder Cloudflare Workers AI (`AI_PROVIDER=cloudflare`); tatsächlichen Empfänger, zulässige Daten, Region und Aufbewahrung bestätigen. `store=false` bezieht sich auf OpenAI-Responses und belegt keine freigegebene Aufbewahrung | OFFEN |
| NIKNOLIG / Endnutzer (Android und iOS) | Erfolgreiche KI-Dialoge im eigenen Backend-Verlauf speichern, abrufen und löschen; Zugriff, Zweck, Umfang und Fristen festlegen | App ↔ gemeinsames Backend; Speicherung erfolgt unabhängig von `store=false` beim KI-Anbieter; Aufbewahrung und Löschung entscheiden | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android und iOS) | Erfolgreiche KI-Dialoge im eigenen Backend-Verlauf speichern, abrufen und löschen; Zugriff, Zweck, Umfang und Fristen festlegen | App ↔ gemeinsames Backend; Speicherung erfolgt unabhängig von `store=false` beim KI-Anbieter; Aufbewahrung und Löschung entscheiden | OFFEN |
| NIKNOLIG / Endnutzer (Android) | Bei gedächtnisgestützter Assistenz abgerufenen Gedächtnis-Freitext bei gültiger Einwilligung an einen externen KI-Anbieter weitergeben; Inhalt und Zweck festlegen | Backend → konfigurierter KI-Anbieter (OpenAI oder Cloudflare Workers AI); Empfänger, zulässige Daten, Region und Aufbewahrung getrennt vom normalen KI-Chat entscheiden | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android) | Bei gedächtnisgestützter Assistenz abgerufenen Gedächtnis-Freitext bei gültiger Einwilligung an einen externen KI-Anbieter weitergeben; Inhalt und Zweck festlegen | Backend → konfigurierter KI-Anbieter (OpenAI oder Cloudflare Workers AI); Empfänger, zulässige Daten, Region und Aufbewahrung getrennt vom normalen KI-Chat entscheiden | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android) | Defense-Diagnose anfordern; Prompt aus groben Gerätefakten und Sicherheitsbefunden | Defense-App → Backend → bei aktiviertem Dienst an den konfigurierten Anbieter: OpenAI Responses API (`AI_PROVIDER=openai`, Standard) oder Cloudflare Workers AI (`AI_PROVIDER=cloudflare`); tatsächlichen Empfänger, Zweck, zulässige Daten, Region und Aufbewahrung bestätigen. `store=false` bezieht sich auf OpenAI-Responses und belegt keine freigegebene Aufbewahrung | OFFEN |
| NIKNOLIG / Endnutzer (Android) | FCM-Autoinitialisierung: Token sowie Identifikations-/Konfigurationsdaten können an Firebase übertragen werden | Bei vorhandener Firebase-Konfiguration beim Prozessstart, auch bei deaktiviertem Push oder ohne Geräteverbindung; Projekt, Daten und Aufbewahrung bestätigen | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android) | FCM-Autoinitialisierung: Token sowie Identifikations-/Konfigurationsdaten können an Firebase übertragen werden | Bei vorhandener Firebase-Konfiguration beim Prozessstart, auch bei deaktiviertem Push oder ohne Geräteverbindung; Projekt, Daten und Aufbewahrung bestätigen | OFFEN |
| NIKNOLIG / Endnutzer (Android) | FCM-Token beim Backend registrieren; bei konfiguriertem/aktiviertem Push Wake-up auslösen | App → gemeinsames Backend: FCM-Token; Backend → Firebase/FCM: Token und Wake-up-Daten (`type`, `kind`); Firebase/FCM → App: direkte Zustellung. Empfänger, Daten und Aufbewahrung bestätigen | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android) | FCM-Token beim Backend registrieren; bei konfiguriertem/aktiviertem Push Wake-up auslösen | App → gemeinsames Backend: FCM-Token; Backend → Firebase/FCM: Token und Wake-up-Daten (`type`, `kind`); Firebase/FCM → App: direkte Zustellung. Empfänger, Daten und Aufbewahrung bestätigen | OFFEN |
| NIKNOLIG / Endnutzer (Android und iOS) | KI-Abonnement kaufen oder wiederherstellen; pseudonyme Kontokennung und Kaufnachweis als Daten festlegen | App → Google Play/Apple: pseudonyme Kontokennung; Store → App: Kaufnachweis; App → Backend → jeweiliger Store: Nachweisprüfung. Empfänger, konkrete Daten und Aufbewahrung je Plattform bestätigen; Preise und Produkt-IDs bleiben außerhalb dieser Entscheidung | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android und iOS) | KI-Abonnement kaufen oder wiederherstellen; pseudonyme Kontokennung und Kaufnachweis als Daten festlegen | App → Google Play/Apple: pseudonyme Kontokennung; Store → App: Kaufnachweis; App → Backend → jeweiliger Store: Nachweisprüfung. Empfänger, konkrete Daten und Aufbewahrung je Plattform bestätigen; Preise und Produkt-IDs bleiben außerhalb dieser Entscheidung | OFFEN |
| NIKNOLIG Defense / Endnutzer (Android und iOS) | Einmalige Defense-Freischaltung kaufen oder wiederherstellen; pseudonyme Kontokennung und Kaufnachweis als Daten festlegen | App → Google Play/Apple: pseudonyme Kontokennung; Store → App: Kaufnachweis; App → Backend → jeweiliger Store: Nachweisprüfung. Empfänger, konkrete Daten und Aufbewahrung je Plattform bestätigen; Preise und Produkt-IDs bleiben außerhalb dieser Entscheidung | OFFEN |
| NIKNOLIG / Endnutzer (je App getrennt) | Rechtsgrundlage, Einwilligung, Datenregion, Aufbewahrung und Löschung für NIKNOLIG-Daten festlegen | Jeweiliges Ziel/Backend/Empfänger; keine pauschale appübergreifende Freigabe | OFFEN |
| NIKNOLIG Defense / Endnutzer (je App getrennt) | Rechtsgrundlage, Einwilligung, Datenregion, Aufbewahrung und Löschung für Defense-Daten festlegen | Jeweiliges Ziel/Backend/Empfänger; Sicherheitsdaten gesondert bewerten | OFFEN |
| Support (je App getrennt) | Auf Nutzeranfrage übermittelten E-Mail-Entwurf bearbeiten; konkrete Rolle und zulässige Nutzung festlegen | Externer Empfänger nach Nutzerprüfung/-versand; Zugriff, Aufbewahrung und Löschung offen | OFFEN |
| Gründer-/Admin-Akteure (je App getrennt) | Privilegierte Rolle und konkrete Aufgaben festlegen; kein pauschaler Inhalts-/Sensorzugriff | Jeweilige App und genehmigte Aktion; Identität, Rollenvergabe, Zweck und unabhängige Freigabe offen | OFFEN |
| NIKNOLIG / Endnutzer | Andere automatisierte Aktionen (keine Notfallabläufe) festlegen; Auslöser, Bestätigung, Abbruch und Offline-Verhalten bestimmen | Richtung, Zielinstallation, Folgen und Aufbewahrung je Aktion festlegen; keine Aktion ist hiermit freigegeben | OFFEN |
| NIKNOLIG Defense / Endnutzer | Andere automatisierte Aktionen festlegen; Auslöser, Bestätigung, Abbruch und Offline-Verhalten bestimmen | Richtung, Zielinstallation, Folgen und Aufbewahrung je Aktion festlegen; keine Aktion ist hiermit freigegeben | OFFEN |
| NIKNOLIG Defense / Endnutzer und Verantwortliche | Defense-Notfallabläufe festlegen; Warnung, Eskalation, Fehlalarm und Verantwortlichkeit sowie Auslöser, Bestätigung, Abbruch und Offline-Verhalten bestimmen | Betroffene Personen, Empfänger, Folgen und Aufbewahrung je Ablauf festlegen; kein Ablauf ist hiermit freigegeben | OFFEN |

Die Bedingungen für die Backend-Registrierung sind keine Opt-in-Grenze für die
Firebase-Autoinitialisierung (siehe [Firebase-Dokumentation](https://firebase.google.cn/docs/cloud-messaging/android/get-started?hl=en)).

Belege für Android-Datenflüsse: `apps/*/src/main/java/com/niknolig/*/DeviceLinkActivity.kt`,
`DeviceLinkSupport.kt`, `SupportActivity.kt`, `PushRegistration.kt`,
`FirebaseSetup.kt`, `NiknoligApplication.kt` bzw. `DefenseApplication.kt`,
`BackgroundSync.kt`, `apps/niknolig-defense/src/main/java/com/niknolig/defense/DefenseSecurityMonitor.kt`
und `backend/push.py`. Für iOS siehe `apps/ios/NIKNOLIGApp.swift`,
`NIKNOLIGDefenseApp.swift` und die jeweiligen `AccountAuthURL`-Build-Einstellungen
in `apps/ios/NIKNOLIG.xcodeproj/project.pbxproj`. Die Firebase-Wake-ups enthalten
`type` und `kind`, aber keine Nachrichtentexte, Namen oder Sicherheitsbefunde;
sie lösen bei aktiven Push- und Sync-Einstellungen eine Synchronisierung über
die Geräteverbindung aus. Defense-`security_warning`-Ereignisse sind davon
getrennte Backend-Daten und haben hier keine bestätigte Aufbewahrungsfrist.

Beide Apps verwenden standardmäßig denselben Backend-Host. Getrennte App-Bereiche
ersetzen keine Entscheidung über logische und technische Datenisolation. Das
Backend-Geräte-API ist opt-in (`DEVICE_API_ENABLED=1`) und bleibt laut
Release-Nachweis **BLOCKED**. Der genannte NIKNOLIG-Abruf von
Defense-Diagnosestatus ist clientseitig implementiert, aber nicht freigegeben;
„kein Cross-App-Datenfluss“ wäre daher keine zutreffende Beschreibung des
Implementierungsstands.

Erforderliche Bestätigungen: Produktverantwortliche **je App**, Security,
Datenschutz/Recht. Rolle, Datum und Dokumentversion sind festzuhalten.

## 3. D-02 – Authentifizierung: Entscheidungsblatt je App

| Punkt | Vorschlag (Entwurf) | Entscheidung NIKNOLIG | Entscheidung Defense |
| --- | --- | --- | --- |
| Prüfpunkt | Ist-Stand / noch festzulegen | Entscheidung NIKNOLIG | Entscheidung Defense |
| --- | --- | --- | --- |
| Supabase-Projekt | App-spezifische Build-Werte existieren; sie belegen keine getrennten oder tatsächlich verwendeten Projekte. Sind alle drei app-spezifischen Backend-`*_AUTH_*`-Werte nicht gesetzt, fällt die Prüfung auf gemeinsame `AUTH_*`-Werte zurück; ein unvollständiger app-spezifischer Satz ist ein Konfigurationsfehler. | Zielprojekt/Ref und tatsächlichen Wert bestätigen: OFFEN | Zielprojekt/Ref und tatsächlichen Wert bestätigen: OFFEN |
| Identitätsanbieter | Anbieterfreigabe ist eine eigene Entscheidung, unabhängig von Projekt und Konfiguration; Optionen sind ein geprüfter Identitätsanbieter oder vorerst kein Login. Kein Anbieter wird hiermit zugelassen | Supabase/anderer Anbieter oder vorerst kein Login: OFFEN | Supabase/anderer Anbieter oder vorerst kein Login: OFFEN |
| Issuer | `https://<projekt>.supabase.co/auth/v1`; konkrete Projekt-URL für jede App einzeln bestätigen | OFFEN | OFFEN |
| Audience | `backend/production.env.example` setzt für beide Apps `authenticated`; keine app-eigene Audience ist dadurch nachgewiesen. Bei gemeinsamem Issuer sind unterschiedliche Audiences derzeit nicht unterstützt: Das Backend kann ein Defense-Token mit nur Defense-Audience bereits bei der NIKNOLIG-Prüfung ablehnen | Gewünschten Wert und Konfiguration bestätigen: OFFEN | Gewünschten Wert und Konfiguration bestätigen: OFFEN |
| Registrierung und Identitätsprüfung | Verfahren und Nachweis vor Kontoaktivierung festlegen; privilegierte Rollen separat und app-gebunden vergeben. Keine Identitätsprüfung oder produktive Rollenfreigabe ist hiermit belegt | Verfahren/Nachweis: OFFEN; Rollenvergabe: OFFEN | Verfahren/Nachweis: OFFEN; Rollenvergabe: OFFEN |
| Rollen | App-getrennte Rollen; kein gemeinsames App-Konto oder appübergreifende Sitzung | Rollen/Akteure: OFFEN | Rollen/Akteure: OFFEN |
| Unabhängige Zweitfreigabe | Rollenvergabe und hochriskante Policy-Änderungen je App benötigen eine unabhängige zweite verantwortliche Person; Prozess, Unabhängigkeit, Protokollierung und technische Durchsetzung festlegen | Verfahren und Durchsetzung je Vorgang: OFFEN | Verfahren und Durchsetzung je Vorgang: OFFEN |
| MFA | Administrative Konten und Hochrisiko-Rollen müssen verpflichtend starke MFA verwenden (Spezifikation Abschnitt 4); phishing-resistente Passkeys/Sicherheitsschlüssel sind Ziel, erlaubte Verfahren bleiben zu entscheiden | Stärke, Verfahren und Durchsetzung: OFFEN | Stärke, Verfahren und Durchsetzung: OFFEN |
| Recovery | Passwort-Reset allein belegt keine Identitätsprüfung oder sichere Wiederherstellung; Recovery darf MFA, Identität oder App-Scope nicht herabstufen | Identitätsnachweis, MFA-Erhalt, unabhängige Freigabe: OFFEN | Identitätsnachweis, MFA-Erhalt, unabhängige Freigabe: OFFEN |
| Konto-JWT-Vertrag | Bestehender Authentifizierungsvertrag: `exp/iss/aud/sub`, Signaturalgorithmus, `app_metadata.app_area`; belegt nur Kontoauthentifizierung im App-Bereich | Werte/Prüfung: OFFEN | Werte/Prüfung: OFFEN |
| Installationsbindung | Separater Besitznachweis einer registrierten App-Installation; Konto-JWT allein beweist weder Gerätebesitz noch Installationsbindung | Nachweis, Ablauf und Widerruf: OFFEN | Nachweis, Ablauf und Widerruf: OFFEN |
| Aktionsbegrenzung | Separater Nachweis und serverseitige Prüfung konkret erlaubter Aktionen, Ressource, Zweck, Zielinstallation und aktueller Zustimmung; Konto-JWT/App-Scope allein ist keine Aktionsfreigabe | Allowlist und Durchsetzung je Aktion: OFFEN | Allowlist und Durchsetzung je Aktion: OFFEN |
| Laufzeit/Erneuerung/Widerruf | Gehört zu D-06; keine Aussage über Gerätebindung oder Aktionsfreigabe ableiten | OFFEN | OFFEN |
| Datenregion, Betreiber | Supabase-Zielregion, Identitäts-/Backend-Verantwortliche und Betreiber benennen | OFFEN | OFFEN |

Erforderliche Bestätigungen je App: Produktverantwortliche, Security/
unabhängige Security-Prüfung, Datenschutz/Recht, Identitäts- und
Backend-Verantwortliche sowie Betreiber. Rolle, Datum und Dokumentversion sind
festzuhalten. Tests für Erfolgsfälle nur mit schriftlich genehmigten synthetischen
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

Bis zu den jeweiligen Freigaben: keine Implementierungs- oder
Produktivfreigabe und kein Umgehen von Stop-Gates. Der Merge dieser
Dokumentationsvorlage erfordert ausschließlich menschliche Prüfung; er ist keine
Freigabe der darin offenen Entscheidungen.
