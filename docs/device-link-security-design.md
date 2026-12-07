# Zwei-Geräte-Verbindung – Sicherheitsdesign und Umsetzungsgates

**Status:** Entwurf; keine Implementierung oder Transportwahl freigegeben
**Freigabe:** P0-blockiert bis SecurityChain-P0-Kriterien und offene
Produkt-/Sicherheitsentscheidungen schriftlich bestätigt sind

## 1. Ziel und Grenzen

Eine explizit freigegebene, authentifizierte Verbindung zwischen einer
NIKNOLIG-Installation und einer NIKNOLIG-Defense-Installation auf zwei
Android-Geräten. Die Apps, `applicationId`s, Installationen, Releases und
Sicherheitsdomänen bleiben getrennt. Es gibt keinen Zugriff auf die Sandbox der
anderen App und keine implizite Berechtigung durch gemeinsam genutzten Code.

Dieses Dokument ist eine Planungsgrundlage, keine Behauptung, dass Verbindung,
Verschlüsselung oder Pairing bereits vorhanden seien. Der Audit weist in den
Apps keine Transport-, Pairing-, Authentifizierungs-, Verschlüsselungs- oder
Wiederverbindungsimplementierung nach.

## 2. Vor Implementierungsbeginn erforderliche Freigaben

1. Die verbindliche SecurityChain-P0-Version und ihre Muss-/Abbruchkriterien
   müssen als freigegebener Nachweis vorliegen. Der neue
   [SecurityChain-P0-Reviewentwurf](securitychain-p0-specification.md) ist noch
   nicht genehmigt und kein Freigabenachweis. Bei fehlender oder nicht erfüllter
   Vorgabe gilt **fail closed**.
2. Fachverantwortliche müssen Zweck, zulässige Daten, erlaubte Aktionen,
   Rollen beider Geräte, Nutzerzustimmung, Widerruf, Offlineverhalten und
   Aufbewahrung freigeben. Defense erhält keine Rechte über einen pauschalen
   Vertrauens- oder Pairingstatus hinaus.
3. Bedrohungsmodell und Transportwahl müssen einschließlich unterstützter
   Android-Versionen, Berechtigungen, externer Dienste, Bibliotheken und
   kryptografischer Vertrauensgrenzen geprüft werden. Keine Eigenentwicklung
   von Kryptografie; eine verschlüsselte Transportverbindung allein ist kein
   Nachweis gegenseitiger Geräteauthentifizierung.
4. Protokollbesitzer, Nachrichtenmodell, Versionierung, Datenminimierung,
   Fehlerverhalten, Zeitlimits, Wiederholungsschutz und
   Schlüssel-/Identitätslebenszyklus müssen genehmigt werden.
5. Gemeinsame Laufzeitkomponenten, neue Abhängigkeiten, Berechtigungen und
   Veränderungen an Build-/Releasepipelines benötigen gesonderte
   Architektur-/Security-Freigabe. Keine Änderungen an separaten
   App-Repositories oder Cloud-/Backend-Systemen im Rahmen dieses Plans.

### Entscheidungspaket: Elektro-Engel in Defense und Datenaustausch

**Status: offen; die Implementierung bleibt P0-blockiert.** Der Wunsch, Elektro-
Engel in NIKNOLIG Defense bereitzustellen und Datenaustausch zwischen den Apps
zu ermöglichen, bestätigt weder konkrete Datenflüsse noch Berechtigungen,
automatische Aktionen oder SecurityChain-P0-Konformität. Die folgenden Punkte
müssen von den jeweils zuständigen Rollen schriftlich entschieden werden. Eine
Entscheidung für eine App oder Datenrichtung gilt nicht automatisch für die
andere.

