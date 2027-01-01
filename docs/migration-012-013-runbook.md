# Migration 012/013: Zahlungsbuch – Deployment und Rücknahme

Gilt für `backend/migrations/012_payment_revenue_ledger.sql` und `013_defense_revenue_reverification.sql`. Beide werden
nur mit `--approve-ai-subscriptions-schema` (`APPROVE_AI_SUBSCRIPTIONS_SCHEMA=1`) und erst nach 011 angewendet
(`backend/migrate.py`, je Migration eine Transaktion, Checksummen in `backend_schema_migrations`).

## Was die Migrationen tun

| Migration | Änderung | Rückseitenwirkung |
| --- | --- | --- |
| 012 | Legt `payment_revenue_events` an und übernimmt vorhandene Defense-Käufe (`ON CONFLICT DO NOTHING`). | Additiv; ältere Images können die neue Migrationshistorie dennoch bei der Readiness-Prüfung ablehnen. |
| 013 | Entwertet Defense-Käufe im Zahlungsbuch (`voided_at`), setzt `verified_at`/`purchase_verified_at` von Käufen und Abos auf 1970-01-01. | **Datenändernd.** Käufe zählen erst nach erneuter serverseitiger Store-Prüfung (Wiederherstellung, Einlösung, stündlicher Abgleich). |

Es werden keine Daten gelöscht. Zugang und Kaufstatus bleiben erhalten; nur der Einnahmennachweis für das KI-Budget
wird neu bestätigt. Preise (Defense 4,99 € einmalig, KI-Abo 4,99 € monatlich), Test- und Härtefallregel bleiben unberührt.

## Vor dem Deployment

1. Store-Verifizierung (Apple/Google) ist serverseitig konfiguriert; ohne sie bleibt das KI-Budget auf der kostenlosen Basis.
2. `BACKUP_RECIPIENT` ist gesetzt; `scripts/production-deploy.sh deploy` erstellt vor der Migration automatisch ein mit `age`
   verschlüsseltes `pg_dump` unter `/opt/nold/backups/pre-deploy-*.sql.age` und bricht bei leerem/fehlendem Backup ab.
3. Aktuellen Stand der Historie prüfen (nur lesend):

   ```sql
   SELECT version FROM public.backend_schema_migrations ORDER BY version;
   ```

   Erwartet vor dem Rollout: Versionen bis `011_…`; nach dem Rollout zusätzlich `012_payment_revenue_ledger` und
   `013_defense_revenue_reverification`.

## Deployment

1. Deployment wie üblich über den freigegebenen Workflow „Backend production deployment“ bzw. `production-deploy.sh deploy`
   (Preflight → Backup → Build → `migrate` → API → Proxy → Verifikation). Kein zweiter manueller Migrationslauf.
   Fehlt `APPROVE_AI_SUBSCRIPTIONS_SCHEMA` in `production.env`, setzt das Skript es standardmäßig auf `1`.
   Zum Zurückhalten von 012/013 muss der Wert ausdrücklich `0` sein. Das Flag ersetzt keine Produktionsfreigabe.
2. Migration nie parallel oder wiederholt von Hand starten; `migrate.py` bricht bei Historienabweichung ab.

## Verifikation nach dem Deployment (nur lesend)

```sql
-- 1. Historie vollständig
SELECT version FROM public.backend_schema_migrations WHERE version >= '012' ORDER BY version;
-- 2. Tabelle vorhanden, keine Kontobezüge
SELECT to_regclass('public.payment_revenue_events');
SELECT column_name FROM information_schema.columns WHERE table_name = 'payment_revenue_events' ORDER BY ordinal_position;
-- 3. Anzahl der Einträge nach Art und Status (keine personenbezogenen Daten)
SELECT kind, store, (voided_at IS NULL) AS counted, count(*) FROM payment_revenue_events GROUP BY 1, 2, 3;
```

Zusätzlich: `GET /health/ready` liefert `ready`; ein Testkonto kann Status abrufen (`/v1/subscriptions/ai`). Nach 013 ist
zu erwarten, dass Defense-Käufe zunächst `counted = false` sind und nach erneuter Prüfung wieder zählen.

## Rücknahme

Entscheidungsreihenfolge – jeweils die kleinste ausreichende Maßnahme:

1. **Fehler in der Anwendung (Schema unauffällig):** Reiner Image-Rollback nur auf ein freigegebenes Image, dessen
   Readiness mit der tatsächlich angewendeten Migrationshistorie geprüft wurde. Die Migrationen werden dabei **nicht**
   zurückgenommen. Andernfalls Vorwärtskorrektur oder den unten beschriebenen freigegebenen Restore-Pfad wählen.
2. **Fehler in den Ergebnissen von 013 (Einnahmen zählen nicht):** Vorwärtskorrektur durch erneute Store-Prüfung
   (Käufer stellen in der App wieder her, der stündliche Abgleich verarbeitet Abos). Kein Schema-Eingriff nötig.
3. **Datenbank muss auf den Stand vor 012/013 zurück:** Nur durch Wiederherstellen des verschlüsselten Pre-Deploy-Backups.
   Dabei gehen alle seit dem Backup geschriebenen Daten verloren (Konten-, Kauf- und Chatdaten).
   - Backup mit `age --decrypt` in eine **isolierte, leere** Datenbank einspielen (`pg_restore`), Historie und Zeilenzahlen
     prüfen und erst danach nach ausdrücklicher Freigabe die Produktionsverbindung umstellen.
   - Vor dem Umschalten das Image auf eine Version zurücksetzen, die 012/013 nicht erwartet.
   - Kein `DROP TABLE` und keine manuellen Löschungen in `backend_schema_migrations` auf der Produktionsdatenbank: 013 hat
     bereits Zeitstempel überschrieben, das ist ohne Backup nicht sauber umkehrbar.

Jede Rücknahme, die Daten verändert oder verwirft, braucht eine ausdrückliche Freigabe der Betriebsverantwortlichen.
Ein erfolgreicher Restore-Test oder eine Rollback-Übung ist damit weiterhin **nicht** belegt (siehe
[`production-readiness-checklist.md`](production-readiness-checklist.md)); dieses Dokument ersetzt sie nicht.
