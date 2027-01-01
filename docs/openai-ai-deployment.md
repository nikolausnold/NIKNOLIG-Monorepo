# OpenAI-KI (Responses API) für NIKNOLIG und NIKNOLIG Defense – Server-Einrichtung

Stand: Implementierung und lokale Tests (Backend inkl. echter PostgreSQL-Datenbank). **Nicht live verifiziert**:
kein echter OpenAI-Aufruf, kein Serverzugriff. Produktionsfreigabe bleibt an SecurityChain-P0 gebunden.

## Was das Backend tut

- `AI_PROVIDER=openai` ist der Standard. Chat (`/v1/chat/*`) und die Elektro-Engel-Support-/Memory-Assist-Route
  rufen die **OpenAI Responses API** (`POST https://api.openai.com/v1/responses`, `store=false`) ausschließlich
  serverseitig auf. Die Apps enthalten keinen Schlüssel.
- Der API-Schlüssel wird nur aus der Docker-Secret-Datei gelesen, auf die `OPENAI_API_KEY_FILE` zeigt
  (`/run/secrets/openai_api_key`). Er steht in keiner Umgebungsvariable, keinem Log und keiner Antwort.
- **Globales Monatsbudget (Standard 10 USD je UTC-Kalendermonat, konfigurierbar und ausdrücklich freizugeben)**, serverseitig in der Datenbank erzwungen (`ai_usage`,
  eine Sperre, daher exakt bei gleichzeitigen Anfragen und mehreren Prozessen). Vor jedem Aufruf wird der
  Höchstpreis reserviert, danach mit den gemessenen Tokens abgerechnet. `CHAT_GLOBAL_MONTHLY_COST_MICRO_USD`
  darf über 10 000 000 (= 10 USD) nur steigen, wenn `AI_BUDGET_APPROVED_MICRO_USD` auf **exakt denselben** Wert gesetzt
  ist (ausdrückliche Freigabe); sonst bleibt die KI deaktiviert (fail closed).
  Optional (`AI_DYNAMIC_BUDGET=1`): Das Monatsbudget folgt den verifizierten Einnahmen,
  `min(Freigabe-Cap, Basisbudget + max(0, Einnahmen − laufende Betriebskosten) × Anteil)`. Einnahmen sind nur
  Zahlungen aus dem Zahlungsbuch `payment_revenue_events` (Migration 012): jede vom Store bestätigte
  Abo-Verlängerung und jeder Defense-Kauf ist genau ein Ereignis (Schlüssel aus Store-Bestell-/Transaktions-ID bzw.
  Kauf-Token-Hash, daher nie doppelt gezählt, auch nicht bei Wiederherstellung, Gerätewechsel oder Kontolöschung) und
  zählt nur im UTC-Monat seines verifizierten Zahlungszeitpunkts, solange es nicht erstattet ist und die
  Store-Prüfung frisch ist (Abos ≤ 1 h, Käufe ≤ 6 h). Testkäufe, Probezeiträume und 0-Preis-Angebote zählen nicht.
  Migration 013 setzt bisherige Umsätze vorsorglich außer Ansatz, bis eine erneute Store-Prüfung die
  Umsatzberechtigung bestätigt; ohne gespeichertes Token bleiben sie ausgeschlossen. Die Berechtigungen
  selbst bleiben erhalten. Die Migration wird mit der Freigabe für das Abo-Schema angewendet.
  Erstattungen entwertet der Server automatisch: Google über `voidedpurchases` (alle 30 Minuten, 14 Tage Rückblick),
  Apple über die Transaktionshistorie (`revoked=true`) beim Abgleich. Betrag je Ereignis ist der konfigurierte Nettobetrag (`AI_NET_SUBSCRIPTION_MICRO_USD`, `AI_NET_PURCHASE_MICRO_USD`); Betriebskosten über
  `AI_OPERATING_COST_MICRO_USD`, Anteil `AI_BUDGET_REVENUE_SHARE_PERCENT` (0–100), Basisbudget für die kostenlose
  Basis-KI `AI_BUDGET_BASE_ALLOWANCE_MICRO_USD`. Erstattungen, Kündigungen und Ablauf senken das Budget sofort.
  Bei Erreichen antwortet die API `429 BUDGET_EXHAUSTED`; kein OpenAI-Aufruf findet mehr statt.
- Unverändert erhalten: Elektro-Engel-Guard (Schwärzung/Warnungen), App-Bereich nur aus dem Token, AES-256-GCM-
  Verschlüsselung, Defense-Berechtigungsprüfung, Tageslimits je Konto/App/global, Minutenlimit, Idempotenz,
  Export/Löschung. Kontolöschung verschiebt den Verbrauch in eine anonyme Sammelzeile und **setzt das
  Monatsbudget nicht zurück**.
- Unklare Fehler (Timeout, Netzwerk, unlesbare Antwort) lassen die volle Reservierung gebucht, weil OpenAI
  trotzdem abgerechnet haben könnte. Eine HTTP-Fehlerantwort von OpenAI wird nicht berechnet.
- Geldeinheit der Ledger-Spalte `cost_micro_eur`: ab sofort **Mikro-USD** (Schema 007 bleibt unverändert).
  Standardlimits: je Konto/Tag 0,05 USD, je App/Tag 1 USD, global/Tag 1,50 USD, global/Monat 10 USD.
- Standardmodell `gpt-4.1-mini` mit Preisen oberhalb der Liste (0,50 / 2,00 USD je 1 Mio. Tokens). Ein anderes
  `OPENAI_MODEL` wird nur akzeptiert, wenn beide `CHAT_PRICE_*_MICRO_USD_PER_MTOKEN` gesetzt sind
  (es werden keine Preise geraten).
