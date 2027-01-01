"""Optional extended-AI subscription (4.99 EUR per month) for both apps, verified server-side with Google Play.

Fail closed: routes exist only with complete operator configuration. A subscription is accepted only
after Google Play confirms it for this app's package, the configured product and the authenticated
account. Access is granted only while Play reports the subscription as active, cancelled-but-paid or in
grace period and its expiry lies in the future. Refunds, expiry and cancellation are picked up by
re-verification; a Play outage never grants new access (it only keeps an already verified one until its
recorded expiry). The free basic AI tier never depends on this module.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from urllib import error as urlerror
from urllib import request as urlrequest
from uuid import uuid4

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictStr, ValidationError
from starlette.concurrency import run_in_threadpool

import device_api
import payment_ledger
from authentication import AppAreaMismatch, AuthenticationUnavailable, InvalidAccessToken
from entitlements import (
    Conflict, PLAY_API, PlayPurchaseVerifier, PurchaseRejected, PurchaseRetired, PurchaseUnavailable,
    account_hash, apple_account_token, token_hash,
)

HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
APPS = ("niknolig", "niknolig-defense")
DEFAULT_PACKAGES = {"niknolig": "com.niknolig.app", "niknolig-defense": "com.niknolig.defense"}
PRICE_EURO = "4.99"
MAX_BODY = 4096
REVERIFY_SECONDS = 3600
PLAY_RETRY_SECONDS = 30
FUNDING_REVERIFY_INTERVAL_SECONDS = 1800
FUNDING_REVERIFY_BATCH_SIZE = 100
VOIDED_POLL_SECONDS = 1800
VOIDED_LOOKBACK_DAYS = 14
VOIDED_MAX_PAGES = 20
VOIDED_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
ACCESS_STATES = frozenset({"active", "canceled", "grace"})
PLAY_STATES = {
    "SUBSCRIPTION_STATE_ACTIVE": "active",
    "SUBSCRIPTION_STATE_CANCELED": "canceled",
    "SUBSCRIPTION_STATE_IN_GRACE_PERIOD": "grace",
    "SUBSCRIPTION_STATE_ON_HOLD": "on_hold",
    "SUBSCRIPTION_STATE_PAUSED": "on_hold",
    "SUBSCRIPTION_STATE_EXPIRED": "expired",
}
MANAGE_URL = "https://play.google.com/store/account/subscriptions"
APPLE_MANAGE_URL = "https://apps.apple.com/account/subscriptions"


def subscription_view(row, now, *, product_id=None, package_name=None):
    """Pure status mapping; `now` and the row times come from the database clock."""
    view = {"priceEuro": PRICE_EURO, "periodMonths": 1, "active": False, "state": "none",
            "autoRenewing": False}
    if product_id and (row is None or row.get("state") != "on_hold"):
        view["productId"] = product_id
    if row is None:
        return view
    store = row.get("store")
    if store is not None:
        view["store"] = store
    if store == "apple":
        view["manageUrl"] = APPLE_MANAGE_URL
    elif store == "google_play":
        if product_id and package_name:
            view["manageUrl"] = (f"{MANAGE_URL}?sku={quote(product_id, safe='')}"
                                 f"&package={quote(package_name, safe='')}")
        else:
            view["manageUrl"] = MANAGE_URL
    live = row["state"] in ACCESS_STATES and row["expires_at"] > now
    state = row["state"] if row["state"] not in ACCESS_STATES or live else "expired"
    view.update(state=state, active=live, autoRenewing=bool(row["auto_renewing"]) and live,
                expiresAt=row["expires_at"].isoformat())
    return view


def record_payment(connection, purchase_token, info):
    """Books the verified latest subscription payment and voids refunded ones in the payment ledger."""
    for order_id in info.get("voided_orders") or ():
        payment_ledger.void_event(connection, payment_ledger.subscription_key(purchase_token, order_id))
    payment = info.get("payment")
    if payment:
        payment_ledger.record(
            connection, kind="subscription", purchase_token=purchase_token, paid_at=payment["paid_at"],
            event_key=payment_ledger.subscription_key(purchase_token, payment["order_id"]))


class SubscriptionStore:
    def __init__(self, connect):
        self._connect = connect

    def ping(self, lease=None):
        with self._connect() as connection:
            if lease is not None:
                lease.attach(connection)
            import migrate
            migrate.check_ai_subscriptions_ready(connection)

    async def ping_bounded(self):
        import asyncio
        from device_store import _ConnectionLease
        lease = _ConnectionLease()
        task = asyncio.ensure_future(run_in_threadpool(self.ping, lease))
        try:
            await asyncio.shield(task)
        except BaseException:
            lease.close()
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            raise

    @staticmethod
    def _read(connection, app, account_id):
        row = connection.execute(
            "SELECT state, expires_at, auto_renewing, "
            "CASE WHEN left(purchase_token, 6) = 'apple:' THEN 'apple' ELSE 'google_play' END, now() "
            "FROM ai_subscriptions "
            "WHERE app = %s AND account_id = %s", (app, account_id)).fetchone()
        if row is None:
            return None, connection.execute("SELECT now()").fetchone()[0]
        return {"state": row[0], "expires_at": row[1], "auto_renewing": row[2], "store": row[3]}, row[4]

    def row(self, app, account_id):
        with self._connect() as connection:
            return self._read(connection, app, account_id)

    def claim_stale_token(self, app, account_id):
        """Claim a stale Play verification without letting concurrent requests duplicate it."""
        with self._connect() as connection:
            with connection.transaction():
                self._ensure_guard(connection, app, account_id)
                guard = self._lock_guard(connection, app, account_id)
                if guard is None or guard[0] is not None:
                    return None
                row = connection.execute(
                    "UPDATE ai_subscriptions SET verification_retry_at = "
                    "now() + make_interval(secs => %s) WHERE app = %s AND account_id = %s "
                    "AND state IN ('active', 'canceled', 'grace', 'on_hold') "
                    "AND (verified_at < now() - make_interval(secs => %s) "
                    "OR (expires_at <= now() AND verified_at < expires_at)) "
                    "AND (verification_retry_at IS NULL OR verification_retry_at <= now()) "
                    "RETURNING purchase_token",
                    (PLAY_RETRY_SECONDS, app, account_id, REVERIFY_SECONDS)).fetchone()
                if row is None:
                    return None
                revision = connection.execute(
                    "UPDATE ai_subscription_account_guards SET verification_revision = "
                    "verification_revision + 1 WHERE app = %s AND account_hash = %s "
                    "RETURNING verification_revision", (app, self._account_hash(account_id))).fetchone()[0]
        return row[0], revision

    def stale_funding_accounts(self, after=None, limit=FUNDING_REVERIFY_BATCH_SIZE):
        query = (
            "SELECT app, account_id FROM ai_subscriptions "
            "WHERE state IN ('active', 'canceled', 'grace', 'on_hold') "
            "AND (verified_at < now() - make_interval(secs => %s) "
            "OR (expires_at <= now() AND verified_at < expires_at)) "
            "AND (verification_retry_at IS NULL OR verification_retry_at <= now()) "
        )
        params = [REVERIFY_SECONDS]
        if after is not None:
            query += "AND (app, account_id) > (%s, %s) "
            params.extend(after)
        query += "ORDER BY app, account_id LIMIT %s"
        params.append(limit)
        with self._connect() as connection:
            return connection.execute(query, params).fetchall()

    @staticmethod
    def _account_hash(account_id):
        return bytes.fromhex(account_hash(account_id))

    def _ensure_guard(self, connection, app, account_id):
        connection.execute(
            "INSERT INTO ai_subscription_account_guards (app, account_hash) VALUES (%s, %s) "
            "ON CONFLICT DO NOTHING", (app, self._account_hash(account_id)))

    def _lock_guard(self, connection, app, account_id):
        return connection.execute(
            "SELECT deleted_at, verification_revision FROM ai_subscription_account_guards "
            "WHERE app = %s AND account_hash = %s FOR UPDATE",
            (app, self._account_hash(account_id))).fetchone()

    def begin_verification(self, app, account_id):
        with self._connect() as connection:
            with connection.transaction():
                self._ensure_guard(connection, app, account_id)
                guard = self._lock_guard(connection, app, account_id)
                if guard is None or guard[0] is not None:
                    return None
                return connection.execute(
                    "UPDATE ai_subscription_account_guards SET verification_revision = "
                    "verification_revision + 1 WHERE app = %s AND account_hash = %s "
                    "RETURNING verification_revision", (app, self._account_hash(account_id))).fetchone()[0]

    def apply_verification(self, app, account_id, purchase_token, info, revision):
        with self._connect() as connection:
            with connection.transaction():
                guard = self._lock_guard(connection, app, account_id)
                if guard is None or guard[0] is not None or guard[1] != revision:
                    return False
                cursor = connection.execute(
                    "UPDATE ai_subscriptions SET state = %s, expires_at = %s, auto_renewing = %s, "
                    "verified_at = now(), verification_retry_at = NULL, acknowledged = %s, "
                    "acknowledgement_retry_at = CASE WHEN %s THEN NULL ELSE acknowledgement_retry_at END "
                    "WHERE app = %s AND account_id = %s AND purchase_token_hash = %s",
                    (info["state"], info["expires_at"], info["auto_renewing"],
                     info.get("acknowledged", False), info.get("acknowledged", False), app, account_id,
                     token_hash(purchase_token)))
                if cursor.rowcount != 1:
                    return False
                record_payment(connection, purchase_token, info)
                return True

    def revoke(self, app, account_id, purchase_token, revision):
        with self._connect() as connection:
            with connection.transaction():
                guard = self._lock_guard(connection, app, account_id)
                if guard is None or guard[0] is not None or guard[1] != revision:
                    return False
                cursor = connection.execute(
                    "UPDATE ai_subscriptions SET state = 'revoked', verified_at = now(), "
                    "verification_retry_at = NULL "
                    "WHERE app = %s AND account_id = %s AND purchase_token_hash = %s",
                    (app, account_id, token_hash(purchase_token)))
                payment_ledger.void_token(connection, purchase_token)
                return cursor.rowcount == 1

    def void_payment(self, event_key):
        with self._connect() as connection:
            payment_ledger.void_event(connection, event_key)

    def claim_acknowledgement(self, app, account_id):
        with self._connect() as connection:
            row = connection.execute(
                "UPDATE ai_subscriptions SET acknowledgement_retry_at = "
                "now() + make_interval(secs => %s) WHERE app = %s AND account_id = %s "
                "AND NOT acknowledged AND state IN ('active', 'canceled', 'grace', 'on_hold') "
                "AND (acknowledgement_retry_at IS NULL OR acknowledgement_retry_at <= now()) "
                "RETURNING purchase_token",
                (PLAY_RETRY_SECONDS, app, account_id)).fetchone()
        return row[0] if row else None

    def claim_due_acknowledgement(self):
        with self._connect() as connection:
            return connection.execute(
                "UPDATE ai_subscriptions SET acknowledgement_retry_at = "
                "now() + make_interval(secs => %s) WHERE (app, account_id) = ("
                "SELECT app, account_id FROM ai_subscriptions "
                "WHERE NOT acknowledged AND state IN ('active', 'canceled', 'grace', 'on_hold') "
                "AND (acknowledgement_retry_at IS NULL OR acknowledgement_retry_at <= now()) "
                "ORDER BY acknowledgement_retry_at NULLS FIRST, created_at "
                "FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING app, account_id, purchase_token",
                (PLAY_RETRY_SECONDS,)).fetchone()

    def mark_acknowledged(self, app, account_id, purchase_token):
        with self._connect() as connection:
            connection.execute(
                "UPDATE ai_subscriptions SET acknowledged = TRUE, acknowledgement_retry_at = NULL "
                "WHERE app = %s AND account_id = %s AND purchase_token_hash = %s",
                (app, account_id, token_hash(purchase_token)))

    def erase(self, app, account_id):
        """Erase account data and persist an app-scoped deletion marker under the verification lock."""
        with self._connect() as connection:
            subscriptions = connection.execute(
                "SELECT to_regclass('public.ai_subscriptions')").fetchone()[0]
            if subscriptions is not None:
                guards = connection.execute(
                    "SELECT to_regclass('public.ai_subscription_account_guards')").fetchone()[0]
                if guards is None:
                    raise RuntimeError("AI subscription account guards are unavailable")
                with connection.transaction():
                    self._ensure_guard(connection, app, account_id)
                    self._lock_guard(connection, app, account_id)
                    connection.execute(
                        "UPDATE ai_subscription_account_guards SET deleted_at = COALESCE(deleted_at, now()), "
                        "verification_revision = verification_revision + 1 "
                        "WHERE app = %s AND account_hash = %s",
                        (app, self._account_hash(account_id)))
                    connection.execute(
                        "DELETE FROM ai_subscriptions WHERE app = %s AND account_id = %s",
                        (app, account_id))

    def record(self, app, account_id, purchase_token, info, verify_existing, revision):
        """Binds a verified subscription only if its verification is current and the account is not deleted."""
        import psycopg
        digest = token_hash(purchase_token)
        linked = info.get("linked_token")
        try:
            with self._connect() as connection:
                with connection.transaction():
                    guard = self._lock_guard(connection, app, account_id)
                    if guard is None or guard[0] is not None or guard[1] != revision:
                        raise Conflict
                    existing = connection.execute(
                        "SELECT purchase_token_hash, purchase_token FROM ai_subscriptions "
                        "WHERE app = %s AND account_id = %s FOR UPDATE", (app, account_id)).fetchone()
                    if (existing is not None and bytes(existing[0]) != digest
                            and (not linked or token_hash(linked) != bytes(existing[0]))):
                        try:
                            previous = verify_existing(app, existing[1], account_id)
                        except PurchaseRetired:
                            previous = None
                        if previous is not None:
                            now = connection.execute("SELECT clock_timestamp()").fetchone()[0]
                            if previous["state"] != "expired" or previous["expires_at"] > now:
                                raise Conflict
                    if existing is None or bytes(existing[0]) != digest:
                        inserted = connection.execute(
                            "INSERT INTO ai_subscription_token_tombstones (purchase_token_hash) "
                            "VALUES (%s) ON CONFLICT DO NOTHING RETURNING purchase_token_hash",
                            (digest,)).fetchone()
                        if inserted is None:
                            raise Conflict
                    connection.execute(
                        "INSERT INTO ai_subscriptions (app, account_id, purchase_token_hash, "
                        "purchase_token, state, expires_at, auto_renewing, verified_at, acknowledged) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, now(), %s) "
                        "ON CONFLICT (app, account_id) DO UPDATE SET "
                        "purchase_token_hash = EXCLUDED.purchase_token_hash, "
                        "purchase_token = EXCLUDED.purchase_token, state = EXCLUDED.state, "
                        "expires_at = EXCLUDED.expires_at, auto_renewing = EXCLUDED.auto_renewing, "
                        "verified_at = now(), verification_retry_at = NULL, "
                        "acknowledged = EXCLUDED.acknowledged, "
                        "acknowledgement_retry_at = CASE WHEN EXCLUDED.acknowledged "
                        "THEN NULL ELSE ai_subscriptions.acknowledgement_retry_at END",
                        (app, account_id, digest, purchase_token, info["state"],
                         info["expires_at"], info["auto_renewing"], info.get("acknowledged", False)))
                    record_payment(connection, purchase_token, info)
                    return self._read(connection, app, account_id)
        except psycopg.errors.UniqueViolation:
            raise Conflict from None


class PlaySubscriptionVerifier(PlayPurchaseVerifier):
    """Verifies and acknowledges subscriptions via the Google Play Developer API (subscriptionsv2)."""

    def __init__(self, service_account: dict, packages: dict, product_id: str):
        if set(packages) != set(APPS) or not all(packages.values()):
            raise ValueError("A Play package per app is required")
        super().__init__(service_account, packages["niknolig-defense"], product_id)
        self.packages = dict(packages)

    def _get(self, app, suffix, method="GET", body=None, legacy=False):
        package = quote(self.packages[app], safe="")
        if legacy:
            path = f"purchases/subscriptions/{quote(self.product_id, safe='')}/tokens/{suffix}"
        else:
            path = f"purchases/subscriptionsv2/tokens/{suffix}"
        return self._call(urlrequest.Request(
            f"{PLAY_API}/{package}/{path}", method=method, data=body,
            headers={"Authorization": f"Bearer {self._access_token()}",
                     "Content-Type": "application/json"}))

    def fetch(self, app, purchase_token: str, account_id: str) -> dict:
        """Returns the verified subscription; raises PurchaseRejected for foreign, unknown or pending ones."""
        url_token = quote(purchase_token, safe="")
        data = self._get(app, url_token)
        state = PLAY_STATES.get(data.get("subscriptionState"))
        identifiers = data.get("externalAccountIdentifiers")
        items = data.get("lineItems")
        if (state is None or not isinstance(items, list) or len(items) != 1
                or not isinstance(items[0], dict) or items[0].get("productId") != self.product_id
                or not isinstance(identifiers, dict)
                or identifiers.get("obfuscatedExternalAccountId") != account_hash(account_id)):
            raise PurchaseRejected
        try:
            expires = datetime.fromisoformat(str(items[0]["expiryTime"]).replace("Z", "+00:00"))
        except (KeyError, ValueError):
            raise PurchaseUnavailable from None
        if expires.tzinfo is None:
            raise PurchaseUnavailable
        plan = items[0].get("autoRenewingPlan")
        renewing = isinstance(plan, dict) and plan.get("autoRenewEnabled") is True
        acknowledged = data.get("acknowledgementState") == "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED"
        linked = data.get("linkedPurchaseToken")
        expires = expires.astimezone(timezone.utc)
        return {"state": state, "expires_at": expires,
                "auto_renewing": renewing, "linked_token": linked if isinstance(linked, str) else None,
                "acknowledged": acknowledged, "payment": self._payment(app, purchase_token, data, items[0])}

    def _payment(self, app, purchase_token, data, item):
        """Latest charged renewal: test purchases, free trials and zero-price phases are never revenue."""
        order_id = item.get("latestSuccessfulOrderId")
        if (not isinstance(order_id, str) or not 0 < len(order_id) <= 128 or "testPurchase" in data
                or "freeTrial" in (item.get("offerPhase") or {})):
            return None
        plan = item.get("autoRenewingPlan")
        price = plan.get("recurringPrice") if isinstance(plan, dict) else None
        if isinstance(price, dict) and not (price.get("units") not in (None, "0") or price.get("nanos")):
            return None
        package = quote(self.packages[app], safe="")
        try:
            order = self._call(urlrequest.Request(
                f"{PLAY_API}/{package}/orders/{quote(order_id, safe='')}",
                method="GET", headers={"Authorization": "Bearer " + self._access_token()}))
        except (PurchaseRejected, PurchaseRetired, PurchaseUnavailable):
            return None
        if (not isinstance(order, dict) or order.get("orderId") != order_id
                or order.get("purchaseToken") != purchase_token or order.get("state") != "PROCESSED"):
            return None
        total = order.get("total")
        if not isinstance(total, dict) or not ({"units", "nanos"} & total.keys()):
            return None
        units, nanos = total.get("units", "0"), total.get("nanos", 0)
        if (not isinstance(units, str) or not units.isascii() or not units.isdigit() or len(units) > 18
                or type(nanos) is not int or not 0 <= nanos < 1_000_000_000
                or (int(units) == 0 and nanos == 0)):
            return None
        history = order.get("orderHistory")
        event = history.get("processedEvent") if isinstance(history, dict) else None
        timestamp = event.get("eventTime") if isinstance(event, dict) else None
        if not isinstance(timestamp, str):
            return None
        try:
            paid_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            if paid_at.tzinfo is None:
                return None
            paid_at = paid_at.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            return None
        if paid_at > datetime.now(timezone.utc):
            return None
        return {"order_id": order_id, "paid_at": paid_at}

    @staticmethod
    def _call_voided(req):
        try:
            with urlrequest.urlopen(req, timeout=4) as response:  # noqa: S310 fixed https URL
                raw = response.read(VOIDED_MAX_RESPONSE_BYTES + 1)
            if len(raw) > VOIDED_MAX_RESPONSE_BYTES:
                raise PurchaseUnavailable
            data = json.loads(raw)
        except (urlerror.URLError, OSError, TimeoutError, ValueError, UnicodeDecodeError):
            raise PurchaseUnavailable from None
        if not isinstance(data, dict):
            raise PurchaseUnavailable
        return data

    def voided(self, app, since):
        """(kind, purchase token, order id) Google voided (refunds, chargebacks) since `since`."""
        package = quote(self.packages[app], safe="")
        found, page = [], None
        for kind in (0, 1):
            page = None
            for _ in range(VOIDED_MAX_PAGES):
                query = f"startTime={int(since.timestamp() * 1000)}&type={kind}&maxResults=1000"
                if page:
                    query += f"&token={quote(page, safe='')}"
                data = self._call_voided(urlrequest.Request(
                    f"{PLAY_API}/{package}/purchases/voidedpurchases?{query}",
                    headers={"Authorization": f"Bearer {self._access_token()}"}))
                purchases = data.get("voidedPurchases", [])
                if not isinstance(purchases, list):
                    raise PurchaseUnavailable
                for item in purchases:
                    if isinstance(item, dict) and isinstance(item.get("purchaseToken"), str):
                        found.append(("purchase" if kind == 0 else "subscription",
                                      item["purchaseToken"], item.get("orderId")))
                pagination = data.get("tokenPagination")
                if pagination is not None and not isinstance(pagination, dict):
                    raise PurchaseUnavailable
                page = pagination.get("nextPageToken") if isinstance(pagination, dict) else None
                if page is not None and not isinstance(page, str):
                    raise PurchaseUnavailable
                if not page:
                    break
            else:
                raise PurchaseUnavailable
        return found

    def acknowledge(self, app, purchase_token: str) -> None:
        url_token = quote(purchase_token, safe="")
        self._get(app, f"{url_token}:acknowledge", "POST", b"{}", legacy=True)


class SubscriptionService:
    def __init__(self, store, verifier, product_id):
        self.store, self.verifier, self.product_id = store, verifier, product_id
        self.product_ids = tuple(getattr(verifier, "product_ids", (product_id,)))

    def _package(self, app):
        return self.verifier.packages[app]

    def _view(self, app, account_id, row, now):
        play = getattr(self.verifier, "play", self.verifier)
        view = subscription_view(
            row, now, product_id=self.product_id if play is not None else None,
            package_name=self._package(app) if play is not None else None)
        if getattr(self.verifier, "apple", None) is not None:
            view["appAccountToken"] = apple_account_token(account_id)
        return view

    def _refresh(self, app, account_id):
        claim = self.store.claim_stale_token(app, account_id)
        if claim is None:
            return
        token, revision = claim
        try:
            info = self.verifier.fetch(app, token, account_id)
            self.store.apply_verification(app, account_id, token, info, revision)
        except PurchaseRejected:
            self.store.revoke(app, account_id, token, revision)
        except PurchaseUnavailable:
            pass  # keep the recorded state during Play outages; the recorded expiry still bounds access

    def reverify_funding(self, app, account_id):
        self._refresh(app, account_id)

    def process_voided(self, entitlements=None, now=None):
        """Voids refunded Google payments in the ledger and revokes refunded one-time purchases."""
        play = getattr(self.verifier, "play", self.verifier)
        if not callable(getattr(play, "voided", None)):
            return 0
        since = (now or datetime.now(timezone.utc)) - timedelta(days=VOIDED_LOOKBACK_DAYS)
        handled = 0
        for app in APPS:
            for kind, token, order_id in play.voided(app, since):
                if kind == "subscription":
                    if isinstance(order_id, str) and order_id:
                        self.store.void_payment(payment_ledger.subscription_key(token, order_id))
                elif entitlements is not None:
                    entitlements.revoke_voided(token)
                handled += 1
        return handled

    def _acknowledge(self, app, account_id):
        token = self.store.claim_acknowledgement(app, account_id)
        if token is None:
            return
        self._acknowledge_token(app, account_id, token)

    def _acknowledge_token(self, app, account_id, token):
        try:
            self.verifier.acknowledge(app, token)
        except PurchaseUnavailable:
            return
        except PurchaseRejected:
            revision = self.store.begin_verification(app, account_id)
            if revision is None:
                return
            try:
                info = self.verifier.fetch(app, token, account_id)
            except PurchaseUnavailable:
                return
            except PurchaseRejected:
                self.store.revoke(app, account_id, token, revision)
                return
            self.store.apply_verification(app, account_id, token, info, revision)
            return
        self.store.mark_acknowledged(app, account_id, token)

    def retry_due_acknowledgements(self):
        for _ in range(20):
            claim = self.store.claim_due_acknowledgement()
            if claim is None:
                break
            self._acknowledge_token(*claim)

    def status(self, app, account_id):
        self._refresh(app, account_id)
        self._acknowledge(app, account_id)
        row, now = self.store.row(app, account_id)
        return self._view(app, account_id, row, now)

    def redeem(self, app, account_id, purchase_token):
        revision = self.store.begin_verification(app, account_id)
        if revision is None:
            raise Conflict
        info = self.verifier.fetch(app, purchase_token, account_id)
        self.store.record(app, account_id, purchase_token, info, self.verifier.fetch, revision)
        self._acknowledge(app, account_id)
        row, now = self.store.row(app, account_id)
        return self._view(app, account_id, row, now)

    def is_extended(self, app, account_id):
        """True only for a verified, unexpired subscription; any error falls back to the free basic tier."""
        try:
            return self.status(app, account_id)["active"]
        except Exception:
            return False


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PurchaseBody(Strict):
    productId: StrictStr = Field(min_length=1, max_length=128)
    purchaseToken: StrictStr = Field(min_length=16, max_length=2048)


def _fail(status, code, message):
    return JSONResponse(
        status_code=status, headers=HEADERS,
        content={"error": {"code": code, "message": message, "requestId": str(uuid4())}})


def install(application: FastAPI, *, service: SubscriptionService, authenticate_principal):
    from device_security import SlidingWindowLimiter
    read_limit = SlidingWindowLimiter(120, 60)
    write_limit = SlidingWindowLimiter(10, 3600)
    router = APIRouter()

    async def account(request: Request):
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token or len(token) > 16_384:
            return None, None, _fail(401, "UNAUTHENTICATED", "Authentication failed.")
        try:
            principal, area = await run_in_threadpool(authenticate_principal, token)
        except (InvalidAccessToken, AppAreaMismatch):
            return None, None, _fail(401, "UNAUTHENTICATED", "Authentication failed.")
        except AuthenticationUnavailable:
            return None, None, _fail(503, "SERVICE_UNAVAILABLE", "Service is temporarily unavailable.")
        if area not in APPS:
            return None, None, _fail(403, "FORBIDDEN", "Operation is not permitted.")
        return principal, area, None

    async def guarded(request, limiter, work):
        principal, area, failure = await account(request)
        if failure is not None:
            return failure
        if not limiter.allow((area, principal)):
            return _fail(429, "RATE_LIMITED", "Too many requests.")
        try:
            body = await run_in_threadpool(work, area, principal)
        except Conflict:
            return _fail(409, "CONFLICT", "Operation conflicts with current state.")
        except PurchaseRejected:
            return _fail(402, "PURCHASE_NOT_VERIFIED", "The purchase could not be verified.")
        except Exception:
            return _fail(503, "SERVICE_UNAVAILABLE", "Service is temporarily unavailable.")
        return JSONResponse(body, headers=HEADERS)

    @router.get("/v1/subscriptions/ai")
    async def get_status(request: Request):
        return await guarded(request, read_limit, service.status)

    @router.post("/v1/subscriptions/ai/purchase")
    async def purchase(request: Request):
        try:
            body = PurchaseBody.model_validate_json(await request.body())
        except ValidationError:
            return _fail(400, "VALIDATION_FAILED", "Request validation failed.")
        if body.productId not in service.product_ids:
            return _fail(400, "VALIDATION_FAILED", "Request validation failed.")
        return await guarded(
            request, write_limit,
            lambda area, principal: service.redeem(area, principal, body.purchaseToken))

    @application.middleware("http")
    async def body_guard(request, call_next):
        if request.url.path.startswith("/v1/subscriptions"):
            length = request.headers.get("content-length", "0")
            if (request.headers.get("transfer-encoding") or not length.isascii()
                    or not length.isdigit() or len(length) > 8):
                return _fail(400, "VALIDATION_FAILED", "Request validation failed.")
            if int(length) > MAX_BODY:
                return _fail(413, "PAYLOAD_TOO_LARGE", "Request body is too large.")
            if (int(length) and request.headers.get("content-type", "")
                    .split(";")[0].strip().lower() != "application/json"):
                return _fail(400, "VALIDATION_FAILED", "Request validation failed.")
        return await call_next(request)

    application.add_middleware(device_api.BodyDeadline, paths=("/v1/subscriptions",))
    application.include_router(router)
    application.state.subscription_store = service.store
    application.state.subscription_service = service

    async def retry_acknowledgements():
        while True:
            try:
                await asyncio.to_thread(service.retry_due_acknowledgements)
            except Exception:
                try:
                    sys.stderr.write('{"event":"ai_subscription_acknowledgement_retry_failed"}\n')
                except (OSError, ValueError):
                    pass
            await asyncio.sleep(PLAY_RETRY_SECONDS)

    async def reverify_funding():
        cursor = None
        while True:
            try:
                accounts = await asyncio.to_thread(
                    service.store.stale_funding_accounts, cursor, FUNDING_REVERIFY_BATCH_SIZE)
                if not accounts:
                    cursor = None
                    await asyncio.sleep(FUNDING_REVERIFY_INTERVAL_SECONDS)
                    continue
                for app, account_id in accounts:
                    cursor = (app, account_id)
                    try:
                        await asyncio.to_thread(service.reverify_funding, app, account_id)
                    except Exception:
                        pass
            except asyncio.CancelledError:
                raise
            except Exception:
                cursor = None
                try:
                    sys.stderr.write('{"event":"ai_subscription_funding_reverification_failed"}\n')
                except (OSError, ValueError):
                    pass
                await asyncio.sleep(FUNDING_REVERIFY_INTERVAL_SECONDS)

    async def poll_voided():
        while True:
            try:
                await asyncio.to_thread(
                    service.process_voided, getattr(application.state, "entitlement_store", None))
            except asyncio.CancelledError:
                raise
            except Exception:
                try:
                    sys.stderr.write('{"event":"ai_subscription_voided_poll_failed"}\n')
                except (OSError, ValueError):
                    pass
            await asyncio.sleep(VOIDED_POLL_SECONDS)

    @application.on_event("startup")
    async def start_acknowledgement_retries():
        if getattr(getattr(service, "verifier", None), "play", True) is not None:
            application.state.subscription_voided_task = asyncio.create_task(poll_voided())
        application.state.subscription_retry_task = asyncio.create_task(retry_acknowledgements())
        if callable(getattr(service.store, "stale_funding_accounts", None)):
            application.state.subscription_funding_task = asyncio.create_task(reverify_funding())

    @application.on_event("shutdown")
    async def stop_acknowledgement_retries():
        task = application.state.subscription_retry_task
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        voided_task = getattr(application.state, "subscription_voided_task", None)
        if voided_task is not None:
            voided_task.cancel()
            await asyncio.gather(voided_task, return_exceptions=True)
        funding_task = getattr(application.state, "subscription_funding_task", None)
        if funding_task is not None:
            funding_task.cancel()
            await asyncio.gather(funding_task, return_exceptions=True)


def service_from_environment(env=None, connect=None):
    """Build the subscription service from operator configuration, or None when it is not (fully) configured."""
    env = os.environ if env is None else env
    if env.get("AI_SUBSCRIPTIONS_ENABLED") != "1":
        return None
    try:
        import apple_billing
        play = apple = None
        product_id = env.get("PLAY_AI_SUBSCRIPTION_PRODUCT_ID", "").strip()
        packages = {
            "niknolig": env.get("PLAY_PACKAGE_NAME_NIKNOLIG", DEFAULT_PACKAGES["niknolig"]).strip(),
            "niknolig-defense": env.get("PLAY_PACKAGE_NAME", DEFAULT_PACKAGES["niknolig-defense"]).strip(),
        }
        if product_id:
            with open(env["PLAY_SERVICE_ACCOUNT_FILE"], encoding="utf-8") as handle:
                account_json = json.load(handle)
            play = PlaySubscriptionVerifier(account_json, packages, product_id)
        client = apple_billing.client_from_environment(env)
        if client is not None:
            generic = env.get("APPLE_AI_SUBSCRIPTION_PRODUCT_ID", "").strip()
            apple = apple_billing.AppleSubscriptionVerifier(client, {
                "niknolig": (env.get("APPLE_AI_SUBSCRIPTION_PRODUCT_ID_NIKNOLIG") or generic).strip(),
                "niknolig-defense": (env.get("APPLE_AI_SUBSCRIPTION_PRODUCT_ID_DEFENSE") or generic).strip()})
            if play is None:
                product_id = apple.product_id
        if play is None and apple is None:
            raise ValueError("no store configured")
        verifier = apple_billing.MultiStoreVerifier(play, apple)
        if play is None:
            verifier.packages = dict(client.bundles)
        if connect is None:
            import chat_api
            connect = chat_api.connect_from_environment(env)
    except (KeyError, ValueError, TypeError, OSError, RecursionError):
        try:
            sys.stderr.write('{"event":"ai_subscriptions_disabled_invalid_configuration"}\n')
        except (OSError, ValueError):
            pass
        return None
    return SubscriptionService(SubscriptionStore(connect), verifier, product_id)


def install_from_environment(application: FastAPI, environ=None, service=None):
    env = os.environ if environ is None else environ
    service = service if service is not None else service_from_environment(env)
    if service is None:
        return False
    from authentication import AuthenticationConfigurationError
    try:
        authenticate = device_api.principal_authenticator_from_env(env)
    except (KeyError, ValueError, OSError, AuthenticationConfigurationError):
        return False
    install(application, service=service, authenticate_principal=authenticate)
    return True
