# Android background services and push

Both apps run WorkManager background synchronisation and receive Firebase Cloud Messaging (FCM) wake-ups. NIKNOLIG
(`com.niknolig.app`) and NIKNOLIG Defense (`com.niknolig.defense`) use **separate Firebase projects**, separate
notification channels, separate preferences and separate WorkManager jobs.

## Firebase configuration

No `google-services.json` is bundled. Each app reads the public client identifiers of its own Firebase project at
build time (repository variables, or Gradle properties of the same lower-camel name):

| App | Variables |
| --- | --- |
| NIKNOLIG | `NIKNOLIG_FIREBASE_PROJECT_ID`, `_APP_ID`, `_API_KEY`, `_SENDER_ID` |
| NIKNOLIG Defense | `NIKNOLIG_DEFENSE_FIREBASE_PROJECT_ID`, `_APP_ID`, `_API_KEY`, `_SENDER_ID` |

Gradle rejects partial sets, malformed values and a project shared by both apps. Without them the apps still build;
**Settings → Background activity and push** names the missing variables and push stays off. Restrict each API key to
the matching package name and signing-certificate SHA-1 in the Google Cloud console.

The backend needs one FCM service account per area (`PUSH_FCM_NIKNOLIG_SERVICE_ACCOUNT_FILE`,
`PUSH_FCM_DEFENSE_SERVICE_ACCOUNT_FILE`, see `backend/push.py`). Pushes are data-only wake-ups (`type=sync`); message
content is fetched over the authenticated device session and never travels through Google.

## Behaviour

- Token registration: `PUT /v1/devices/me/push` after sign-in, on `onNewToken`, and refreshed weekly; removed on
  sign-out or when push is switched off.
- Sync: a periodic job (about hourly, network connected, battery not low) plus an immediate job on every push.
  Failures retry with exponential backoff, which is the automatic reconnect to the backend.
- Notifications: security alerts (high importance) and device activity channels; the lock screen shows only a
  generic text. Android 13+ asks for `POST_NOTIFICATIONS`; the settings screen shows the current state.
- NIKNOLIG Defense only: a local security check every ~30 minutes (no network needed). New concrete findings raise a
  local notification even while the app is closed and are queued for the backend event log.
- Older Android (API 26+): local checks and notifications work everywhere. Device linking, device sync and push
  require Android 13+ (hardware-backed Ed25519 device keys) and the settings screen says so.
- The device-link gate (SecurityChain-P0) is respected: while it is closed, push registration and device sync are
  reported as locked and make no device requests.

## Limits of Android

Background work is scheduled by Android and can be delayed by Doze and vendor battery savers. A force-stopped app
receives no push and runs no jobs until it is opened again. The apps do not request a battery-optimisation exemption.