- Alte Cloudflare-Anbindung bleibt nur mit `AI_PROVIDER=cloudflare` nutzbar.

## Einrichtung auf dem Server

Voraussetzung: sauberer Checkout in `/opt/nold/backend`, bestehende Secrets/Variablen
(`POSTGRES_PASSWORD_SECRET_FILE`, `HEALTH_PASSWORD_SECRET_FILE`, TLS, `AUTH_*`, `CHAT_ENCRYPTION_KEY_HOST_FILE`,
`DEVICE_API_PASSWORD_SECRET_FILE` …) sind bereits provisioniert, SecurityChain-P0 ist freigegeben.

1. Schlüssel im [OpenAI-Dashboard](https://platform.openai.com/api-keys) als **eigenes Projekt mit eigenem
   Schlüssel** erstellen und dort zusätzlich ein Projektbudget/Limit von 10 USD setzen
   ([Limits](https://platform.openai.com/settings/organization/limits)). Das ist die zweite, unabhängige Grenze.

2. Secret-Datei anlegen (Eingabe unsichtbar, Schlüssel landet nicht in Shell-Historie oder Prozessliste;
   der Container läuft als UID 10001):

   ```sh
   sudo install -d -m 0700 /opt/nold/secrets
   ( umask 077; read -r -s -p "OpenAI API key: " k; echo
     printf '%s\n' "$k" | sudo tee /opt/nold/secrets/openai_api_key >/dev/null; unset k )
   sudo chown 10001:10001 /opt/nold/secrets/openai_api_key
   sudo chmod 0400 /opt/nold/secrets/openai_api_key
   sudo ls -l /opt/nold/secrets/openai_api_key   # nur Rechte prüfen, Inhalt nie ausgeben
   ```

3. Betriebsvariablen setzen (keine Geheimnisse) und Konfiguration prüfen:

   ```sh
   cd /opt/nold/backend
   git pull --ff-only origin main
   export OPENAI_API_KEY_HOST_FILE=/opt/nold/secrets/openai_api_key
   export AI_ENABLED=1 CHAT_ENABLED=1 AI_PROVIDER=openai
   export APPROVE_AI_CHAT_SCHEMA=1        # nur beim ersten Mal (Migration 007), danach entfernen
   docker compose -f compose.production.yaml config --quiet
   ```

4. Bestehendes Compose-Projekt aktualisieren (nicht `down`, nicht `--volumes`):

   ```sh
   docker compose -f compose.production.yaml up --build -d
   docker compose -f compose.production.yaml ps --all
   curl -fsS https://<BACKEND_HOSTNAME>/health/ready
   ```

5. Schlüssel-Mount prüfen, ohne ihn zu zeigen (Ausgabe: nur Länge und Rechte):

   ```sh
   docker compose -f compose.production.yaml exec -T api sh -c 'stat -c "%a %u" /run/secrets/openai_api_key; test -s /run/secrets/openai_api_key && echo vorhanden'
   docker compose -f compose.production.yaml logs --tail=50 api | grep -c chat_disabled_invalid_configuration
   ```

   Die letzte Zeile muss `0` ausgeben (sonst ist die Konfiguration ungültig und der Chat bleibt aus).

6. Sofort abschalten (Not-Aus, ohne Datenverlust): `AI_KILL_SWITCH=1` setzen und
   `docker compose -f compose.production.yaml up -d api`. Schlüssel rotieren: neue Datei schreiben (Schritt 2),
   `up -d api`, alten Schlüssel im OpenAI-Dashboard löschen.

7. Monatsverbrauch ansehen (nur Summen, keine Inhalte):

   ```sh
   docker compose -f compose.production.yaml exec -T postgres psql -U backend_migrator -d niknolig_health -c \
     "SELECT date_trunc('month', day)::date AS monat, round(sum(cost_micro_eur)/1e6, 4) AS usd FROM ai_usage GROUP BY 1 ORDER BY 1 DESC LIMIT 3"
   ```

## Konfigurationsübersicht

| Variable | Standard | Zweck |
| --- | --- | --- |
| `AI_ENABLED`, `CHAT_ENABLED` | `0` | Opt-in für Support-Route bzw. Chat |
| `AI_PROVIDER` | `openai` | `openai` oder `cloudflare` (alt) |
| `OPENAI_API_KEY_FILE` | `/run/secrets/openai_api_key` | Docker-Secret-Pfad (Compose setzt ihn) |
| `OPENAI_MODEL` | `gpt-4.1-mini` | andere Modelle nur mit `CHAT_PRICE_*_MICRO_USD_PER_MTOKEN` |
| `CHAT_GLOBAL_MONTHLY_COST_MICRO_USD` | `10000000` | globales Monatslimit; über 10 USD nur mit passender `AI_BUDGET_APPROVED_MICRO_USD` |
| `CHAT_GLOBAL_DAILY_COST_MICRO_USD` / `CHAT_APP_DAILY_COST_MICRO_USD` / `CHAT_USER_DAILY_COST_MICRO_USD` | 1,5 / 1 / 0,05 USD | Tageslimits |
| `AI_KILL_SWITCH` | `0` | `1` stoppt alle Provideraufrufe |

Die Support-Route (`/v1/ai/support`, `/v1/ai/memory-assist`) benötigt mit OpenAI zusätzlich die Datenbank-Anmeldung
(`PGHOST`, `PGDATABASE`, `DEVICE_API_DB_USER`, `DEVICE_API_DB_PASSWORD_FILE`) und Migration 007, damit auch ihr
Verbrauch im gemeinsamen Monatsbudget zählt. Fehlt etwas, bleibt sie fail-closed (`AI_DISABLED`).
