# Android-/iOS-Architektur und Integrationsplan

**Status:** Architekturplanung, gesperrte KI-Support-Vorbereitung und bestehende
lokale iOS-Vorschauziele. Die separaten NIKNOLIG- und Defense-iOS-Projekte
liegen im externen Repository
[`nikolausnold/nikolausnold-NIKNOLIG-iOS-Monorepo`](https://github.com/nikolausnold/nikolausnold-NIKNOLIG-iOS-Monorepo);
dieses Monorepo überwacht es nur lesend. Das Repository
[`nikolausnold/NIKNOLIG`](https://github.com/nikolausnold/NIKNOLIG) enthält
ebenfalls einen `ios/`-Ordner; das Verhältnis der externen Ablagen ist nicht
nachgewiesen. Die Inventarisierung richtet keine operative App-/Backend-Verbindung
ein. Kein freigegebener API-Endpunkt oder produktiver Dienst. SecurityChain P0
bleibt ein verbindliches Stop-Gate.

**Implementierungsstand 22.10.2026:** Dieses Monorepo enthält zusätzlich die
bestehenden lokalen Vorschauziele in `apps/ios/NIKNOLIG.xcodeproj`; deren
Vorhandensein ändert nicht die externen Projektablagen. NIKNOLIG enthält hier
außerdem die lokale, regelbasierte
Elektro-Engel-Wirklichkeitsanalyse aus `modules/electro-engel/ios`; sie ist keine
generative KI und prüft keine Quellen. Es gibt keine Geräte-, Sensor- oder
Notfallintegration. iOS 16.0 ist vorläufige technische Projekteinstellung,
keine genehmigte Plattformmatrix. Android-Module, deren Gradle-Builds und
Application IDs bleiben davon getrennt und unverändert.

## 1. Bestand: wiederverwenden statt duplizieren

Die Android-Apps sind die bestehenden Gradle-Module `:niknolig` und
`:niknolig-defense` unter `apps/`. Sie haben getrennte Application IDs und
bleiben in ihrer Zuständigkeit unverändert. Dieses Dokument autorisiert keine
Änderung in den Android-Quell-Repositories.

Beide Module verwenden die gemeinsame Bibliothek `:electro-engel-core` für den
lokalen Elektro-Engel-Analyzer und `:support-core` für gemeinsame Support-
Komponenten. Die App-Module hängen nicht voneinander ab; Bibliotheksteilung
überträgt weder Identitäten noch Daten oder Berechtigungen. Der gemeinsame
Analyzer ist deterministische lokale Logik, kein KI-Gateway-Client.

`backend/` ist bereits die gemeinsame, plattformneutrale Vertragsquelle:

| Bestehende Quelle | Tatsächlicher Umfang | Grenze |
| --- | --- | --- |
| `backend/openapi.yaml` | OpenAPI 3.1 mit nicht-sensitiven Health-Routen und einem stabilen Fehlercode-Katalog | Keine App-, Geräte-, Profil-, Authentifizierungs- oder Synchronisations-API ist implementiert oder freigegeben. |
| `backend/contracts/device-consent-v1.schema.json` | Geräte- und zweckgebundener Zustimmungsentwurf | Ein gültiges JSON-Objekt beweist weder Identität noch Berechtigung. |
| `backend/contracts/consent-audit-event-v1.schema.json` | Minimierte Metadaten für Consent-Ereignisse | Keine Nachrichten-, Sensor- oder sonstigen Nutzdaten. |
| `backend/contracts/sensor-capability-v1.schema.json` und `sensor-summary-v1.schema.json` | Laufzeitfähigkeit und abgeleitete Sensordaten | Deklarative Verträge, keine Sensor-Runtime und keine Übertragungsfreigabe. |
| `backend/migrations/001_initial_contract.sql` | Vorschlag für App-Bereiche, Installationen und Geräte-Link-Lifecycle | Nicht angewendet; ein Link verleiht keine appübergreifende Aktionserlaubnis. |
| `backend/tests/test_contracts.py` | Statische Invarianten und optionale JSON-Schema-2020-12-Validierung | Zusätzliche KI-Mock-/HTTP-Tests sind keine Plattform-/Geräte- oder Produktivabnahme. |

Die Fehlercodes in OpenAPI und ihre HTTP-Zuordnung sind in
[`backend/README.md`](../backend/README.md) dokumentiert. Das Elektro-Engel-
Architektur- und Migrationsziel steht in
[`electro-engel-architecture-and-migration.md`](electro-engel-architecture-and-migration.md);
die geräte- und sensorbezogenen Grenzen einschließlich Android-Planung in
[`electro-engel-multidevice-sensors.md`](electro-engel-multidevice-sensors.md).

**Vertragslücke, nicht Anlass für doppelte Entwürfe:** Die vorhandenen Dateien
bilden noch keine vollständigen NIKNOLIG-, Defense- oder Elektro-Engel-Produkt-
APIs. Es fehlen insbesondere freigegebene Geschäftsressourcen, Operationen,
Identitäts-/Login-Fluss und Synchronisationsregeln. Diese dürfen erst nach
fachlicher und Security-Freigabe als neue versionierte Verträge ergänzt werden.
Elektro-Engel ist eine Systemfunktion, kein dritter App-Bereich und keine eigene
Sicherheitsdomäne. Die bestätigten
[D-01-Produktgrenzen](securitychain-p0-specification.md#d-01-prüfprotokoll-bestätigte-produktgrenzen-und-offene-detailfreigaben)
trennen allgemeine Systemfunktionen in NIKNOLIG von zusätzlichen Sicherheits-
und Notfallfunktionen in Defense. Infrastruktur-Erkennung und Reparaturhinweise
durch Elektro-Engel gehören ausschließlich zu Defense; keine Infrastruktur-
Erkennung in der normalen NIKNOLIG-App. Lokale Assistenzvorschau ist keine
Infrastruktur-Erkennung. Datenzugriffe, Berechtigungen, automatische Aktionen
und Datenschutzdetails bleiben offen; D-01 ist nicht abgeschlossen.

**Gemeinsame KI-Schnittstelle – vorbereitet, nicht produktiv freigegeben:**
`backend/ai-support.openapi.yaml` beschreibt zwei getrennte Requestformate:
`POST /support` akzeptiert genau `app` und `message` und setzt `feature=support`;
`POST /v1/ai/support` akzeptiert `app`, `feature` und `prompt` und kann auch
`electro-engel` auswählen. Die Pfade sind keine Payload-Aliase. ASGI und Caddy
registrieren die Routen; der standardmäßige
`SupportService` ist jedoch deaktiviert und hat weder einen aktiven Provider noch
einen Authenticator, der Anfragen akzeptiert. Ein registrierter HTTP-Pfad ist
weder ein produktiver Authentifizierungsdienst noch eine P0-Freigabe.

Der bestehende Contract begrenzt Requests, verlangt einen unabhängig verifizierten
Bearer-Principal, prüft serverseitig `principal.app == request.app` und
`ai:<feature>` für genau diesen App-Bereich und gibt nur untrusted Plain Text
oder generische Fehlercodes zurück. Bei fehlender Authentifizierung/
Autorisierung, Provider-, Audit- oder Quota-Fehlern wird kontrolliert abgebrochen;
es gibt keinen synthetischen KI-Fallback. Audit-Metadaten dürfen keine Prompts,
Antworten, Tokens oder Subject-IDs enthalten. Der App-Wert im JSON ist eine Scope-Angabe,
kein Identitätsnachweis. Ein späterer Client muss sein eigenes, app-gebundenes
Zugriffstoken verwenden; Tokens, Providerzugänge und Nutzerkennungen dürfen nicht
in die andere App, den Request-Body, Logs oder Git übertragen werden. TLS,
kurze Timeouts, begrenzte Payloads, keine automatischen Wiederholungen und eine
sichtbare Fehler-/Eskalationsmeldung sind Voraussetzungen; eine lokale
regelbasierte Antwort darf nicht als KI-Ergebnis ausgegeben werden.

Die Android-`AssistantActivity`-Flows rufen derzeit ausschließlich den lokalen,
deterministischen `ElectroEngelAnalyzer` auf; sie sind keine generative KI.
`SupportActivity` erzeugt lokale Supporthinweise und prüft separat nur
`GET /health/ready`; in keiner App existiert ein Gateway-Client oder Login.
Damit ist die gemeinsame Backend-Schnittstelle noch nicht in Android integriert.
`backend/openapi.yaml` bleibt der Health-Vertrag; der separate AI-Contract erteilt
keine Betriebsfreigabe. Der konkrete Integrationsschritt bleibt blockiert, bis
SecurityChain-P0, Token-Aussteller/Audience/Widerruf, Audit- und Kostenkontrollen,
Datenschutz und Betreiberfreigabe nachgewiesen sind. Danach sind Clients und
Vertragstests je App separat zu integrieren; keine gemeinsame Identität oder
gegenseitige Datenrechte.

## 2. Gemeinsame Vertrags- und Backend-Architektur

### Quelle, Versionen und Produktbereiche

- `backend/openapi.yaml` ist die vorgesehene Quelle für HTTP-Operationen,
  gemeinsame Antwortformen und Fehlercodes. `backend/contracts/` enthält die
  vorhandenen, eigenständig versionierten JSON-Schemas. Mobile Apps sollen
  diese Quellen konsumieren oder dagegen geprüft werden; keine App pflegt
  abweichende Kopien als eigene Wahrheit.
- Das vorhandene `app_area`-Modell kennt `niknolig` und `niknolig-defense`.
  Elektro-Engel-Funktionalität benötigt eine ausdrücklich freigegebene
  Operation und Berechtigung des zuständigen App-Bereichs, keinen dritten
  Bereich. Infrastruktur-Erkennung und Reparaturhinweise sind ausschließlich
  `niknolig-defense` zuzuordnen, nicht `niknolig`. Eine Umsetzung benötigt
  weiterhin eine gesonderte Sicherheits- und Vertragsprüfung; bestehende
  Schema-Versionen werden durch die Produktentscheidung nicht umgedeutet.
- Beibehaltene, kompatible Felder und optionale Erweiterungen dürfen bestehende
  Verbraucher nicht brechen. Inkompatible Änderung bedeutet neue
  Vertragsversion bzw. neue versionierte Route; alte Verbraucher und Verträge
  bleiben während einer festgelegten Übergangsfrist bedienbar. Keine Version
  darf stillschweigend umgedeutet werden.
- Vertragstests verwenden dieselben JSON-Beispiele für Android, iOS und
  Backend. Zusätzliche/manipulierte Pflichtfelder, unbekannte kritische Werte,
  falsche App-Bereiche und ungültige Zustände müssen entsprechend dem Vertrag
  abgelehnt werden. Zeitwerte verwenden UTC nach RFC 3339; Feldtypen, UUID-
  Format, Null-/Auslassungssemantik, Grenzen und Enum-Verhalten müssen
  ausdrücklich festgelegt sein. Ein generierter Client ist kein Ersatz für
  Schema- und Verhaltenstests.

### Authentifizierung und Autorisierung

Der bestehende Bearer-Scheme-Eintrag ist nur eine Reservierung; es gibt keinen
Token-Aussteller, Login, Auth-Middleware oder produktiven API-Server. Für eine
spätere Freigabe gelten mindestens diese Entwurfsanforderungen:

1. Zugriffsnachweise sind kurzlebig, widerrufbar und an Aussteller,
   Zielgruppe, App-Bereich, Installation und minimale Aktion gebunden. Token-
   Format, Aussteller, Anmeldung und Erneuerung bleiben bis zur Freigabe offen.
2. Jede Serveroperation autorisiert die konkrete Kombination aus Akteur,
   App-Bereich, Ressource, Aktion, Zielinstallation, Zweck und aktivem Consent.
   Besitz eines gültigen Tokens, eines Geräteschlüssels oder eines Links allein
   erteilt keine Berechtigung. NIKNOLIG- und Defense-Credentials bleiben
   getrennt.
3. Installation-/Peer-Identität wird unabhängig vom Gerätenamen und von einer
   übermittelten Installations-ID geprüft. Schlüssel verlassen das Gerät nicht;
   Android Keystore und Apple Keychain/Secure Enclave sind getrennte
   Plattformimplementierungen, keine gemeinsam nutzbare Identität.
4. Bei Authentifizierungs-, Bereichs-, Consent-, Integritäts- oder
   Widerrufsfehlern gilt fail closed. Keine sensiblen Aktionen werden offline
   gepuffert oder automatisch erneut ausgeführt.

### Datenmodell und API-Fehler

Das einzige vorhandene relationale Modell ist der nicht angewendete Vorschlag
in `backend/migrations/001_initial_contract.sql`: `device_installations`
bindet eine Installation an `app_area`, einen undurchsichtigen Principal-
Verweis und einen öffentlichen Schlüsselfingerabdruck samt Identitätsstatus.
`device_links` hält zwei Installationen und ihren Status/Ablaufzeitpunkt fest.
Es enthält keine privaten Schlüssel, Nutzdaten oder automatische
Aktionsfreigabe. Es gibt noch kein persistentes Produktprofil-, Nachrichten-
oder Sync-Modell.

Gemeinsame API-Fehler verwenden die vorhandenen maschinenlesbaren Codes:

| Status | Bestehende Fehlercodes |
| --- | --- |
| 400 | `VALIDATION_FAILED` |
| 401 | `AUTHENTICATION_REQUIRED`, `AUTHENTICATION_INVALID` |
| 403 | `AUTHORIZATION_DENIED`, `APP_AREA_MISMATCH`, `DEVICE_IDENTITY_UNVERIFIED`, `PAIRING_REQUIRED`, `PAIRING_EXPIRED`, `REPLAY_DETECTED` |
| 404 | `NOT_FOUND` |
| 409 | `CONFLICT` |
| 429 | `RATE_LIMITED` |
| 500 | `INTERNAL_ERROR` |
| 503 | `SERVICE_UNAVAILABLE` |

Clients behandeln den Code als stabil und menschenlesbare Meldungen als nicht
stabil/lokalisiert. Antworten enthalten keine Stacktraces, internen Hosts,
Tokens, Schlüssel oder Payload-Kopien. `requestId` dient der Korrelation und
ist kein Berechtigungs- oder Wiederholungsnachweis. Sicherheits- und
Integritätsfehler beenden die betroffene Sitzung.

### Synchronisation

Der aktuelle Stand hat weder Sync-Endpunkte noch ein Sync-Protokoll. Daher
werden jetzt keine Konfliktauflösung, Offline-Warteschlange, automatische
Wiederholung oder Hintergrund-Synchronisation implementiert oder versprochen.
Vor einer Freigabe müssen Datenumfang, Quelle der Wahrheit, Löschung,
Konfliktregeln, Cursor-/Versionsmodell, Idempotenz, Reihenfolge,
Widerrufsverhalten und Wiederanlauf vertraglich definiert werden.
Sicherheitsrelevante Aktionen bleiben online autorisierungspflichtig und werden
nicht aus einer Offline-Queue nachgeholt. Lokale Speicherung und ihre
Aufbewahrung benötigen eine gesonderte Datenschutz- und Security-Freigabe.

## 3. Plattformneutrale Schnittstellen

Dies ist ein logischer Schnittstellenkatalog, keine Implementierungsvorgabe
für ein gemeinsames mobiles SDK. Die fachlichen Ein-/Ausgaben beziehen sich
auf versionierte Backend-Verträge; Android und iOS implementieren sie jeweils
in ihrer App und Sandbox.

| Schnittstelle | Gemeinsame Verantwortung | Plattformadapter / Grenze |
| --- | --- | --- |
| `ContractCodec` | Versionierte JSON-Verträge laden, validieren und serialisieren | Gleiche Feld-/Null-/Zeit-/Enum-Semantik in Kotlin und Swift; unbekannte oder ungültige sicherheitskritische Zustände ablehnen. |
| `CredentialProvider` | Einen bereits freigegebenen, app-scoped Nachweis für einen API-Aufruf bereitstellen und Erneuerungs-/Widerrufsfehler melden | Kein Token im Core, Log, Testfixture oder in der anderen App teilen; sichere Ablage im jeweiligen OS. |
| `BackendClient` | Freigegebene API-Operation aufrufen, Fehlercode und Request-ID typisiert zurückgeben | TLS, Timeouts, Antwortgrößenlimits und sichere Fehlerbehandlung je Plattform; keine Endpunkte aus dem lokalen Compose-Setup übernehmen. |
| `AuthorizationContext` | App-Bereich, Installation, Zweck, Ressource, konkrete Aktion und Consent für eine Entscheidung binden | Server bleibt Autorisierungsinstanz; UI oder lokaler Core darf eine Serverentscheidung nicht ersetzen. |
| `ConsentGateway` | Einen konkreten Zweck und eine konkrete Datenkategorie anzeigen, Grant/Deny/Revoke abbilden und Ablauf beachten | Plattformgerechte, aktive Nutzeraktion; Zustimmung niemals aus OS-Permission ableiten. |
| `CapabilityProvider` | Verfügbare Fähigkeit, Provider, Berechtigungszustand und Zeitpunkt melden | Nur lokal gebündelte, vertrauenswürdige Adapter; Hardware/API und Permission zur Laufzeit prüfen. |
| `DeviceLinkTransport` | Eine versionierte, authentisierte, begrenzte Nachricht transportieren, falls P0 und Protokoll freigegeben sind | Transport- und Pairing-Implementierung ist plattformspezifisch; Discovery ist keine Identität, TLS/OS-Pairing allein keine Autorisierung. |
| `Clock` / `IdGenerator` | UTC-Zeit und eindeutige Korrelations-/Idempotenzwerte für deterministische Regeln liefern | Testbar injizieren; keine Gerätezeit als einzige Autorisierungsquelle für Consent-/Tokenablauf verwenden. |

Die Zustandslogik und Verträge dürfen keine Android-/Apple-Frameworktypen,
Activities, ViewController, OS-Permission-Dialoge, UI-Texte, Credentials oder
app-spezifischen Daten importieren. Es wird aktuell kein Cross-Platform-
Framework und keine gemeinsame mobile Bibliothek festgelegt.

## 4. Android-/iOS-spezifische Umsetzung und Berechtigungen

Berechtigungen werden minimal, zweckbezogen und erst bei Nutzeraktion
angefordert. Ein Server-Consent ersetzt keine OS-Berechtigung; eine OS-
Berechtigung ersetzt weder Nutzerzustimmung noch Serverautorisierung. Keine
der folgenden Berechtigungen wird durch diesen Plan neu hinzugefügt.

| Fähigkeit | Android-Anforderung | iOS-Anforderung | Gemeinsame Einschränkung |
| --- | --- | --- | --- |
| Kamera / Tiefe | Manifestdeklaration und Laufzeitfreigabe, z. B. `CAMERA`; Camera2-/Gerätefähigkeit zur Laufzeit prüfen | `NSCameraUsageDescription` und AVFoundation-Freigabe; Depth-/ARKit-Fähigkeit auf unterstütztem Gerät feststellen | Keine Aufnahme ohne konkrete Nutzeraktion und gültigen Zweck; keine Rohdatenübertragung. |
| Mikrofon | Manifest und Laufzeitfreigabe `RECORD_AUDIO` | `NSMicrophoneUsageDescription` und Mikrofonfreigabe/AVAudioSession | Im aktuellen App-Stand nicht angefragt; neue Aufnahme ist gesondert freizugeben. |
| Standort | Je Zweck coarse/fine und Android-Version passende Laufzeitfreigabe; Hintergrundzugriff separat | `NSLocationWhenInUseUsageDescription` bzw. nur nach Freigabe passende Always-/Genauigkeitsoption | Keine Hintergrundortung; Nutzer kann Genauigkeit einschränken oder Zugriff widerrufen. |
| BLE / Geräte | Android-Version-abhängige `BLUETOOTH_SCAN`/`BLUETOOTH_CONNECT` bzw. ältere Berechtigungsregeln; tatsächliche GATT-/Geräteunterstützung prüfen | CoreBluetooth-Zugriffsdeklaration passend zum Deployment-Target; State/Permission zur Laufzeit prüfen | Discovery, OS-Pairing und Berechtigung liefern keine App-Peer-Identität oder Consent. |
| Lokales Netzwerk | Netzwerk-/Discovery-APIs und Android-Version/Berechtigungen prüfen; `INTERNET` nur für tatsächlich freigegebene API-Verbindung | `NSLocalNetworkUsageDescription` und nötige Bonjour-Dienstdeklarationen für lokale Discovery | Kein lokaler oder externer Transport ist gewählt; keine unbestätigten Hintergrundgarantien. |
| LiDAR / Tiefenfähigkeit | Keine universelle LiDAR-Garantie; OEM-/Hardware-Nachweis und Camera2-Depth getrennt prüfen | ARKit-/Gerätemodell-Fähigkeiten zur Laufzeit prüfen; LiDAR ist nicht auf allen Geräten verfügbar | Capability darf nur bei belegter Hardware/API gemeldet werden; keine Gleichsetzung von „Depth“ und „LiDAR“. |

Alle konkreten Usage-Description-Texte, Berechtigungen, Entitlements,
Hintergrundmodi, Mindestversionen und Hardwarematrizen werden erst pro App und
nach Produkt-/Security-Freigabe entschieden. Auf beiden Plattformen führt
Berechtigungsverweigerung oder -widerruf zum sofortigen Stop der betroffenen
Erfassung. Signale wie iOS App Attest/DeviceCheck oder Android Attestation
werden nicht als bereits ausgewählt oder ausreichender Ersatz für
Peer-Authentifizierung vorausgesetzt.

## 5. Gemeinsame Vertragstests und Kompatibilität

Die vorhandenen Tests bleiben die Basis. Vor einem iOS-Client werden sie zu
plattformübergreifenden Konformitätstests erweitert, statt Produktlogik in
zwei Implementierungen unabhängig neu zu definieren:

1. Vertragsschema und Versionsmetadaten in CI prüfen; pro Version gemeinsame,
   nicht-sensitive gültige und ungültige JSON-Fixtures bereitstellen.
2. Dieselben Fixtures gegen Python/Backend, Kotlin/Android und Swift/iOS
   validieren. Tests prüfen Pflicht-/Zusatzfelder, UUID, UTC-Zeit, Enum- und
   Nullverhalten, Größen-/Grenzwerte sowie App-Bereich und Consent-Bezug.
3. Sicherheitsnegative Fälle abdecken: abgelaufener/widerrufener Consent,
   falsches Ziel oder App-Bereich, fehlender/ungültiger Nachweis, unbekannte
   Vertragsversion, Replay/Duplikat, verweigerte OS-Berechtigung und
   ungültige Sensorfähigkeit. Erwartung: keine Aktion, keine stille Queue und
   keine sensitiven Logs.
4. API-Fehler-Mapping, Timeout-/Abbruchverhalten und Request-Korrelation auf
   beiden Plattformen mit denselben erwarteten Code-/Status-Fixtures testen.
   Retries sind nur für ausdrücklich idempotente, freigegebene Leseoperationen
   zulässig; sensible Schreib-/Geräteaktionen werden nicht automatisch
   wiederholt.
5. Pro Vertragsänderung Kompatibilität gegen alle unterstützten Verbraucher
   nachweisen. Breaking Änderungen erhalten eine neue Version und parallele
   Consumer-Tests; Plattformtests dürfen nicht aus unterschiedlichen,
   manuell kopierten Beispielen bestehen.
6. Sensoren, Berechtigungsdialoge, Hintergrundverhalten und Geräteverbindungen
   auf unterstützten physischen Geräten separat abnehmen. Simulatoren und
   Vertragstests beweisen keine Hardwarefähigkeit oder P0-Konformität.

Die Tests verwenden synthetische Daten und keine produktiven Zugangsdaten,
Nutzerdaten, kostenpflichtigen Dienste oder Deployments.

## 6. Migrations- und Integrationsplan

Kein neues Repository wird im Rahmen dieser Vorbereitung erstellt.

1. **Vertragsinventar stabilisieren:** Bestehende Backend-OpenAPI-, JSON-
   Schema-, SQL- und Testquellen als einzige Vertragsbasis beibehalten. Fehlende
   Geschäfts- und Sync-APIs ausdrücklich als offen führen; keine bereits
   dokumentierten Consent-/Sensorverträge duplizieren.
2. **Freigaben vor Produktverträgen:** SecurityChain-P0-Muss-/Abbruchkriterien,
   Rollen, Datenfluss, App-Bereiche, Identität, Tokenlebenszyklus, Consent,
   Widerruf, Aufbewahrung und API-Betrieb schriftlich beschließen und
   unabhängig prüfen. Bis dahin keine operative API, Sync-Implementierung,
   Berechtigungsänderung, Pairing oder Sensoraktivierung.
3. **Versionierte API-Oberfläche entwerfen:** Nur genehmigte Operationen und
   Datenmodelle in `backend/openapi.yaml`/`backend/contracts/` ergänzen,
   kompatible Fehlersemantik definieren und gemeinsame positive/negative
   Test-Fixtures mit automatischer Vertragsprüfung bereitstellen.
4. **Android unabhängig integrieren:** Bestehende Android-Repositories und
   Monorepo-Module behalten Ownership und App-Identität. Eine spätere Anbindung
   wird von den zuständigen Teams separat geplant, reviewed und freigegeben;
   dieses Dokument ändert sie nicht.
5. **NIKNOLIG iOS:** Das Projekt liegt bereits in einem separaten iOS-Monorepo.
   Es benötigt ein eigenes Bundle-/Signing-/Release-Setup, app-scoped
   Authentifizierung und iOS-Adapter. Es konsumiert ausschließlich die
   genehmigten gemeinsamen Verträge; kein Defense-Schlüssel, keine
   Android-Runtime und kein impliziter Elektro-Engel-Berechtigungsbereich.
6. **NIKNOLIG Defense iOS:** Das Projekt liegt im selben iOS-Monorepo, bleibt
   aber mit eigenem Bundle, Signing, Release, Identität, Authentifizierung und
   Test-/Consent-Fluss getrennt. Keine gemeinsame App-Sandbox, Credentials oder
   implizite Rechte mit NIKNOLIG iOS oder den Android-Apps.
7. **Parität und Übergang:** Für jeden iOS-Verbraucher Schema-/Fehler-Fixtures,
   App-Bereich, Widerruf, Permission-Nein/Widerruf und Release-Artefakte
   verifizieren. Verträge werden nur nach einer dokumentierten Consumer-
   Migration und Kompatibilitätsprüfung ausgebaut oder abgekündigt.

Die bestehenden lokalen iOS-Vorschauziele und ihre separate CI-Konfiguration
bleiben unverändert; Android-Builds bauen keine iOS-Projekte. Vor geschützten
Funktionen sind Plattformmatrix, OS-Berechtigungen, Identität, Datenflüsse und
Lösch-/Widerrufsregeln pro App schriftlich freizugeben. Signierung,
Store-Metadaten und TestFlight benötigen separate Apple-Account- und
Releasefreigaben.

Das vorhandene iOS-Monorepo wird in diesem Monorepo nur als externe Quelle
inventarisiert; das bestätigt weder seinen Build noch eine Laufzeitintegration.
Unabhängig von der Repository-Aufteilung erfordern produktive API- und
Geräteintegration freigegebene, versionierte Verträge und bleiben bis zur
SecurityChain-P0- sowie erforderlichen Plattform- und Betreiberfreigabe blockiert.

## 7. Offene Entscheidungen und Stop-Gate

Offen sind die normative SecurityChain-P0-Fassung, Produkt- und Rollenmodell,
Auth-Anbieter/-Fluss, Installations-/Peer-Identität, Schlüssel- und
Recovery-Policy, konkrete Produkt- und Sync-Ressourcen, Konflikt-/Löschregeln,
Backend-Betrieb, Plattform-Mindestversionen, Apple-/Android-Berechtigungs-
details, Sensor-Gerätematrix und Retention. Keine dieser Entscheidungen wird
durch Architekturtext oder ein valides Schema genehmigt. Bei nicht erfüllter
oder nicht belegbarer Freigabe gilt fail closed.