| Entscheidung | Vor Implementierung konkret festzulegen | Zuständige Bestätigung / Nachweis |
| --- | --- | --- |
| Zweck und Produktumfang | Welche Infrastrukturarten Defense erkennen soll; welche Eingaben, Ergebnisse und Reparaturhinweise dazugehören; ausdrücklich, dass Hinweise keine automatische Reparatur oder Steuerung erlauben. NIKNOLIG erhält keine Infrastruktur-Erkennung. | Produktverantwortliche von NIKNOLIG und Defense; versionierte Funktions- und Aktions-Allowlist |
| Austauschfluss | Für jeden einzelnen Fluss Quell-App, Ziel-App/-Installation, Sender, Empfänger, Richtung, Zweck und Auslöser; auch ausdrücklich festhalten, was nicht ausgetauscht wird. Ohne benannten Fluss bleibt Austausch deaktiviert. | Produktverantwortliche beider Apps; freigegebene Datenflussübersicht |
| Datenumfang und Verarbeitung | Zulässige Datenkategorien, minimale Felder, lokale Vorverarbeitung, Empfänger und verbotene Inhalte; Rohdaten, Profile, Zugangsdaten und freie Inhalte sind nicht durch allgemeine Zustimmung oder vorhandene Schemas freigegeben. | Produkt, Datenschutz und Security; versionierter Nachrichten-/Datensatzvertrag |
| Identität und Vertrauensbindung | Nutzer- und Installationsidentität je App, Peer-Besitznachweis, Bindung an App-Scope und Ziel, Registrierung, Schlüsselwechsel, Geräteverlust und Recovery. Gerätename, UUID oder OS-Pairing allein genügen nicht. | Security- und Plattformverantwortliche; geprüfter Identitäts- und Lebenszyklusvertrag |
| Zustimmung, Widerruf und Rollen | Verständliche Zustimmung beider Seiten je Zweck, Datenfluss und Ziel; Laufzeit, erneute Zustimmung, Widerruf, Rollen und Folgen bei Ablehnung oder nicht erreichbarem Widerruf. | Produkt, Datenschutz/Recht und Security; freigegebene Texte und Zustands-/Widerrufsregeln |
| Protokoll und Transport | Bedrohungsmodell, geprüfte Protokoll-/Bibliotheksoption, gegenseitige Authentifizierung, Integrität, Frische, Replay-/Downgrade-Schutz, erlaubte Aktionen, Fehler- und Wiederverbindungsverhalten. Keine Auswahl oder Eigenentwicklung vor Review. | Unabhängiger Security-Review plus Android-/Backend-Verantwortliche; versionierter Protokollvorschlag und Review-Nachweis |
| Plattform, Rechte und Betrieb | Unterstützte Geräte/OS-Versionen je App; minimal notwendige Runtime-Rechte; lokaler oder Backend-vermittelter Betrieb, Datenregion, Verfügbarkeit, Schlüssel-/Secret-Betrieb und Offlineverhalten. Der vorhandene Backend-Health-Endpunkt ist keine Geräte-API. | Android-/Backend-Betrieb, Security und Datenschutz; freigegebene Plattform-/Betriebsmatrix |
| Aufbewahrung, Audit und Löschung | Welche minimierten Ereignismetadaten erfasst werden, Zugriff, Rechtsgrundlage, Aufbewahrung, Löschung und Verhalten bei Audit-Ausfall; keine Nutzdaten, Schlüssel oder Tokens im Audit. | Datenschutz/Recht, Betrieb und Security; genehmigte Audit-/Löschpolicy |
| Abnahme und Freigabe | Negative Tests je App und Richtung, Missbrauchs-/Widerrufsfälle, physische Zwei-Geräte-Abnahme, unabhängiger Review und Signoff für konkrete Spezifikationsversion, Commit und Release-Artefakt. | Unabhängige Prüfer sowie Produkt-, Plattform- und Release-Verantwortliche; nachvollziehbare Abnahmebelege |

**Reihenfolge des Freigabepfads:** (1) Produktverantwortliche bestätigen
Umfang, Daten und einzelne Flüsse; (2) Datenschutz und Security bewerten Zweck,
Risiken und Bedrohungsmodell; (3) zuständige Plattform-/Betriebsverantwortliche
bestätigen Protokoll, Rechte, Betrieb und Lebenszyklus; (4) die verbindliche
SecurityChain-P0-Version und alle einschlägigen D-01–D-12-Punkte werden
schriftlich freigegeben; (5) erst danach werden Implementierungsplan,
Negativtests, unabhängige Prüfung und Geräteabnahme verbindlich. Die vorhandenen
[D-01–D-12-Entscheidungsvorlagen](securitychain-d01-d12-abschlussstatus.md)
führen die übergreifenden Status und Nachweise; dieses Paket konkretisiert nur
den hier angefragten App-zu-App-Anwendungsfall und schließt keinen dieser Punkte.

Bis alle für den gewählten Fluss einschlägigen Freigaben vorliegen, bleiben
Elektro-Engel-Infrastrukturzugriffe in Defense, Pairing, Discovery, Berechtigungen,
App-zu-App-Übertragung und produktive APIs deaktiviert. Dokumentation,
Mock-Planung mit synthetischen Daten und negative Tests bestehender Grenzen
erteilen keine Laufzeitfreigabe.

### Transportoptionen – keine Auswahl getroffen

