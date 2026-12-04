# Staging-Backend (Hetzner) – Bereitstellung und Status

Ziel: `https://staging-api.niknolig.com` → Caddy (Host) → `127.0.0.1:8001` → API-Container mit eigener
PostgreSQL-Datenbank. Produktion (`https://api.niknolig.com`, `/opt/nold/backend`) wird nicht verändert.

## Im Repository (neu)
- `backend/compose.staging.yaml`: eigenes Compose-Projekt `niknolig-staging` (eigenes Netz, Volume, Datenbank
  `niknolig_staging`, eigene Secrets aus `STAGING_SECRETS_DIR`), Migration 001+002 nur hier freigegeben,
  Geräte-API aktiv, Port nur `127.0.0.1:8001`.
- `backend/Caddyfile.staging`: HTTPS (automatisches ACME) für `staging-api.niknolig.com`, gleiche Pfad-Allowlist wie Produktion.
- `backend/scripts/staging-deploy.sh`: `init-secrets | preflight | backup | deploy | verify`. Läuft nur aus
  `/opt/nold/staging/backend`, verlangt `acl` auf dem Host, vergibt für Secrets einen eingeschränkten Lese-ACL an UID 10001,
  verwirft doppelte/produktive Secrets und erstellt vor jedem Deploy ein `pg_dump`.
- `backend/staging.env.example`: Vorlage ohne Zugangsdaten (`staging.env` ist git-ignoriert).
- Fix: `.dockerignore` schloss `device_*.py` aus dem Build-Kontext aus (Image war so nicht baubar).

## Verifiziert (lokal, Wegwerf-Umgebung)
- Backend-Tests: 267 OK (1 übersprungen, bereits vorher) mit disposable PostgreSQL.
- Staging-Stack gebaut; Migration 001/002 gegen frische Staging-DB erfolgreich; `/health/ready` 200;
  `/v1/devices/me` und `/v1/links` ohne Token 401; unauthentifizierte Registrierung 400.
  (Test mit nicht-internem Netz, da die Sandbox kein DNS in `internal`-Netzen bot; die veröffentlichte Loopback-Port-Weiterleitung war in der Sandbox nicht prüfbar.)

## NICHT verifiziert
- `StagingIntegrationTest` gegen `staging-api.niknolig.com`: **nicht ausgeführt** (kein Serverzugriff, keine Supabase-Staging-Zugangsdaten). Kein Skip wird als Bestanden gewertet.
- Android-Builds/-Tests: keine lokale SDK; laufen in der CI (`android-build.yml`).
- Keine Produktionsfreigabe; SecurityChain-P0 bleibt BLOCKED.

## Auf Hetzner (95.217.218.15) noch auszuführen
1. DNS: `A staging-api.niknolig.com → 95.217.218.15`.
2. Code nach `/opt/nold/staging/backend` bringen; `cp staging.env.example staging.env; chmod 600 staging.env`; Supabase-**Staging**-Projekt (nicht Produktion) eintragen.
3. `scripts/staging-deploy.sh init-secrets && scripts/staging-deploy.sh preflight` (optional `PRODUCTION_SECRETS_DIR`, `PRODUCTION_AUTH_ISSUER` setzen für Abgleich).
4. Port 443 gehört in Produktion dem Compose-Caddy. Kein Site-Block in diesem Bridge-Container darf auf `host.docker.internal:8001` zeigen: Die API ist nur auf Host-Loopback veröffentlicht und aus dem Container nicht erreichbar. `Caddyfile.staging` kann ein Host-Caddy verwenden, der `127.0.0.1:8001` erreicht, aber erst nach einer ausdrücklich freigegebenen Änderung der Produktions-Proxy-/Port-443-Architektur. Alternativ ist eine separat genehmigte, tatsächlich erreichbare Netzwerkroute erforderlich. Ohne eine davon keine öffentliche Staging-Route aktivieren.
5. `scripts/staging-deploy.sh deploy`, dann `scripts/staging-deploy.sh verify`.
6. Zwei Staging-Testkonten mit `app_metadata.app_area` (`tools/provision_app_area.py`) anlegen; im GitHub-Environment `staging` setzen: Variablen `NIKNOLIG_STAGING_URL=https://staging-api.niknolig.com`, `NIKNOLIG_STAGING_AUTH_URL`; Secrets `NIKNOLIG_STAGING_AUTH_KEY`, `…_APP_EMAIL|PASSWORD`, `…_DEFENSE_EMAIL|PASSWORD`.
7. Workflow „Device link staging integration“ manuell starten: https://github.com/nikolausnold/NIKNOLIG-Monorepo/actions/workflows/device-staging.yml – erst bei Erfolg weiter.

