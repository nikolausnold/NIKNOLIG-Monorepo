# NIKNOLIG / NIKNOLIG Defense – Produktionskonfiguration (exakte Variablennamen)

Alle Funktionen sind im Quellcode angebunden und fail-closed: Fehlt eine der folgenden Konfigurationen, meldet die
jeweilige Funktion ausdrücklich „nicht verfügbar“ (kein Platzhalter, keine simulierte Erfolgsmeldung). Werte werden
**nicht** im Repository abgelegt. Dateivariablen (`*_FILE`) verweisen auf Secret-Dateien im Container.

## 1. Backend (`backend/`, Umgebung des API-Containers)

| Funktion | Variablen |
| --- | --- |
| Betrieb | `BACKEND_ENV`, `BACKEND_HOST`, `BACKEND_PORT`, `BACKEND_HOSTNAME`, `BACKEND_HOSTNAME_CONFIRMED`, `BACKEND_APP_AREA` |
| Datenbank (Health/Readiness) | `BACKEND_DB_HOST`, `BACKEND_DB_PORT`, `BACKEND_DB_NAME`, `BACKEND_DB_USER`, `BACKEND_DB_PASSWORD`, `HEALTH_DB_USER`, `HEALTH_DB_PASSWORD_FILE`, `PGPASSWORD_FILE`, `DATABASE_URL` (nur Migration) |
| Supabase-Authentifizierung | `AUTH_ISSUER`, `AUTH_JWKS_URL`, `AUTH_AUDIENCE`; je Konto `app_metadata.app_area` (`tools/provision_app_area.py`) |
| Konto-Löschung | `ACCOUNT_ADMIN_KEY_FILE` |
| Migrationen (explizite Freigabe) | `APPROVE_CONTRACT_SCHEMA`, `APPROVE_DEVICE_API_SCHEMA`, `APPROVE_DEVICE_PUSH_SCHEMA`, `APPROVE_ENTITLEMENTS_SCHEMA`, `APPROVE_AI_CHAT_SCHEMA`, `APPROVE_MEMORY_SCHEMA` (jeweils `1`) |
| Geräteverbindung | `DEVICE_API_ENABLED=1`, `DEVICE_TOKEN_SECRET_FILE`, `DEVICE_API_DB_USER`, `DEVICE_API_DB_PASSWORD_FILE` |
| Push (FCM HTTP v1, je App eigenes Projekt) | `PUSH_FCM_NIKNOLIG_SERVICE_ACCOUNT_FILE`, `PUSH_FCM_DEFENSE_SERVICE_ACCOUNT_FILE` |
| Käufe / Defense-Entitlement | `ENTITLEMENTS_ENABLED=1`, `PLAY_PURCHASES_ENABLED=1`, `PLAY_PACKAGE_NAME`, `PLAY_PRODUCT_ID` (aktives Einmalprodukt zu 4,99 €), `PLAY_SERVICE_ACCOUNT_FILE` |
| KI-Abo „Erweiterte KI“ (4,99 €/Monat) | `APPROVE_AI_SUBSCRIPTIONS_SCHEMA=1`, `AI_SUBSCRIPTIONS_ENABLED=1`, `PLAY_AI_SUBSCRIPTION_PRODUCT_ID`, `PLAY_PACKAGE_NAME_NIKNOLIG`, `PLAY_PACKAGE_NAME`, `PLAY_SERVICE_ACCOUNT_FILE` (dasselbe Service-Konto wie bei Käufen) |
| KI-Support (Cloudflare Workers AI) | `AI_ENABLED=1`, `AI_PROVIDER`, `AI_KILL_SWITCH`, `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_AI_TOKEN_FILE` |
| KI-Limits (Aufrufe/Tokens) | `AI_APP_DAILY_CALLS`, `AI_GLOBAL_DAILY_CALLS`, `AI_APP_DAILY_TOKENS`, `AI_CALLS_PER_MINUTE` |
| KI-Chat (OpenAI) | `CHAT_ENABLED=1`, `OPENAI_API_KEY_FILE`, `OPENAI_MODEL`, `CHAT_ENCRYPTION_KEY_FILE`, `CHAT_RETENTION_DAYS`, `CHAT_REQUIRE_ENTITLEMENT` |
| Chat-Kostenlimits | `CHAT_BASIC_USER_DAILY_CALLS`, `CHAT_BASIC_USER_DAILY_COST_MICRO_USD` (kostenlose Basisversion; Standard 10 Anfragen / 15000 µUSD je Tag, nie höher als die erweiterten Werte), `CHAT_PRICE_INPUT_MICRO_USD_PER_MTOKEN`, `CHAT_PRICE_OUTPUT_MICRO_USD_PER_MTOKEN`, `CHAT_USER_DAILY_CALLS`, `CHAT_USER_DAILY_COST_MICRO_USD`, `CHAT_APP_DAILY_COST_MICRO_USD`, `CHAT_GLOBAL_DAILY_COST_MICRO_USD`, `CHAT_GLOBAL_MONTHLY_COST_MICRO_USD`, `CHAT_CALLS_PER_MINUTE` |
| Gedächtnis (optional) | `MEMORY_ENABLED=1`, `MEMORY_ENCRYPTION_KEY_FILE` |

## 2. Android-Build (Gradle-Property oder Umgebungsvariable; je App getrennt)

