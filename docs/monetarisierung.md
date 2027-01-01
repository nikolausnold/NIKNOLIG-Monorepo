# Preismodell, Kündigung und KI-Kosten

## Verbindliches Preismodell

- NIKNOLIG: kostenlos (inkl. Basis-KI mit engen Tageslimits).
- NIKNOLIG Defense: 5 Tage kostenlos testen, danach einmalig 4,99 € (kein Abo).
- Härtefallzugang: einmalig 48 Stunden kostenlos, getrennt vom Test.
- Erweiterte KI: optional 4,99 € pro Monat, jederzeit kündbar.
- Endpreise inkl. Steuern zeigt der jeweilige Store vor der Bestätigung an.

## Zahlungen

Google Play Billing und Apple StoreKit 2 werden ausschließlich serverseitig verifiziert und im Backend je Konto
gespeichert. Ein Konto kann pro Produkt nur einen aktiven Anspruch haben; derselbe Kauf-Token kann nur einem Konto
gehören (409 bei Konflikt). Es gibt keine simulierten Zahlungen.

## Kündigung

- Google Play: Play Store → Zahlungen & Abos → Abos.
- Apple: Einstellungen → Apple-ID → Abonnements (Link in der App: https://apps.apple.com/account/subscriptions).
- Apple-Abos lassen sich auch unter Android über diesen Link verwalten; Google-Abos nur im Play Store.
- Der Zugang bleibt bis zum Ende der bezahlten Laufzeit; Erstattungen, Kündigungen und Ablauf verarbeitet der Server
  automatisch (stündlicher Abgleich je Abo, Google-`voidedpurchases` alle 30 Minuten, Apple-Transaktionshistorie).
- Bezahlte KI wird nur freigeschaltet, wenn die Kaufverifizierung konfiguriert ist und den Kauf bestätigt hat;
  ohne Verifizierung gilt immer die kostenlose Basis-KI.

## Anzeige in der App

Zahlungsstatus, Restzeit, KI-Verbrauch (Aufrufe/Kostenanteil/Reset) und Preise zeigt `BillingView` (iOS) bzw.
`EntitlementActivity` (Android).

## KI-Budget

Siehe `docs/openai-ai-deployment.md`: Standard 10 USD/Monat; Erhöhung nur mit identischer
`AI_BUDGET_APPROVED_MICRO_USD`; optional einnahmenbasiertes Budget (`AI_DYNAMIC_BUDGET=1`). Die Reservierung
erfolgt atomar in der Datenbank, Überschreitungen werden mit `429 BUDGET_EXHAUSTED` verhindert. Einnahmen kommen aus
dem Zahlungsbuch (ein Ereignis je verifizierter Zahlung mit Zahlungszeitpunkt, nie doppelt; Erstattungen entwerten).
Preise (4,99 € Abo monatlich, 4,99 € Defense einmalig) und die dynamischen Kostenlimits bleiben unverändert.

## Rechtlich (extern, offen)

AGB, Datenschutzerklärung und Widerrufsbelehrung liegen nur als ungeprüfte Entwürfe vor
(`docs/AGB-ENTWURF.md`, `docs/LEGAL-CHECKLIST.md`). Vor Veröffentlichung ist eine juristische Prüfung und das
Veröffentlichen unter öffentlichen URLs nötig. Widerruf bei digitalen Inhalten: Hinweis zum Erlöschen des
Widerrufsrechts bei Beginn der Ausführung ist Teil der juristischen Prüfung; Store-Erstattungsregeln gelten zusätzlich.