### Fehlender `app_area`-Claim im Staging-Testkonto

Lauf [46655673179](https://github.com/nikolausnold/NIKNOLIG-Monorepo/actions/runs/46655673179/job/142671328132)
meldete für das NIKNOLIG-Testkonto `app_metadata.app_area='missing'`. Der Login war erfolgreich,
aber der Integrationstest wurde nicht ausgeführt. Ob das Defense-Konto korrekt eingerichtet ist,
wurde in diesem Lauf nicht geprüft.

Ein Staging-Administrator muss den Claim im **Staging**-Supabase-Projekt setzen; `user_metadata` ist
kein Ersatz. Im [Supabase-Dashboard](https://supabase.com/dashboard/projects) das Projekt anhand von
`NIKNOLIG_STAGING_AUTH_URL` identifizieren und die UUIDs der beiden unterschiedlichen Testkonten
ermitteln, deren Zugangsdaten im GitHub-Environment `staging` hinterlegt sind. Nicht das
Produktionsprojekt oder Produktionskonten verwenden.

Im Repository-Wurzelverzeichnis mit dem Service-Role-Key **dieses Staging-Projekts** (nicht dem
gewöhnlichen Auth-Key) zunächst die beiden Dry-Runs prüfen, dann mit denselben UUIDs anwenden:

```bash
set +x
read -r -p "Staging Supabase URL: " SUPABASE_URL
read -r -s -p "Staging service-role key: " SUPABASE_SERVICE_ROLE_KEY; echo
export SUPABASE_URL SUPABASE_SERVICE_ROLE_KEY
python3 tools/provision_app_area.py --user-id <APP_USER_UUID> --area niknolig
python3 tools/provision_app_area.py --user-id <DEFENSE_USER_UUID> --area niknolig-defense
# Nach Prüfung der Projekt-URL und UUIDs:
python3 tools/provision_app_area.py --user-id <APP_USER_UUID> --area niknolig --apply
python3 tools/provision_app_area.py --user-id <DEFENSE_USER_UUID> --area niknolig-defense --apply
unset SUPABASE_URL SUPABASE_SERVICE_ROLE_KEY
```

Die Platzhalter durch die jeweiligen UUIDs ersetzen. Der Schlüssel darf nicht in GitHub-Secrets für
den Workflow, Dateien oder Shell-History geschrieben werden. Das Tool bestätigt jeden gesetzten Claim;
anschließend den Workflow erneut manuell starten. Er meldet beide Konten erneut an und prüft die Claims
in den frischen Tokens. Erst ein erfolgreicher Lauf belegt den Integrationstest.

## Vorheriger Live-Befund

Lauf [43073868673](https://github.com/nikolausnold/NIKNOLIG-Monorepo/actions/runs/43073868673) von
`device-staging.yml` meldete `POST /v1/devices` → **HTTP 404**. Das zeigte, dass die damals laufende
Instanz die Geräte-API nicht bereitstellte. Repository-Änderungen aktualisieren den Server nicht;
ein erfolgreicher Test gegen die hier beschriebene Bereitstellung ist weiterhin offen.
`/health/ready` verwendet `backend_health` mit `HEALTH_DB_USER` und `HEALTH_DB_PASSWORD_FILE` für eine
schreibgeschützte Verbindung. Die API selbst verwendet `backend_device_api`; beide Secrets werden
durch `migrate.py` eingerichtet. Bei HTTP 503 zuerst Migration 002 und beide Rollenzugangsdaten
prüfen.
