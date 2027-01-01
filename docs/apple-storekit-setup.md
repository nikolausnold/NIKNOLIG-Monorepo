# Apple StoreKit 2 – extern erforderliche Konfiguration

Der Code liegt in iOS `modules/billing/ios/StoreBilling.swift` und Backend `backend/apple_billing.py`. Folgende
Schritte sind außerhalb des Repositorys nötig und **nicht** automatisiert; ohne sie ist Apple-Billing nicht aktiv.
Das KI-Abo (4,99 € pro Monat) kann in beiden iOS-Apps abgeschlossen werden, sobald der Server Apple-Käufe prüfen kann
(`/v1/subscriptions/ai` meldet Produkt und `appAccountToken`); die App bietet nur ein Produkt mit genau diesem
Preis und Zeitraum an und beendet die StoreKit-Transaktion erst nach serverseitiger Bestätigung. Die
authentifizierte KI (`modules/billing/ios/AIChat.swift`) nutzt `/v1/chat/*` mit dem Konto-Token; Plan, Limits und
Budget entscheidet ausschließlich der Server. Apple-Abos lassen sich auch unter Android über den Apple-Konto-Link
verwalten; solange ein Apple-Abo Zugang gewähren kann, wird kein zweites über Google Play angeboten (Server: 409).

## App Store Connect

| Produkt | Typ | Product-ID (Standard) | Preis |
| --- | --- | --- | --- |
| NIKNOLIG Defense Vollzugang | Nicht verbrauchbar | `com.niknolig.defense.full` | 4,99 € einmalig |
| KI-Abo NIKNOLIG | Auto-erneuerndes Abo | `com.niknolig.app.ai.monthly` | 4,99 € / Monat |
| KI-Abo Defense | Auto-erneuerndes Abo | `com.niknolig.defense.ai.monthly` | 4,99 € / Monat |

1. Bundle-IDs `com.niknolig.app` und `com.niknolig.defense` anlegen, In-App-Purchase-Capability aktivieren.
2. Produkte wie oben anlegen (Abos je in einer Abo-Gruppe), Preise und Lokalisierungen pflegen.
3. Vereinbarungen „Paid Apps“, Bank- und Steuerdaten abschließen.
4. Datenschutz-URL, Nutzungsbedingungen und Widerrufs-/Kündigungshinweise veröffentlichen (siehe
   `docs/monetarisierung.md`); die App verlinkt aktuell nur https://niknolig.com/.
5. Schlüssel unter *Users and Access → Integrations → In-App Purchase* erzeugen: `.p8`-Datei, Key-ID, Issuer-ID.
6. Apple Root CA G3 (PEM) herunterladen (https://www.apple.com/certificateauthority/).
7. Sandbox-Tester anlegen und Kauf, Kündigung, Erstattung und Wiederherstellung testen.

## Backend (Produktion)

`APPLE_BILLING_ENABLED=1`, `APPLE_ENVIRONMENT=Production` (oder `Sandbox` zum Test; kein automatischer Fallback),
`APPLE_ISSUER_ID`, `APPLE_KEY_ID`, `APPLE_BUNDLE_ID_NIKNOLIG`, `APPLE_BUNDLE_ID_DEFENSE`,
`APPLE_DEFENSE_PRODUCT_ID`, `APPLE_AI_SUBSCRIPTION_PRODUCT_ID` (optional `_NIKNOLIG`/`_DEFENSE`).
Docker-Secrets: `.p8` über `APPLE_IAP_PRIVATE_KEY_HOST_FILE`, Root-CA über `APPLE_ROOT_CA_HOST_FILE`.

## iOS-Build-Variablen

`NIKNOLIG_ACCOUNT_AUTH_URL` / `_KEY` und `NIKNOLIG_DEFENSE_ACCOUNT_AUTH_URL` / `_KEY` (Supabase-URL und
Publishable/Anon-Key; keine Service-Keys). Leer bedeutet: Anmeldung/Kauf in der App nicht konfiguriert.

## Bekannte Grenzen

- Kein App-Store-Server-Notifications-Webhook: Erstattungen, Kündigungen und Ablauf werden bei der nächsten
  Statusabfrage serverseitig neu verifiziert.
- Die Swift-Module werden nur durch den macOS-CI-Build (`ios-build.yml`) kompiliert; StoreKit-Tests laufen mit
  Sandbox-Konto auf einem Gerät.