| Zweck | NIKNOLIG | NIKNOLIG Defense |
| --- | --- | --- |
| Backend-URL (HTTPS-Origin) | `NIKNOLIG_BACKEND_URL` | `NIKNOLIG_DEFENSE_BACKEND_URL` |
| Supabase-URL | `NIKNOLIG_ACCOUNT_AUTH_URL` | `NIKNOLIG_DEFENSE_ACCOUNT_AUTH_URL` |
| Supabase-Publishable-Key | `NIKNOLIG_ACCOUNT_AUTH_KEY` | `NIKNOLIG_DEFENSE_ACCOUNT_AUTH_KEY` |
| Firebase (alle vier gemeinsam, gleiches Projekt) | `NIKNOLIG_FIREBASE_PROJECT_ID`, `NIKNOLIG_FIREBASE_APP_ID`, `NIKNOLIG_FIREBASE_API_KEY`, `NIKNOLIG_FIREBASE_SENDER_ID` | `NIKNOLIG_DEFENSE_FIREBASE_PROJECT_ID`, `NIKNOLIG_DEFENSE_FIREBASE_APP_ID`, `NIKNOLIG_DEFENSE_FIREBASE_API_KEY`, `NIKNOLIG_DEFENSE_FIREBASE_SENDER_ID` |
| Play-Produkt | – (die KI-Abo-Produkt-ID liefert das Backend; keine Build-Variable) | `NIKNOLIG_DEFENSE_PLAY_PRODUCT_ID` (Einmalprodukt) |

Zusätzlich: `NIKNOLIG_REQUIRE_AUTH_CONFIG` (Release erzwingt Auth-Konfiguration). Firebase-Werte sind öffentliche
Client-Kennungen, niemals Service-Account-Dateien. `minSdk` bleibt 26.

## 3. GitHub (Repository-/Environment-Variablen `android-release`)

- Variablen: `NIKNOLIG_BACKEND_URL`, `NIKNOLIG_DEFENSE_BACKEND_URL`, `NIKNOLIG_PRODUCTION_AUTH_URL`,
  `NIKNOLIG_PRODUCTION_AUTH_KEY`, `NIKNOLIG_DEFENSE_PRODUCTION_AUTH_URL`, `NIKNOLIG_DEFENSE_PRODUCTION_AUTH_KEY`,
  die acht Firebase-Variablen aus Abschnitt 2 und `NIKNOLIG_DEFENSE_PLAY_PRODUCT_ID`.
- Secrets (Signierung je App): `NIKNOLIG_RELEASE_KEYSTORE_BASE64`, `NIKNOLIG_RELEASE_STORE_PASSWORD`,
  `NIKNOLIG_RELEASE_KEY_PASSWORD` sowie `NIKNOLIG_DEFENSE_RELEASE_KEYSTORE_BASE64`,
  `NIKNOLIG_DEFENSE_RELEASE_STORE_PASSWORD`, `NIKNOLIG_DEFENSE_RELEASE_KEY_PASSWORD`.
- Optionale Produktions-/Staging-Prüfkonten: `NIKNOLIG_PRODUCTION_TEST_EMAIL/PASSWORD`,
  `NIKNOLIG_DEFENSE_PRODUCTION_TEST_EMAIL/PASSWORD`, `NIKNOLIG_STAGING_*` (siehe Workflows).

## 3a. Automatische Server-Bereitstellung (Backend)

`.github/workflows/backend-deploy.yml` läuft nach erfolgreichen Backend-Tests auf `main` (oder manuell) im GitHub-Environment
`backend-production`: rsync nach `/opt/nold/backend`, dann `scripts/production-deploy.sh deploy` (Preflight, PostgreSQL-Start,
age-verschlüsseltes `pg_dump`-Backup, Build, Migrationen und Readiness-Prüfung). Der Compose-Projektname bleibt `backend`,
wie bei den dokumentierten `docker compose -f compose.production.yaml`-Befehlen; dadurch bleibt das vorhandene `postgres-data`-Volume ausgewählt.
Vorlage der Serverkonfiguration: `backend/production.env.example` → `production.env` (Modus 600).
Ohne die folgenden Werte meldet der Workflow „NOT DEPLOYED“ und deployt nichts:

- Environment-Variablen: `DEPLOY_SSH_HOST`, `DEPLOY_SSH_USER`; Secrets: `DEPLOY_SSH_KEY`, `DEPLOY_SSH_KNOWN_HOSTS` (gepinnter Host-Key).
- Auf dem Server: `production.env` mit den Variablen aus Abschnitt 1, Secret-Dateipfaden (`*_HOST_FILE`, `*_SECRET_FILE`) und einem operator-provisionierten `BACKUP_RECIPIENT`; `age` muss installiert sein.
- Das Deploy-Skript startet PostgreSQL und erstellt vor Migrationen ein verschlüsseltes Backup unter `/opt/nold/backups`; ohne `age` oder Empfänger bricht Preflight ab.
- Die `APPROVE_*_SCHEMA`-Freigaben gelten im Deploy-Skript standardmäßig als erteilt; `0` in `production.env` hält eine Migration zurück. `APPROVE_CONTRACT_SCHEMA=1` genehmigt explizit das vorausgesetzte Vertragsschema.
- Chat-/KI-Limits (`CHAT_*`, `AI_*`) werden nun alle an den API-Container durchgereicht.

## 4. Nicht im Code lösbar

Backend-Deployment mit den Variablen oben, Supabase-Projekte/Redirect-URLs, Firebase-Projekte, aktives Play-Produkt
und Play-Service-Account sowie Signierschlüssel. Ein Test gegen das Live-System oder auf zwei Geräten wurde in diesem
Auftrag nicht ausgeführt.
