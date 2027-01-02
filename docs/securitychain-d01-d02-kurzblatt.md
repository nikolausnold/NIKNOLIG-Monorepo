# SecurityChain-P0 D-01/D-02: Kurzblatt für die menschliche Entscheidung

**Stand: 02.01.2027. Entscheidungsvorlage, nicht genehmigt.** Fasst die offenen
Punkte aus dem [Freigabepaket](securitychain-d01-d02-freigabepaket.md) auf
eine Seite zusammen. Keine Freigabe, keine Statusänderung:
**SecurityChain-P0 bleibt BLOCKED.** Preismodell unberührt. Je App getrennt
entscheiden; eine Freigabe gilt nie für die andere App. Vollständige Blätter
und Quellen stehen im Freigabepaket.

## Was bereits technisch belegt ist (ohne Freigabe)

| Bereich | Beleg |
| --- | --- |
| Token nur in der eigenen App gültig (Issuer, Audience, `app_area`) | `backend/tests/test_app_authentication.py` |
| Export/Löschung nur für App und Konto des Tokens; Löschung nur mit `DELETE_ACCOUNT`, je App eigener Supabase-Admin, wiederholbar | `backend/tests/test_account_api.py` |
| Getrennte Supabase-Konfiguration, Keystore-Einträge und Keychain-Bereiche je App | `backend/tests/test_account_separation.py` |
| Android-Konto-Clients (Registrierung, Bestätigung, Anmeldung, Erneuerung, Reset, Export, Löschung) | `apps/*/src/test/.../Account*Test.kt` |
| iOS-Konto-Client, Export-/Lösch-Client und Keychain-Bereinigung gegen gestubbtes Netzwerk bzw. Test-Keychain | `modules/billing/ios/Tests/AccountAuthTests` (nur in CI auf macOS ausführbar) |
| iOS-Einstellungen mit Datenexport und Kontolöschung (Passwort + doppelte Bestätigung) je App | `modules/billing/ios/AccountSettings.swift`, `AccountManagement.swift`; nicht auf einem Gerät oder gegen echtes Backend erprobt |

Alle Tests verwenden synthetische Werte; kein produktives Supabase-Projekt,
kein echter Schlüssel, keine Nutzerdaten.

## D-01 – je App mit JA/NEIN/ÄNDERN beantworten

| # | Frage (Defense und NIKNOLIG getrennt) | Wirkung bei JA |
| --- | --- | --- |
| 1 | Dürfen Konto-/Profildaten (Felder laut Freigabepaket §2) angezeigt, geändert und gelöscht werden? | Konto-Funktionen dürfen als freigegeben gelten |
| 2 | Darf die Konto-ID bei Kontolöschung an das Supabase-Projekt **dieser** App übergeben werden? Frist/Backups? | Kontolöschung darf produktiv aktiviert werden (Admin-Key je App) |
| 3 | Darf der Nutzer seine Kontodaten als JSON exportieren (Umfang je aktivierter Funktion)? | Export bleibt aktiv |
| 4 | Bleiben Gedächtnis, Geräteverbindung, lokale Kopplung und Push **ausgeschlossen**, bis eigene Zeilen freigegeben sind? | Empfehlung: JA (bleibt aus) |

## D-02 – je App festlegen

| # | Entscheidung | Empfehlung (Entwurf) |
| --- | --- | --- |
| 1 | Identitätsanbieter und Projekt-Ref (zwei getrennte Supabase-Projekte) | Je App eigenes Projekt; Ref benennen |
| 2 | Issuer/Audience je App | Eigener Issuer; Audience-Wert bestätigen |
| 3 | Registrierung: E-Mail-Bestätigung Pflicht; Identitätsprüfung für Rollen | „Confirm email“ je Supabase-Projekt vor Freigabe konfigurieren und nachweisen (im Quellcode nicht belegbar); Rollen separat |
| 4 | Rollen und MFA für Administratoren | Phishing-resistente MFA; derzeit nicht technisch durchgesetzt |
| 5 | Recovery darf MFA/Identität nicht herabstufen | Vor Rollenfreigabe festlegen |
| 6 | Datenregion, Betreiber, Verantwortliche | Benennen |
| 7 | Token-Laufzeit/Widerruf (D-06) | Getrennt entscheiden |

Erforderliche Bestätigung je App: Produkt, Security, Datenschutz/Recht,
Identität/Backend, Betreiber; mit Rolle, Datum, Dokumentversion. Erfolgstests
gegen einen Dienst nur mit schriftlich genehmigten synthetischen Identitäten.
