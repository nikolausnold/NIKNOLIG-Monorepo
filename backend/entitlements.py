"""Defense entitlements: server-side five-day trial, separate 48 h hardship access, one-time Play purchase.

Fail closed: routes exist only with complete operator configuration. The trial can
be started once per authenticated Defense account; a purchase is accepted only
after Google Play confirms it for this package, product and account.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib import error as urlerror
from urllib import request as urlrequest
from urllib.parse import quote
from uuid import uuid4

import jwt
from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictStr
from starlette.concurrency import run_in_threadpool

import device_api
import payment_ledger
from authentication import AppAreaMismatch, AuthenticationUnavailable, InvalidAccessToken

HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
DEFENSE_AREA = "niknolig-defense"
DEFAULT_PACKAGE = "com.niknolig.defense"
MAX_BODY = 4096
TRIAL_SECONDS = 5 * 24 * 3600
HARDSHIP_SECONDS = 48 * 3600
REVERIFY_SECONDS = 6 * 3600
FUNDING_REVERIFY_INTERVAL_SECONDS = 1800
FUNDING_REVERIFY_BATCH_SIZE = 100
PLAY_SCOPE = "https://www.googleapis.com/auth/androidpublisher"
TOKEN_URI = "https://oauth2.googleapis.com/token"
PLAY_API = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications"


class PurchaseUnavailable(Exception):
    pass


class PurchaseRejected(Exception):
    pass


class PurchaseRetired(PurchaseRejected):
    pass


class Conflict(Exception):
    pass


@dataclass(frozen=True)
class VerifiedPurchase:
    purchased_at: datetime
    revenue_eligible: bool


def account_hash(account_id: str) -> str:
    """Opaque account tag the app sets as the billing obfuscated account id."""
    return hashlib.sha256(account_id.encode("utf-8")).hexdigest()


def apple_account_token(account_id: str) -> str:
    from apple_billing import app_account_token
    return app_account_token(account_id)


def token_hash(purchase_token: str) -> bytes:
    return hashlib.sha256(purchase_token.encode("utf-8")).digest()


def entitlement_status(row, now):
    """Pure state machine; `now` and the row times come from the database clock."""
    base = {"priceEuro": "4.99", "trialDays": 5}
    if row is not None and row["purchased_at"] is not None:
        if row.get("revoked_at") is None:
            return {"state": "purchased", **base}
        base["purchaseRevoked"] = True
    if row is None or row["trial_started_at"] is None:
        return {"state": "trial_available", **base}
    remaining = int((row["trial_ends_at"] - now).total_seconds())
    if remaining > 0:
        return {"state": "trial", **base, "trialEndsAt": row["trial_ends_at"].isoformat(),
                "remainingSeconds": min(remaining, TRIAL_SECONDS)}
    # The hardship window is separate from the trial and can be used once per account.
    base["hardshipHours"] = 48
    hardship_ends = row.get("hardship_ends_at")
    if hardship_ends is None:
        return {"state": "expired", **base, "trialEndsAt": row["trial_ends_at"].isoformat(),
                "remainingSeconds": 0, "hardshipAvailable": True}
    hardship_remaining = int((hardship_ends - now).total_seconds())
    if hardship_remaining > 0:
        return {"state": "hardship", **base, "trialEndsAt": row["trial_ends_at"].isoformat(),
                "hardshipEndsAt": hardship_ends.isoformat(),
                "remainingSeconds": min(hardship_remaining, HARDSHIP_SECONDS)}
    return {"state": "expired", **base, "trialEndsAt": row["trial_ends_at"].isoformat(),
            "remainingSeconds": 0, "hardshipAvailable": False,
            "hardshipEndsAt": hardship_ends.isoformat()}


class EntitlementStore:
    def __init__(self, connect):
        self._connect = connect

    def _read(self, connection, account_id):
        row = connection.execute(
            "SELECT trial_started_at, trial_ends_at, purchased_at, revoked_at, now() "
            "FROM defense_entitlements WHERE account_id = %s", (account_id,)).fetchone()
        if row is None:
            return None, connection.execute("SELECT now()").fetchone()[0]
        return ({"trial_started_at": row[0], "trial_ends_at": row[1],
                 "purchased_at": row[2], "revoked_at": row[3],
                 "hardship_ends_at": self._hardship_ends(connection, account_id)}, row[4])

    @staticmethod
    def _hardship_ends(connection, account_id):
        import psycopg
        try:
            with connection.transaction():  # savepoint: an older schema without 005 must not abort the read
                row = connection.execute(
                    "SELECT ends_at FROM defense_hardship_access WHERE account_id = %s",
                    (account_id,)).fetchone()
        except psycopg.errors.UndefinedTable:
            return None
        return row[0] if row else None

    def ping(self, lease=None):
        with self._connect() as connection:
            if lease is not None:
                lease.attach(connection)
            import migrate
            migrate.check_entitlements_ready(connection)
            connection.execute("SELECT 1 FROM defense_entitlements LIMIT 0")

    async def ping_bounded(self):
        """Readiness ping whose connection is closed when the caller times out or is cancelled."""
        from device_store import _ConnectionLease
        lease = _ConnectionLease()
        task = asyncio.ensure_future(run_in_threadpool(self.ping, lease))
        try:
            await asyncio.shield(task)
        except BaseException:
            lease.close()
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            raise

    def status(self, account_id):
        with self._connect() as connection:
            row, now = self._read(connection, account_id)
            return entitlement_status(row, now)

    def reverification_token(self, account_id):
        """Raw token of an active purchase whose last Play check is stale, else None."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT purchase_token FROM defense_entitlements WHERE account_id = %s "
                "AND purchased_at IS NOT NULL AND revoked_at IS NULL "
                "AND purchase_verified_at < now() - make_interval(secs => %s)",
                (account_id, REVERIFY_SECONDS)).fetchone()
        return row[0] if row else None

    def stale_funding_accounts(self, after=None, limit=FUNDING_REVERIFY_BATCH_SIZE):
        query = (
            "SELECT account_id FROM defense_entitlements "
            "WHERE purchased_at IS NOT NULL AND revoked_at IS NULL "
            "AND purchase_verified_at < now() - make_interval(secs => %s) "
        )
        params = [REVERIFY_SECONDS]
        if after is not None:
            query += "AND account_id > %s "
            params.append(after)
        query += "ORDER BY account_id LIMIT %s"
        params.append(limit)
        with self._connect() as connection:
            return [row[0] for row in connection.execute(query, params).fetchall()]

    def mark_verified(self, account_id, purchase_token, purchase):
        with self._connect() as connection:
            with connection.transaction():
                cursor = connection.execute(
                    "UPDATE defense_entitlements SET purchased_at = %s, purchase_verified_at = now() "
                    "WHERE account_id = %s AND purchase_token_hash = %s AND revoked_at IS NULL",
                    (purchase.purchased_at, account_id, token_hash(purchase_token)))
                if cursor.rowcount == 1:
                    self._update_payment(connection, purchase_token, purchase, reopen=True)

    @staticmethod
    def _update_payment(connection, purchase_token, purchase, reopen=False):
        if purchase.revenue_eligible is True:
            payment_ledger.record(
                connection, kind="purchase", purchase_token=purchase_token, paid_at=purchase.purchased_at,
                event_key=payment_ledger.purchase_key(purchase_token), reopen=reopen)
        else:
            payment_ledger.void_token(connection, purchase_token)

    def revoke(self, account_id, purchase_token):
        with self._connect() as connection:
            with connection.transaction():
                connection.execute(
                    "UPDATE defense_entitlements SET revoked_at = now() "
                    "WHERE account_id = %s AND purchase_token_hash = %s "
                    "AND purchased_at IS NOT NULL AND revoked_at IS NULL",
                    (account_id, token_hash(purchase_token)))
                payment_ledger.void_token(connection, purchase_token)

    def revoke_voided(self, purchase_token):
        """Store-reported refund: revokes the purchase of whichever account holds the token."""
        with self._connect() as connection:
            with connection.transaction():
                connection.execute(
                    "UPDATE defense_entitlements SET revoked_at = now() "
                    "WHERE purchase_token_hash = %s AND purchased_at IS NOT NULL AND revoked_at IS NULL",
                    (token_hash(purchase_token),))
                payment_ledger.void_token(connection, purchase_token)

    def start_trial(self, account_id):
        with self._connect() as connection:
            with connection.transaction():
                connection.execute(
                    "INSERT INTO defense_entitlements "
                    "(account_id, trial_started_at, trial_ends_at) "
                    "VALUES (%s, now(), now() + interval '5 days') "
                    "ON CONFLICT (account_id) DO UPDATE SET "
                    "trial_started_at = now(), trial_ends_at = now() + interval '5 days' "
                    "WHERE defense_entitlements.trial_started_at IS NULL", (account_id,))
                row, now = self._read(connection, account_id)
            return entitlement_status(row, now)

    def start_hardship(self, account_id):
        """Single-use 48 h window; only after the trial has ended and without a purchase."""
        import psycopg
        try:
            with self._connect() as connection:
                with connection.transaction():
                    row, now = self._read(connection, account_id)
                    status = entitlement_status(row, now)
                    if status["state"] == "hardship":
                        return status
                    if not status.get("hardshipAvailable"):
                        raise Conflict
                    connection.execute(
                        "INSERT INTO defense_hardship_access (account_id, started_at, ends_at) "
                        "VALUES (%s, now(), now() + interval '48 hours') ON CONFLICT DO NOTHING",
                        (account_id,))
                    row, now = self._read(connection, account_id)
                return entitlement_status(row, now)
        except psycopg.errors.UndefinedTable:
            raise PurchaseUnavailable from None

    def record_purchase(self, account_id, purchase_token, purchase):
        import psycopg
        digest = token_hash(purchase_token)
        try:
            with self._connect() as connection:
                with connection.transaction():
                    result = connection.execute(
                        "INSERT INTO defense_entitlements (account_id, purchase_token_hash, "
                        "purchase_token, purchased_at, purchase_verified_at) "
                        "VALUES (%s, %s, %s, %s, now()) "
                        "ON CONFLICT (account_id) DO UPDATE SET "
                        "purchase_token_hash = EXCLUDED.purchase_token_hash, "
                        "purchase_token = EXCLUDED.purchase_token, "
                        "purchased_at = EXCLUDED.purchased_at, "
                        "purchase_verified_at = now(), revoked_at = NULL "
                        "WHERE defense_entitlements.purchased_at IS NULL "
                        "OR defense_entitlements.revoked_at IS NOT NULL "
                        "OR defense_entitlements.purchase_token_hash = EXCLUDED.purchase_token_hash",
                        (account_id, digest, purchase_token, purchase.purchased_at))
                    if result.rowcount == 0:
                        raise Conflict
                    self._update_payment(connection, purchase_token, purchase, reopen=True)
                    row, now = self._read(connection, account_id)
                return entitlement_status(row, now)
        except psycopg.errors.UniqueViolation:
            raise Conflict from None


