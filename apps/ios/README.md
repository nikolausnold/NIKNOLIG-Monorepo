# Native iOS previews

`NIKNOLIG.xcodeproj` contains two independent native targets: `NIKNOLIG` and
`NIKNOLIG Defense`. They use the existing product identifiers
`com.niknolig.app` and `com.niknolig.defense`; neither target shares app data,
credentials, or runtime code with the other.

The apps implement local learning-profile preferences, a truthful local
assistant preview in NIKNOLIG, offline FAQs and typed escalation tickets through
the shared support core, separate user-triggered liveness and readiness checks, and
user-confirmed email handoff. The support flow itself does not call the AI endpoint; AI chat lives in the billing screen.
The Defense home screen places the emergency limitation first and directs users
in immediate danger to local emergency services. Health results distinguish
unconfigured, timeout, network, HTTP, and invalid-response states; `ready` only
describes the health endpoint and does not enable product or AI functions.
It adds no camera,
microphone, location, Bluetooth, or background permissions. Defense explicitly
states that emergency and infrastructure-detection features are unavailable;
it does not claim to dispatch assistance or transmit location.

Account: the billing screen of each app provides registration with e-mail confirmation, sign-in, resending the
confirmation e-mail and PKCE-protected password reset against the app's own account project
(`modules/billing/ios/AccountAuth.swift`). Confirmation e-mails point to the HTTPS page `/account/confirmed` of the backend origin, because the account
service may attach session tokens to that link and a custom URL scheme is not exclusive to one app. Reset links return
to the app through the custom URL scheme equal to its bundle identifier (`AccountLinks-Info.plist`); they carry only a
PKCE code that is useless without the verifier kept in the Keychain. A link that arrives while another action runs stays
in the inbox and is processed as soon as the app is idle. Only the
refresh token is kept, in a this-device-only Keychain item private to each app. These flows need real Supabase
redirect allow-list entries and e-mail delivery and have not been exercised on a device.

The iOS 16.0 deployment target is a provisional technical baseline for
`NavigationStack`, not an approved support matrix or store decision. App Store
identifiers, account ownership, privacy declarations, signing team, release
approvals remain to be verified. Both targets now default to the operator-confirmed
`https://api.niknolig.com` for public health checks only. Override
`NIKNOLIG_BACKEND_URL` and `NIKNOLIG_DEFENSE_BACKEND_URL` independently at build
time if needed. An explicitly empty or invalid origin reports "not configured"
without opening a connection.

`GET /health/live` accepts only `{"status":"live"}`; `GET /health/ready` accepts
only `{"status":"ready"}`. A live process does not establish database readiness
or product availability. HTTP failures (including readiness `503`), timeouts,
network/TLS failures and invalid responses remain visible as distinct states.
The ephemeral sessions disable cookies, credential storage and caching, reject
redirects, limit responses to 4,096 bytes and keep the existing five-second
timeouts and system TLS validation. Neither check sends user data or enables
authentication, device binding or product data flows.

Open the project on macOS with Xcode and build each target separately. No shared
schemes are committed; CI uses explicit `-target` builds. The Linux editing
environment cannot run Xcode. The `iOS app builds` workflow compiles both targets
in Debug and Release for the simulator without signing, using separate example
origins. A configured CI job is not a successful build result: inspect its actual
run before claiming compilation. Neither simulator compilation nor core tests
establish signed device archives, TestFlight, product or SecurityChain-P0 approval.

The support implementation is in
[`modules/support`](../../modules/support/README.md) and is compiled into both
native app targets. Its Swift package tests run with
`swift test --package-path modules/support/ios`.

## Backend configuration gate

Both targets run `tools/validate_ios_backend.py` before compilation (Python 3
must be available on the Xcode host). The product bundle identifier selects
exactly one setting:

