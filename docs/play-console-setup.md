# Google Play Console – noch extern zu erledigende Konfiguration

Der Code beider Android-Apps und des Backends ist fertig. Die folgenden Schritte kann nur der Kontoinhaber in der
Google Play Console, bei Google Cloud und auf dem Server erledigen. Bis dahin antwortet das Backend fail-closed
(„nicht verfügbar“); es gibt keine simulierten Käufe, und die kostenlose KI-Basisversion bleibt nutzbar.

## 1. Apps und Veröffentlichung

1. Zwei getrennte Apps anlegen: `com.niknolig.app` (NIKNOLIG, kostenlos) und `com.niknolig.defense` (NIKNOLIG Defense).
2. Je App einen Build (signiert, Play App Signing) in mindestens den internen Testtrack hochladen. Produkte lassen sich
   erst anlegen, wenn ein APK/AAB mit Billing-Berechtigung hochgeladen wurde.
3. Händlerkonto/Zahlungsprofil einrichten, Preise in EUR (Steuern wie von Play angezeigt) bestätigen.
4. Unter „App-Inhalte“ → „Käufe/Abos“ bestätigen, dass beide Apps In-App-Käufe enthalten (NIKNOLIG: nur das KI-Abo).

## 2. Produkte

| App | Typ | Produkt-ID (frei wählbar, im Backend hinterlegen) | Preis |
| --- | --- | --- | --- |
| `com.niknolig.defense` | Einmaliges Produkt (nicht verbrauchbar) | `PLAY_PRODUCT_ID` und Build-Variable `NIKNOLIG_DEFENSE_PLAY_PRODUCT_ID` | **4,99 €** einmalig |
| `com.niknolig.app` und `com.niknolig.defense` | Abonnement | `PLAY_AI_SUBSCRIPTION_PRODUCT_ID` (in **beiden** Apps dieselbe ID) | **4,99 € pro Monat** |

Abo-Details: genau ein Basis-Tarif mit Abrechnungszeitraum **1 Monat** (`P1M`), automatische Verlängerung, **ein**
Preisabschnitt – keine Testphase, kein Einführungspreis (die App zeigt nur genau dieses Angebot und lehnt jedes andere
ab). Der Tarif muss in der jeweiligen App aktiviert sein. Kündigung, Wiederherstellung, Kulanzfristen und Zahlungsausfall
(„On hold“) richtet Play ein; das Backend erkennt sie durch Neuprüfung.

## 3. Serverseitige Prüfung (Service-Konto)

1. In Google Cloud ein Service-Konto anlegen und die „Google Play Android Developer API“ aktivieren.
2. In der Play Console unter „Nutzer und Berechtigungen“ das Service-Konto einladen mit App-Berechtigungen **Finanzdaten
   ansehen** und **Bestellungen und Abos verwalten** für beide Apps (die Bestätigung/Acknowledgement läuft serverseitig).
3. Schlüsseldatei auf dem Server ablegen (nicht im Repository), Pfad als `PLAY_SERVICE_ACCOUNT_HOST_FILE` in
   `production.env`. Die Freigabe kann bis zu einigen Stunden dauern.

## 4. Backend-Variablen (`production.env`, siehe `docs/production-configuration.md`)

- `APPROVE_AI_SUBSCRIPTIONS_SCHEMA=1` (einmalig, Migrationen 009–012, inkl. Zahlungsbuch für das einnahmenbasierte KI-Budget), danach `AI_SUBSCRIPTIONS_ENABLED=1`.
- `PLAY_AI_SUBSCRIPTION_PRODUCT_ID`, `PLAY_PACKAGE_NAME_NIKNOLIG=com.niknolig.app`, `PLAY_PACKAGE_NAME=com.niknolig.defense`,
  `PLAY_PRODUCT_ID` (Defense-Einmalkauf), `ENTITLEMENTS_ENABLED=1`, `PLAY_PURCHASES_ENABLED=1`.
- KI-Kostenschutz (alle optional, Monatsbudget standardmäßig 10 USD, höher nur mit `AI_BUDGET_APPROVED_MICRO_USD`): `CHAT_BASIC_USER_DAILY_CALLS`,
  `CHAT_BASIC_USER_DAILY_COST_MICRO_USD` (Basis; Standard 10 Anfragen / 15 000 µUSD je Tag),
  `CHAT_USER_DAILY_CALLS`, `CHAT_USER_DAILY_COST_MICRO_USD` (Erweitert; Standard 40 / 50 000 µUSD),
  `CHAT_APP_DAILY_COST_MICRO_USD`, `CHAT_GLOBAL_DAILY_COST_MICRO_USD`, `CHAT_GLOBAL_MONTHLY_COST_MICRO_USD`
  (Standard 10 000 000 µUSD = 10 USD; Erhöhung nur mit ausdrücklicher Freigabe, siehe docs/openai-ai-deployment.md).
- Build-Variable für Defense: `NIKNOLIG_DEFENSE_PLAY_PRODUCT_ID` (GitHub-Environment `android-release`).

## 5. Test vor dem Livegang

1. Lizenztester (Play Console → „Lizenztests“) eintragen; App über den internen Testtrack installieren.
2. Prüfen: Kauf, Neuinstallation + „Abo wiederherstellen“, Kündigung (Nutzung bleibt bis Periodenende), Erstattung
   (Basisversion nach der nächsten Neuprüfung, spätestens nach einer Stunde), Defense-Test (5 Tage) und
   48-Stunden-Härtefallzugang.
3. Datenschutz-/Data-safety-Angaben ergänzen: Kaufdaten (Play-Kauftoken) werden zur Prüfung an das Backend übertragen.
4. Rechtstexte (AGB, Datenschutz, Widerruf) fachjuristisch prüfen (`docs/AGB-ENTWURF.md`, `docs/LEGAL-CHECKLIST.md`).