Die Optionen sind Kandidaten für eine spätere Prüfung, keine
SecurityChain-P0-Freigabe:

| Option | Eignung und offene Sicherheitsfragen |
| --- | --- |
| Nearby Connections | Bietet Peer-to-Peer-Discovery und -Datenaustausch über Google Play Services. Googles API-Dokumentation beschreibt eine Authentifizierungsphase mit Bestätigung auf beiden Geräten und verschlüsselte Verbindungen. Zu prüfen bleiben unter anderem Play-Services-Verfügbarkeit, genaue Berechtigungen je Android-Version, Identitätsbindung über Wiederverbindungen, Widerruf und ob der dokumentierte Authentifizierungstoken die freigegebenen SecurityChain-P0-Anforderungen erfüllt. [Übersicht](https://developers.google.com/nearby/connections/overview), [Verbindungen verwalten](https://developers.google.com/nearby/connections/android/manage-connections), [Berechtigungen](https://developers.google.com/nearby/connections/permissions) |
| Bluetooth LE/GATT | Verwendet Androids Bluetooth- und GATT-APIs. GATT kann verschlüsselte Zugriffe mit MITM-Schutz verlangen; das allein belegt weder stabile App-Geräteidentität noch Aktionen-Autorisierung, Sitzungsfrische oder Widerrufsverhalten. Zu prüfen sind Pairing-Verfahren, unterstützte Geräte und Laufzeitberechtigungen. [BluetoothGattCharacteristic API](https://developer.android.com/reference/android/bluetooth/BluetoothGattCharacteristic), [Android Bluetooth Security](https://source.android.com/docs/core/connect/bluetooth/secure) |
| Lokales WLAN mit NSD und TLS | NSD dient der Dienstsuche, nicht der Peer-Authentifizierung oder Verschlüsselung. Nach der Discovery wären ein separat spezifizierter TLS-Kanal und eine sichere Zertifikats-/Schlüssel-Vertrauensverteilung nötig. Gemeinsames WLAN, mDNS-Verhalten, Netzwerkwechsel und lokale Netzwerkberechtigungen sind zu prüfen. [Android NSD](https://developer.android.com/develop/connectivity/wifi/use-nsd), [Android TLS](https://developer.android.com/privacy-and-security/security-ssl) |

Für keine Option ist hiermit festgestellt, dass sie die verbindlichen
SecurityChain-P0-Anforderungen erfüllt. Eine verschlüsselte Verbindung,
OS-Pairing oder Nutzerbestätigung darf nicht allein als ausreichende
gegenseitige App-Geräteauthentifizierung gewertet werden. Auswahl, Bedrohungs-
und Kompatibilitätsprüfung sowie Abnahmekriterien sind offene Freigabepunkte.

## 3. Vorgesehene Architektur nach Freigabe

- Die App-Module `:niknolig` und `:niknolig-defense` bleiben getrennt. Die
  jeweilige App stellt eigene UI, Berechtigungsabfragen und
  App-Lebenszyklusintegration bereit.
- Ein optionales gemeinsames Gradle-Modul `:device-link-core` ist nur nach
  ausdrücklicher Freigabe vorgesehen. Es darf ausschließlich versionierte
  Nachrichtenmodelle, Validierung und eine deterministische Zustandsmaschine
  enthalten. Keine gemeinsamen UI-/Android-Berechtigungen, Identitäten,
  Secrets, privaten Schlüssel oder appübergreifende Autorisierungsdefaults.
- Ein Transportadapter wird pro App an den freigegebenen Transport angebunden.
  Auswahl und Abhängigkeiten bleiben bis zur Sicherheitsprüfung offen. Es
  werden keine direkten Modul-/Sandbox-Zugriffe, unbestätigten Worker oder
  ungeprüften externen Dienste vorausgesetzt.
- Pairing erfordert aktive Zustimmung auf beiden Geräten sowie einen
  freizugebenden, sicheren Identitätsnachweis außerhalb des bloßen
  Gerätenamens. Geräteschlüssel müssen gerätegebunden verwaltet werden;
  Sitzungsschlüssel und gegenseitige Authentifizierung müssen durch ein
  etabliertes, überprüftes Protokoll gewährleistet werden.
- Jede Nachricht ist an Protokollversion, Sitzung und erlaubte Aktion gebunden.
  Unbekannte Versionen, nicht erlaubte Aktionen, ungültige oder veraltete
  Nachrichten werden abgelehnt. Kein automatisches Wiederholen sensibler
  Aktionen und keine nicht freigegebene Offline-Warteschlange.
- Die Verbindung hat explizite Zustände: `idle`, `discovering`, `pairing`,
  `connected`, `reconnecting`, `revoked` und `failed`. Authentifizierungs-,
  Autorisierungs-, Integritäts- oder Sicherheitsfehler beenden die Sitzung;
  Wiederverbindung authentifiziert den Peer erneut. Widerruf löscht die
  Vertrauensbeziehung und erfordert ein neues beidseitig bestätigtes Pairing.

### 3a. Entwurf: QR-Pairing (nicht aktiviert, ohne Datenübertragung)

**Status: Entwurf zur Prüfung; keine Implementierung, kein Code, keine Berechtigung.**
Der Entwurf wählt keinen Transport und erteilt keine P0-Freigabe. Er konkretisiert
nur den Pairing-Ablauf, damit Produkt, Datenschutz und Security ihn bewerten können.

1. **Auslöser:** Nur durch aktives Tippen in einer der Apps (z. B. „Gerät koppeln“);
   standardmäßig deaktiviert, kein Hintergrund-Discovery.
2. **QR-Angebot (Gerät A):** Zeigt einen QR-Code mit Protokollversion, App-Bereich
   (`niknolig` oder `niknolig-defense`), zufälligem einmaligem Pairing-Token
   (kryptografisch zufällig, kurze Gültigkeit, nur ein Versuch) und dem
   öffentlichen Teil der Geräteidentität. Keine Nutzdaten, keine langlebigen
   Geheimnisse, kein Gerätename als Vertrauensanker.
3. **Scan (Gerät B):** Die andere App scannt den Code. Gleicher App-Bereich, abgelaufene
   oder bereits benutzte Token und unbekannte Versionen werden abgelehnt.
4. **Beidseitige Bestätigung:** Beide Geräte zeigen einen kurzen Vergleichscode und
   den Namen der Gegen-App; ohne ausdrückliche Zustimmung auf beiden Seiten kein
   Abschluss. Timeout und Abbruch führen zu `failed` ohne gespeicherte Beziehung.
5. **Vertrauensbeziehung:** Erst nach Bestätigung wird eine Beziehung gespeichert,
   gebunden an App-Bereich und Ziel-Installation. Sie gibt **keine** Datenfreigabe;
   jeder Zweck erfordert eine eigene Zustimmung gemäß `device-consent-v1`.
6. **Widerruf:** Jederzeit in beiden Apps; löscht die Beziehung lokal, ein
   Neu-Pairing erfordert wieder Schritt 1–4. Ist der Peer nicht erreichbar, gilt der
   lokale Widerruf sofort; das Verhalten für den Peer ist zu entscheiden.
7. **Zustände:** Wie in Abschnitt 3 (`idle`, `pairing`, `connected`, `revoked`,
   `failed`); in diesem Entwurf wird kein Nachrichtenaustausch über `pairing` hinaus
   definiert.

**Offene Entscheidungen vor Umsetzung:** Kryptografisches Verfahren und Bibliothek
(kein Eigenbau), Schlüsselspeicherung, Kamera-Berechtigung und Zeitlimits,
Behandlung des Peer-Widerrufs, Zugehörigkeit zum optionalen `:device-link-core`
sowie die Freigaben aus Abschnitt 2. Bis dahin bleiben Pairing, Discovery und
App-zu-App-Übertragung deaktiviert.

## 4. Erwartete Änderungsorte

Änderungen erfolgen erst nach den Freigaben in Abschnitt 2.

| Bereich | Vorgesehene Dateien / Orte |
| --- | --- |
| Modulregistrierung | `/home/runner/work/NIKNOLIG-Monorepo/NIKNOLIG-Monorepo/settings.gradle.kts` – nur für ein genehmigtes optionales Core-Modul |
| App-Konfiguration | `/home/runner/work/NIKNOLIG-Monorepo/NIKNOLIG-Monorepo/apps/niknolig/build.gradle.kts` und `/home/runner/work/NIKNOLIG-Monorepo/NIKNOLIG-Monorepo/apps/niknolig-defense/build.gradle.kts` – nur freigegebene, geprüfte Abhängigkeiten |
| App-Berechtigungen | `/home/runner/work/NIKNOLIG-Monorepo/NIKNOLIG-Monorepo/apps/niknolig/src/main/AndroidManifest.xml` und `/home/runner/work/NIKNOLIG-Monorepo/NIKNOLIG-Monorepo/apps/niknolig-defense/src/main/AndroidManifest.xml` – ausschließlich minimal benötigte freigegebene Rechte |
| App-Integration | Bestehende `MainActivity.kt`, neue app-spezifische Verbindungs-/Pairing-UI und Transportadapter unter den jeweiligen `apps/*/src/main/java/`-Paketen |
| UI-Texte | Je App erforderliche Ressourcen unter `apps/*/src/main/res/layout/` und `apps/*/src/main/res/values*/strings.xml` |
| Gemeinsamer Kern | Optional `modules/device-link-core/` (oder freigegebener äquivalenter Pfad) für Protokollmodell, Validator und Zustandsmaschine |
| Tests | `src/test/` für Protokoll, Zustandsmaschine und Autorisierung; `src/androidTest/` für Manifest-/Berechtigungs-/UI- und Transportverhalten je App |
| CI | `/home/runner/work/NIKNOLIG-Monorepo/NIKNOLIG-Monorepo/.github/workflows/android-build.yml` für freigegebene Unit- und Instrumentierungstesttasks; keine Veröffentlichung oder Secrets für Tests |
| Dokumentation | Dieses Design ergänzen; freigegebenen Nachrichtenvertrag, Datenfluss, Bedrohungsmodell und Geräteabnahme nachvollziehbar versionieren |

Der Audit dokumentiert derzeit keine Android-Testquellen. Der aktuelle Workflow
baut beide APKs und prüft Paket-IDs/Signaturen, führt jedoch keine App-Tests aus.

## 5. Test- und Abnahmekriterien

### Automatisierte Unit-/Vertragstests

- Zustandsübergänge: gültiges Pairing, Abbruch in jedem Pairing-Schritt,
  Timeout, Prozessneustart, Peerwechsel und Widerruf.
- Gegenseitige Authentifizierung: unbekannter Peer, falscher/veränderter
  Identitätsnachweis, Schlüsselwechsel ohne Zustimmung und Replay eines alten
  Handshakes müssen abgelehnt werden.
- Autorisierung: nicht genehmigte Aktion, falsche Rolle, widerrufener Peer,
  nicht erlaubte Richtung, veraltete Sitzung und ungültige Protokollversion
  müssen abgelehnt werden.
- Nachrichtenvalidierung: fehlende/zusätzliche Pflichtfelder, ungültige
  Kodierung, Grenzwerte, übergroße Payloads, Duplikate und manipulierte
  Integritätsdaten.
- Sitzungsschutz: Integritätsfehler, Authentifizierungsfehler und
  Berechtigungsfehler schließen die Sitzung; sensible Aktionen werden nicht
  stillschweigend gepuffert oder erneut ausgeführt.
- Fehler/Verfügbarkeit: Transportabbruch, Offlinebetrieb, Netzwerkwechsel,
  Berechtigungsverweigerung/-widerruf und erfolglose Wiederverbindung.

### Physische Zwei-Geräte-Abnahme

Auf zwei benannten, unterstützten Android-Geräten mit dokumentierten
Android-Versionen und freigegebenen App-Builds sind mindestens zu protokollieren:

- beidseitige Zustimmung und erfolgreiche Peer-Verifikation;
- Ablehnung eines fremden/unerwarteten Geräts und eines veränderten
  Identitätsnachweises;
- nur freigegebener Nachrichtenaustausch und Ablehnung nicht autorisierter
  Aktionen;
- Berechtigungsverweigerung und nachträglicher Widerruf;
- Abbruch während Pairing und aktiver Sitzung, Offlinebetrieb,
  Wiederverbindung nach erneuter Authentifizierung sowie expliziter Widerruf;
- Ergebnis mit Zeit, Build-/Versions- und Gerätezuordnung sowie redigiertem
  Nachweis. Schlüssel, Tokens und unnötige personenbezogene Nutzdaten dürfen
  nicht in Logs oder Testberichten stehen.

Automatisierte Tests oder Emulatoren ersetzen nicht die Abnahme auf beiden
physischen Geräten. Ein erfolgreicher APK-Build hebt den P0-Blocker nicht auf.

### BLE-Anforderungs- und Testmatrix (Planung; nicht freigegeben)

Die Matrix beschreibt spätere Nachweise, keine gegenwärtige Funktion oder
Freigabe. Bis alle zugeordneten Entscheidungen schriftlich genehmigt sind,
bleiben BLE-Berechtigungen, Discovery, Pairing und Verbindungen deaktiviert.
Vorher zulässig sind nur Tests bestehender, deaktivierter Grenzen. Sobald eine
Architektur freigegeben ist, dürfen automatisierte Vorabtests ausschließlich
deterministische Mock-Transporte und synthetische Identitäten/Daten verwenden.
Ein Mock kann weder BLE-Verhalten noch Kryptografie, Geräteidentität oder
physische Interoperabilität nachweisen.

| Anforderung | Erlaubter Mock-Test nach Freigabe | Negativ-/Fehlerfälle, die abgelehnt werden müssen | Erforderliche Entscheidung / Abnahme |
| --- | --- | --- | --- |
| Explizite Nutzerfreigabe und App-Scope | Simulierte Zustimmung beider Nutzer für den konkret freigegebenen Zweck, die Daten, Aktion und Zielinstallation; getrennte NIKNOLIG-/Defense-Identitäten | Fehlende, abgelaufene oder widerrufene Zustimmung; einseitige Zustimmung; falscher Zweck, Scope, Empfänger oder Ziel; Gerätename oder Pairingstatus als alleiniger Zustimmungs-/Identitätsnachweis | D-01, D-02, D-03, D-09: Produkt-Allowlist je App, Identitätsbindung und Consent-Text/-Lebenszyklus; Datenschutz-/Security-Freigabe |
| Authentifiziertes Pairing und Vertrauensprüfung | Synthetischer, vorab festgelegter Peer-Nachweis besteht nur bei passender App-Identität und beidseitiger Bestätigung | Unbekannter/falscher Peer, geänderte Identität oder Schlüssel, unvollständiger Besitznachweis, App-Scope-Wechsel oder fehlende Bestätigung; niemals Vertrauen allein aus BLE-Adresse, Werbung oder OS-Pairing ableiten | D-02 bis D-05: Auth-/Vertrauensmodell, Protokoll und Schlüssel-Lebenszyklus; unabhängiger Security-Review |
| Verbindung, Sitzungszustand und Abbruch | Mock-Transport prüft ausschließlich freigegebene Zustandsübergänge, den genehmigten Zeitlimitvertrag sowie Beendigung bei Abbruch | Timeout, Teilantwort, unerwarteter Zustand, Prozessneustart, Peerwechsel, Integritätsfehler oder nicht prüfbare Berechtigung; Sitzung schließen, kein schwächerer Transport, keine automatische sensible Wiederholung/Queue | D-04, D-06, D-07: Protokoll, Zeitlimits, Offline-/Wiederverbindungsverhalten und Transport; physische Abnahme erst nach Freigabe |
| Android-Berechtigungen und Widerruf | Synthetische Rückgaben für Berechtigung erteilt und später widerrufen; keine Android-Bluetooth-API im Mock-Test aufrufen | Verweigerung, Widerruf, fehlende/unerwartete Capability oder nicht unterstützte OS-Version: Discovery/Verbindung bleibt aus bzw. endet | D-07, D-08 und D-06: minimale Rechte je unterstützter OS-/Gerätematrix sowie Widerrufsverhalten; separate schriftliche BLE-Freigabe |
| Nicht autorisierte Geräte, Aktionen und Replay | Synthetische Allowlist-Fälle akzeptieren nur genehmigte Rolle, Richtung, Aktion, Sitzung und Zielinstallation | Fremdes Gerät, nicht erlaubte Aktion/Richtung, falsche Rolle, Duplikat oder Replay einer alten Challenge/Nachricht, veraltete Sitzung, Downgrade oder unbekannte Version: ablehnen und betroffene Sitzung schließen | D-01 bis D-06 und D-09: Aktions-/Daten-Allowlist, etablierter geprüfter Schutz gegen Replay/Downgrade, Consent und Autorisierung; unabhängiger Review |
| Fehlerantworten und datensparsames Logging | Mock-Fehler werden in stabile, allgemeine Fehlercodes umgewandelt; synthetische Audit-Ereignisse enthalten nur freigegebene Metadaten | Keine Stacktrace-, Payload-, Gerätenamen/-adresse-, Token-, Schlüssel-, Nonce-/Challenge- oder Sensorrohwert-Ausgabe; Audit-Ausfall darf keine geschützte Aktion freigeben | D-06, D-10: Fehler-/Audit-Verhalten, Rechtsgrundlage, Zugriff und Retention; datenschutzrechtliche und Security-Abnahme |
| App-Isolation und Testbelege | Mock-Fälle laufen getrennt je App mit synthetischen App- und Installationsreferenzen | Kein Credential-, Schlüssel-, Berechtigungs- oder Sitzungsübertritt zwischen Apps; kein Cross-App-Zugriff ohne ausdrücklich genehmigten, getesteten Datenfluss | D-01, D-05, D-08, D-12: getrennte App-Freigaben, Plattformtests und unabhängige, commit-/artefaktgebundene Review-Nachweise |

**Wiederverwendbare Bestandsnachweise:** `BackendContractTests.test_current_android_ble_and_ios_targets_are_explicit`
prüft, dass beide Manifeste derzeit nur `INTERNET` deklarieren und keine
Bluetooth-Berechtigung enthalten. Die getrennten
`BackendHealthClientTest`-Klassen nutzen injizierte Fake-HTTPS-Verbindungen für
synthetische HTTP-Erfolgs- und Fehlerantworten; sie testen ausschließlich den
Health-Endpunkt und sind kein BLE-Transport, Pairing- oder
Kryptografietest. Es gibt aktuell keine BLE-Schnittstelle, BLE-Runtime,
Pairing-Zustandsmaschine oder BLE-Testgeräte-/Mock-Abstraktion, die
wiederverwendet werden könnte. Die vorhandenen Tests belegen daher nur den
deaktivierten Ist-Zustand, keine BLE-Sicherheit.

Für die spätere Umsetzung müssen die genehmigten Negativfälle als Unit-/
Vertragstests mit synthetischen Daten umgesetzt werden. Physische Gerätetests
dürfen erst nach Freigabe der Architektur und auf den ausdrücklich unterstützten
Geräten stattfinden; Mock-Tests ersetzen sie nicht. Bis dahin wird weder eine
Verbindung simuliert noch ein Gerät als gepaart oder sicher markiert.

## 6. Risiken und verbleibende Unbekannte

- Ohne verbindliche SecurityChain-P0-Kriterien lässt sich keine
  Konformitätsaussage treffen; die Implementierung darf dieses Gate nicht
  umgehen.
- Eine unpassende Transportwahl kann Geräte ausschließen oder unzureichende
  Discovery-, Authentifizierungs- oder Hintergrundgarantien liefern.
- Neuinstallation, Gerätewechsel, Backup/Restore oder Schlüsselverlust können
  Identitäten ungültig machen; Rotation, Löschung und erneute Zustimmung sind
  vorab festzulegen.
- Wiederverbindung und Offlineverhalten bergen Risiken durch Replay,
  Doppelaktionen und fortbestehende Berechtigungen. Standard ist kein
  automatisches Fortsetzen sensibler Aktionen.
- Die konkreten Daten, Aktionen, Rollen, externe Dienste, Transportbibliothek,
  Berechtigungen, Mindestversionen und Aufbewahrungsregeln sind offen.
- Keine Secrets, Schlüssel, Kontoeinstellungen oder fremden Repositories
  werden benötigt, erstellt oder geprüft, um diesen Entwurf vorzubereiten.

## 7. Freigabe-Gate

Die Planung ist abgeschlossen; die Implementierung bleibt **BLOCKED**, bis
SecurityChain-P0-Nachweis, Bedrohungsmodell, fachlicher Daten-/Aktionsumfang,
Transportwahl und Protokollvertrag freigegeben sind. Danach sind die
Dateiänderungen schrittweise umzusetzen und die Tests in Abschnitt 5 als
verbindliche Gates in CI und Geräteabnahme zu verankern. Keine bestehende
Sicherheitsregel oder App-/Repository-Grenze darf dafür abgeschwächt werden.

## 8. Vorschlag zur Entscheidung (Stand 01.11.2026; nicht genehmigt, nicht umgesetzt)

Dieser Abschnitt ist ein Entscheidungsvorschlag für D-04/D-05/D-06 und kein
Freigabenachweis. Es gibt keinen Code, keine Berechtigung und keinen Transport
dazu; die Kopplung bleibt deaktiviert.

### 8.1 Vorgeschlagenes kryptografisches Verfahren

- **Geräteidentität:** Pro Installation ein eigenes EC-P-256-Schlüsselpaar im
  Android Keystore (`KeyGenParameterSpec`, nicht exportierbar, StrongBox wenn
  verfügbar, sonst TEE; Verhalten ohne Hardware-Backing ist zu entscheiden).
  Der private Schlüssel verlässt den Keystore nie. Die Zuordnung zum Gerät erfolgt
  über Key-Attestation (Android-Zertifikatskette) bei der Registrierung.
- **Sitzungsprotokoll:** Kein Eigenentwurf. Kandidaten für den Review:
  (a) gegenseitig authentifiziertes TLS 1.3 mit Pinning der beim Pairing
  bestätigten Schlüssel, oder (b) ein etabliertes Noise-Muster (z. B. `XX`/`IK`)
  einer gepflegten Bibliothek. Auswahl erst nach unabhängigem Kryptografie-Review.
- **Pairing-Bindung:** Der QR-Token authentifiziert nur den Erstkontakt
  (einmalig, kurze Gültigkeit, kein Geheimnis mit Langzeitwirkung). Der
  Vergleichscode wird aus dem Handshake-Transcript beider öffentlichen
  Schlüssel abgeleitet, damit ein Man-in-the-Middle sichtbar wird.
- **Annahmen/Grenzen:** Ein kompromittiertes (gerootetes) Gerät oder ein
  Nutzer, der einen falschen Vergleichscode bestätigt, wird dadurch nicht
  verhindert. Keystore-Schutz variiert je Gerät. Nachweise liegen nicht vor.

### 8.2 Widerruf und Schlüsselverwaltung (Vorschlag)

- **Widerruf:** Lokal sofort wirksam (Beziehung und Zustimmungen gesperrt,
  Sitzungsschlüssel verworfen). Der Peer wird per signierter Widerrufsnachricht
  informiert, sobald erreichbar.
- **Offline-Peer:** Der Status bleibt „lokal widerrufen, Peer nicht
  bestätigt“; es darf nie „vollständig widerrufen“ angezeigt werden. Der
  Peer lehnt Verbindungen ab, sobald er die Nachricht erhält oder beim
  nächsten Handshake der Widerruf bekannt wird. Ein Fallback ohne Peer-
  Bestätigung ist ein zu genehmigendes Restrisiko (Widerrufs-SLA, D-06).
- **Verlorenes/kompromittiertes Gerät:** Sperrung über das verbleibende
  Gerät (Beziehung löschen, Schlüssel-ID in eine lokale Sperrliste); ohne
  Backend wirkt die Sperrung nur lokal.
- **Schlüsselerneuerung:** Neues Schlüsselpaar, erneute beidseitige
  Bestätigung; alter öffentlicher Schlüssel wird gesperrt. Kein stilles Ersetzen.
- **Neu-Kopplung:** Immer vollständiger Ablauf aus 3a; alte Zustimmungen
  gelten nicht fort.

### 8.3 Nachgewiesene Blocker (Stand der Prüfung)

| Blocker | Beleg |
| --- | --- |
| SecurityChain-P0 nicht genehmigt | Spezifikation v0.6 „Reviewentwurf, noch nicht genehmigt“ |
| D-02–D-06, D-08–D-12 offen; D-03, D-11 blockiert | `securitychain-d01-d12-abschlussstatus.md` |
| Kein Transport freigegeben (BLE nur mit separater Freigabe) | D-07; beide Android-Manifeste deklarieren `INTERNET`, aber keine BLE-Berechtigungen. Die bestehende Internet-Berechtigung ist keine Freigabe für Geräteverknüpfung oder Transport. |
| Identitäts- und Audit-Policy-Nachweise fehlen | D-03, D-05, D-10; `backend/device_api.py` implementiert authentifizierte Geräteregistrierung, `backend/device_store.py` speichert Identitäten und Registrierungsereignisse. Dies belegt weder die SecurityChain-P0-Freigabe noch eine genehmigte Audit-Policy. |
| `:device-link-core` nicht freigegeben | Abschnitt 3 |
| Kein unabhängiger Review, keine Zwei-Geräte-Abnahme | D-12 |

### 8.4 Nächste Aktion

Die schriftlichen Entscheidungen zu D-04, D-05, D-06, D-07 und D-12 gemäß
Abschnitt 2 (Vorschlag oben annehmen, ändern oder ablehnen) sind nur der nächste
Entscheidungsschritt und keine vollständige Implementierungsfreigabe. Die
Implementierung bleibt blockiert, bis sämtliche Voraussetzungen aus Abschnitt 2
erfüllt sind, einschließlich der genehmigten SecurityChain-P0-Kriterien und aller
einschlägigen Produkt-/Sicherheitsentscheidungen. Erst dann beginnt die
Implementierung in kleinen PRs: zuerst `:device-link-core` (reine
Zustandsmaschine/Validierung mit Tests), dann App-Integration.

## Begleitdokumente (Entwürfe, keine Freigabe)
## Begleitdokumente (Entwürfe, keine Freigabe)

- [Blocker-Inventar](device-link-blocker-inventory.md)
- [Protokoll und Lebenszyklus](device-link-protocol-and-lifecycle.md)
- [Transportbewertung](device-link-transport-decision.md)
- [Zwei-Geräte-Abnahmetest (OFFEN)](device-link-acceptance-test.md)
- Inerte Referenzimplementierung: `modules/device-link-reference/`