| Target | Build setting | Generated Info.plist key |
| --- | --- | --- |
| NIKNOLIG | `NIKNOLIG_BACKEND_URL` | `BackendBaseURL` |
| NIKNOLIG Defense | `NIKNOLIG_DEFENSE_BACKEND_URL` | `BackendBaseURL` |

Only Debug permits an empty value; its health client reports not configured.
Release and other configurations require the target's own nonempty HTTPS origin.
Nonempty Debug values undergo the same syntax checks. Credentials, paths beyond
`/`, queries, fragments, invalid ports, placeholder and loopback hosts fail the
build without printing the supplied URL. Validation never performs DNS or HTTP
requests and does not certify operator approval or production availability.
No fallback from one app's setting to the other is allowed. Two apps may use the
same origin only if the operator explicitly approves it for each app.

The simulator CI's `*.example.com` values are isolated compilation fixtures,
never approved production settings. For actual device archives, the Apple
release operator must supply separately approved origins, an authorized signing
team, existing certificates/profiles and approved distribution/export settings.
This repository does not create or retrieve those credentials.

## Billing (StoreKit 2)

`modules/billing/ios/StoreBilling.swift` is shared by both targets: password sign-in (token kept in memory only),
StoreKit 2 purchase/restore, and server validation via the backend. It needs `NIKNOLIG_ACCOUNT_AUTH_URL`/`_KEY`
(Defense: `NIKNOLIG_DEFENSE_...`); when empty the screen reports "not configured". See
`docs/apple-storekit-setup.md` for the required App Store Connect setup.
`modules/billing/ios/AIChat.swift` is the authenticated AI chat (`/v1/chat/*`, account token only); plan, limits and
budget are decided by the server. The 4.99 EUR/month AI subscription is sold only when the backend reports that it
can verify Apple purchases, the product has exactly that price and period, and no other subscription is active; the
StoreKit transaction is finished only after the backend confirmed it. Restore, management and refunds are handled
through the same backend verification.

The account client (`modules/billing/ios/AccountAuth.swift`) has XCTest coverage for registration, confirmation
mails, sign-in/out, session refresh, password reset (PKCE) and link parsing against a stubbed URL protocol (no network,
no real account project): `swift test --package-path modules/billing/ios` (macOS only; CI runs it in the `iOS app builds`
workflow). The Keychain storage (`AccountCredentialsStore`: round trip, replacement, expiry, per-app isolation, `clearAll`), the
account backend client and the export document are covered by the same package tests (real Keychain of the test host,
stubbed network).

Account management: each app has its own "Einstellungen" screen (`modules/billing/ios/AccountSettings.swift`) reached
from its home screen. It shows the signed-in address, offers sign-out, a JSON data export and permanent account deletion,
using the existing backend routes `GET /v1/account/export` and `DELETE /v1/account` of the app's own backend origin and
the app's own account token (`AccountManagement.swift`, shared with Android semantics). Export: the backend document and
the account record are combined into one file that is saved only where the user chooses (system file exporter).
Deletion: the user must enter the password again and confirm twice; the password is checked with a fresh sign-in whose
session is used only for the request (and revoked if the request fails). Only after the backend answers
`{"status":"deleted"}` are the Keychain items (refresh token, recovery verifiers), the in-memory session, the learning
profile preferences, the support queue and its encryption key removed. Before server confirmation, failures leave local
data untouched. If local cleanup fails after confirmation, Settings reports that the server account is already deleted
and offers a retry that survives app restarts, without repeating the server request. An active or stored session must be
signed out before retrying; the retry removes this app's local data. The NIKNOLIG and NIKNOLIG Defense targets each own their session object, Keychain service
(`<bundle id>.account`), account project and backend origin; neither can reach the other's account.

Not exercised: a real account project, a real backend with `DEVICE_API_ENABLED` and the per-app admin key, or a device.
Deletion stays unavailable in production until the backend reports it (`503 ACCOUNT_DELETION_UNAVAILABLE`), and
SecurityChain-P0 D-01/D-02 remain undecided and BLOCKED; this change enables nothing in production and changes no price.