class PlayPurchaseVerifier:
    """Verifies and acknowledges one-time products via the Google Play Developer API."""

    def __init__(self, service_account: dict, package_name: str, product_id: str):
        for key in ("client_email", "private_key"):
            if not isinstance(service_account, dict) or not isinstance(service_account.get(key), str) or not service_account[key]:
                raise ValueError("Incomplete Play service account")
        if not package_name or not product_id:
            raise ValueError("Play package and product are required")
        self._email = service_account["client_email"]
        self._key = service_account["private_key"]
        self.package_name = package_name
        self.product_id = product_id
        self._lock = threading.Lock()
        self._access = None
        self._expires = 0.0

    def _access_token(self):
        with self._lock:
            if self._access and time.time() < self._expires - 60:
                return self._access
            now = int(time.time())
            assertion = jwt.encode(
                {"iss": self._email, "scope": PLAY_SCOPE, "aud": TOKEN_URI,
                 "iat": now, "exp": now + 3600}, self._key, algorithm="RS256")
            body = ("grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer"
                    f"&assertion={assertion}").encode()
            payload = self._call(urlrequest.Request(
                TOKEN_URI, data=body, method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded"}), oauth=True)
            try:
                access = payload["access_token"]
                expires = int(payload.get("expires_in", 300))
            except (KeyError, TypeError, ValueError, AttributeError):
                raise PurchaseUnavailable from None
            if not isinstance(access, str) or not access:
                raise PurchaseUnavailable
            self._access = access
            self._expires = time.time() + expires
            return self._access

    @staticmethod
    def _call(req, oauth=False):
        try:
            with urlrequest.urlopen(req, timeout=4) as response:  # noqa: S310 fixed https URLs
                raw = response.read(65536)
        except urlerror.HTTPError as exc:
            # Token-endpoint failures (e.g. invalid_grant) say nothing about the purchase.
            if not oauth and exc.code == 410:
                raise PurchaseRetired from None
            if not oauth and exc.code in (400, 404):
                raise PurchaseRejected from None
            raise PurchaseUnavailable from None
        except (urlerror.URLError, OSError, TimeoutError):
            raise PurchaseUnavailable from None
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            raise PurchaseUnavailable from None

    def _request(self, suffix, method="GET", body=None):
        url = (f"{PLAY_API}/{quote(self.package_name, safe='')}/purchases/products/"
               f"{quote(self.product_id, safe='')}/tokens/{suffix}")
        return urlrequest.Request(
            url, method=method, data=body,
            headers={"Authorization": f"Bearer {self._access_token()}",
                     "Content-Type": "application/json"})

    def verify(self, purchase_token: str, account_id: str, acknowledge: bool = True) -> VerifiedPurchase:
        """Return verified purchase details; reject revoked, pending or foreign purchases."""
        url_token = quote(purchase_token, safe="")
        data = self._call(self._request(url_token))
        if (data.get("purchaseState") != 0 or data.get("refundableQuantity") == 0
                or data.get("obfuscatedExternalAccountId") != account_hash(account_id)):
            raise PurchaseRejected
        purchase_time = data.get("purchaseTimeMillis")
        if isinstance(purchase_time, str) and purchase_time.isascii() and purchase_time.isdigit():
            purchase_time = int(purchase_time)
        if type(purchase_time) is not int or purchase_time <= 0:
            raise PurchaseUnavailable
        try:
            purchased_at = datetime.fromtimestamp(purchase_time / 1000, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            raise PurchaseUnavailable from None
        if acknowledge and data.get("acknowledgementState") != 1:
            self._call(self._request(f"{url_token}:acknowledge", "POST", b"{}"))
        return VerifiedPurchase(purchased_at, revenue_eligible="purchaseType" not in data)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PurchaseBody(Strict):
    productId: StrictStr = Field(min_length=1, max_length=128)
    purchaseToken: StrictStr = Field(min_length=16, max_length=2048)


def _fail(status, code, message):
    return JSONResponse(
        status_code=status, headers=HEADERS,
        content={"error": {"code": code, "message": message, "requestId": str(uuid4())}})


def install(application: FastAPI, *, store, authenticate_principal, verifier=None,
            product_id=None):
    from device_security import SlidingWindowLimiter
    read_limit = SlidingWindowLimiter(120, 60)
    write_limit = SlidingWindowLimiter(10, 3600)
    router = APIRouter()

    @application.exception_handler(RequestValidationError)
    async def invalid_request(request, exception):
        return _fail(400, "VALIDATION_FAILED", "Request validation failed.")

    async def account(request: Request):
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token or len(token) > 16_384:
            return None, _fail(401, "UNAUTHENTICATED", "Authentication failed.")
        try:
            principal, area = await run_in_threadpool(authenticate_principal, token)
        except (InvalidAccessToken, AppAreaMismatch):
            return None, _fail(401, "UNAUTHENTICATED", "Authentication failed.")
        except AuthenticationUnavailable:
            return None, _fail(503, "SERVICE_UNAVAILABLE", "Service is temporarily unavailable.")
        if area != DEFENSE_AREA:
            return None, _fail(403, "FORBIDDEN", "Operation is not permitted.")
        return principal, None

    def reverify_funding(account_id):
        if verifier is None:
            return
        token = store.reverification_token(account_id)
        if token is not None:
            try:
                purchase = verifier.verify(token, account_id, acknowledge=False)
                store.mark_verified(account_id, token, purchase)
            except PurchaseRejected:
                store.revoke(account_id, token)
            except PurchaseUnavailable:
                pass

    async def guarded(request, limiter, work):
        principal, failure = await account(request)
        if failure is not None:
            return failure
        if not limiter.allow(principal):
            return _fail(429, "RATE_LIMITED", "Too many requests.")
        try:
            body = await run_in_threadpool(work, principal)
        except Conflict:
            return _fail(409, "CONFLICT", "Operation conflicts with current state.")
        except PurchaseRejected:
            return _fail(402, "PURCHASE_NOT_VERIFIED", "The purchase could not be verified.")
        except (PurchaseUnavailable, OSError, TimeoutError):
            return _fail(503, "SERVICE_UNAVAILABLE", "Service is temporarily unavailable.")
        except Exception:
            return _fail(503, "SERVICE_UNAVAILABLE", "Service is temporarily unavailable.")
        return JSONResponse(body, headers=HEADERS)

    @router.get("/v1/entitlements/defense")
    async def get_status(request: Request):
        def work(principal):
            reverify_funding(principal)
            status = store.status(principal)
            if getattr(verifier, "apple", None) is not None:
                status["appAccountToken"] = apple_account_token(principal)
            return status

        return await guarded(request, read_limit, work)

    @router.post("/v1/entitlements/defense/trial")
    async def start_trial(request: Request):
        return await guarded(request, write_limit, store.start_trial)

    @router.post("/v1/entitlements/defense/hardship")
    async def start_hardship(request: Request):
        return await guarded(request, write_limit, store.start_hardship)

    @router.post("/v1/entitlements/defense/purchase")
    async def purchase(body: PurchaseBody, request: Request):
        accepted = (product_id,) if isinstance(product_id, str) else tuple(product_id or ())
        if verifier is None or body.productId not in accepted:
            if verifier is None:
                return _fail(503, "SERVICE_UNAVAILABLE", "Purchases are not available.")
            return _fail(400, "VALIDATION_FAILED", "Request validation failed.")

        def work(principal):
            verified = verifier.verify(body.purchaseToken, principal)
            return store.record_purchase(principal, body.purchaseToken, verified)

        return await guarded(request, write_limit, work)

    @application.middleware("http")
    async def body_guard(request, call_next):
        if request.url.path.startswith("/v1/entitlements"):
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

    application.add_middleware(device_api.BodyDeadline, paths=("/v1/entitlements",))
    application.include_router(router)
    application.state.entitlement_store = store

    async def reverify_funding_periodically():
        cursor = None
        while True:
            try:
                accounts = await asyncio.to_thread(
                    store.stale_funding_accounts, cursor, FUNDING_REVERIFY_BATCH_SIZE)
                if not accounts:
                    cursor = None
                    await asyncio.sleep(FUNDING_REVERIFY_INTERVAL_SECONDS)
                    continue
                for account_id in accounts:
                    cursor = account_id
                    try:
                        await asyncio.to_thread(reverify_funding, account_id)
                    except Exception:
                        pass
            except asyncio.CancelledError:
                raise
            except Exception:
                cursor = None
                try:
                    sys.stderr.write('{"event":"defense_funding_reverification_failed"}\n')
                except (OSError, ValueError):
                    pass
                await asyncio.sleep(FUNDING_REVERIFY_INTERVAL_SECONDS)

    @application.on_event("startup")
    async def start_funding_reverification():
        if (verifier is not None
                and callable(getattr(store, "stale_funding_accounts", None))):
            application.state.entitlement_funding_task = asyncio.create_task(
                reverify_funding_periodically())

    @application.on_event("shutdown")
    async def stop_funding_reverification():
        task = getattr(application.state, "entitlement_funding_task", None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def install_from_environment(application: FastAPI, environ=None):
    """Enable the entitlement API only with complete, valid operator configuration."""
    env = os.environ if environ is None else environ
    if env.get("ENTITLEMENTS_ENABLED") != "1":
        return False
    import database
    import psycopg
    from authentication import AuthenticationConfigurationError
    from device_api import principal_authenticator_from_env

    try:
        password_file = env["DEVICE_API_DB_PASSWORD_FILE"]
        database.read_secret(password_file)
        authenticate = principal_authenticator_from_env(env)
        host, dbname, user = env["PGHOST"], env["PGDATABASE"], env["DEVICE_API_DB_USER"]
        port = int(env.get("PGPORT") or 5432)
        if not 1 <= port <= 65535:
            raise ValueError("invalid PGPORT")
        verifier = product_id = None
        play = apple = None
        if env.get("PLAY_PURCHASES_ENABLED") == "1":
            account_file = env["PLAY_SERVICE_ACCOUNT_FILE"]
            product_id = env["PLAY_PRODUCT_ID"].strip()
            with open(account_file, encoding="utf-8") as handle:
                account_json = json.load(handle)
            play = PlayPurchaseVerifier(
                account_json,
                env.get("PLAY_PACKAGE_NAME", DEFAULT_PACKAGE).strip(), product_id)
        import apple_billing
        client = apple_billing.client_from_environment(env)
        if client is not None:
            apple = apple_billing.ApplePurchaseVerifier(client, env["APPLE_DEFENSE_PRODUCT_ID"].strip())
        if play is not None or apple is not None:
            verifier = apple_billing.MultiStoreVerifier(play, apple)
            product_id = verifier.product_ids
    except (KeyError, ValueError, TypeError, OSError, RecursionError,
            AuthenticationConfigurationError):
        try:
            sys.stderr.write('{"event":"entitlements_disabled_invalid_configuration"}\n')
        except (OSError, ValueError):
            pass
        return False

    def connect():
        return psycopg.connect(
            host=host, port=port, dbname=dbname, user=user,
            password=database.read_secret(password_file), connect_timeout=3,
            options="-c statement_timeout=3000 -c lock_timeout=2000")

    install(application, store=EntitlementStore(connect),
            authenticate_principal=authenticate, verifier=verifier, product_id=product_id)
    return True
