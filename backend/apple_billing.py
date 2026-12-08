"""Apple App Store Server API verification (StoreKit 2) for the one-time Defense purchase and the AI subscription.

Fail closed: a transaction is accepted only when Apple returns it for this app's bundle id, the configured
product, the configured environment and the authenticated account (appAccountToken). Every signed payload
is checked against a pinned Apple root certificate before it is trusted. Refunds (revocationDate), expired,
revoked and foreign transactions are rejected; Apple or network outages raise PurchaseUnavailable and never
grant new access.

Tokens handled by the services carry the prefix "apple:" so that Google Play and Apple purchases share one
unique-token namespace, which also prevents the same account from being billed on both stores at once.
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
from datetime import datetime, timezone
from urllib import error as urlerror
from urllib import request as urlrequest
from urllib.parse import quote
from uuid import UUID, uuid5, NAMESPACE_URL

import jwt
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ec

from entitlements import PurchaseRejected, PurchaseUnavailable

PREFIX = "apple:"
BASE_URLS = {"Production": "https://api.storekit.itunes.apple.com",
             "Sandbox": "https://api.storekit-sandbox.itunes.apple.com"}
LEAF_OID = x509.ObjectIdentifier("1.2.840.113635.100.6.11.1")
INTERMEDIATE_OID = x509.ObjectIdentifier("1.2.840.113635.100.6.2.1")
_ID = re.compile(r"[0-9]{1,32}")
# App Store Server API subscription status codes.
STATUS_STATES = {1: "active", 3: "on_hold", 4: "grace", 2: "expired"}
MANAGE_URL = "https://apps.apple.com/account/subscriptions"


def is_apple_token(token: str) -> bool:
    return isinstance(token, str) and token.startswith(PREFIX)


def transaction_id(token: str) -> str:
    value = token[len(PREFIX):] if is_apple_token(token) else ""
    if not _ID.fullmatch(value):
        raise PurchaseRejected
    return value


def app_account_token(account_id: str) -> str:
    """Stable per-account UUID the app sets as StoreKit appAccountToken; binds a transaction to the account."""
    return str(uuid5(NAMESPACE_URL, f"niknolig:apple-account:{account_id}"))


def _check_signature(child: x509.Certificate, parent: x509.Certificate) -> None:
    try:
        parent.public_key().verify(child.signature, child.tbs_certificate_bytes, ec.ECDSA(child.signature_hash_algorithm))
    except (InvalidSignature, TypeError, ValueError):
        raise PurchaseUnavailable from None


class SignedPayloadVerifier:
    """Verifies App Store JWS payloads (x5c chain pinned to the Apple root, ES256 signature)."""

    def __init__(self, root_pem: bytes):
        self._root = x509.load_pem_x509_certificate(root_pem)

    def decode(self, signed: str, *, now: datetime | None = None) -> dict:
        try:
            header = jwt.get_unverified_header(signed)
            chain = [x509.load_der_x509_certificate(base64.b64decode(item, validate=True))
                     for item in header["x5c"]]
        except (jwt.PyJWTError, KeyError, ValueError, TypeError):
            raise PurchaseUnavailable from None
        if header.get("alg") != "ES256" or len(chain) < 2:
            raise PurchaseUnavailable
        now = now or datetime.now(timezone.utc)
        for index, cert in enumerate(chain):
            if not cert.not_valid_before_utc <= now <= cert.not_valid_after_utc:
                raise PurchaseUnavailable
            if index + 1 < len(chain):
                _check_signature(cert, chain[index + 1])
        _check_signature(chain[-1], self._root)
        try:
            chain[0].extensions.get_extension_for_oid(LEAF_OID)
            chain[1].extensions.get_extension_for_oid(INTERMEDIATE_OID)
        except x509.ExtensionNotFound:
            raise PurchaseUnavailable from None
        try:
            return jwt.decode(signed, chain[0].public_key(), algorithms=["ES256"],
                              options={"verify_aud": False, "verify_exp": False, "verify_iat": False})
        except jwt.PyJWTError:
            raise PurchaseUnavailable from None


class AppleClient:
    """Minimal App Store Server API client (transactions and subscription status)."""

    def __init__(self, *, issuer_id, key_id, private_key, bundles: dict, environment, verifier,
                 opener=None):
        if environment not in BASE_URLS:
            raise ValueError("invalid Apple environment")
        if not issuer_id or not key_id or not private_key or not bundles or not all(bundles.values()):
            raise ValueError("incomplete Apple configuration")
        self.issuer_id, self.key_id, self._key = issuer_id, key_id, private_key
        self.bundles, self.environment, self.verifier = dict(bundles), environment, verifier
        self._base = BASE_URLS[environment]
        self._opener = opener or self._urlopen
        self._lock = threading.Lock()
        self._jwt = None
        self._jwt_expires = 0.0

    @staticmethod
    def _urlopen(req):
        with urlrequest.urlopen(req, timeout=4) as response:  # noqa: S310 fixed https base URLs
            return response.read(262144)

    def _bearer(self, bundle):
        with self._lock:
            now = int(time.time())
            return jwt.encode(
                {"iss": self.issuer_id, "iat": now, "exp": now + 1200, "aud": "appstoreconnect-v1", "bid": bundle},
                self._key, algorithm="ES256", headers={"kid": self.key_id})

    def _get(self, app, path):
        bundle = self.bundles[app]
        req = urlrequest.Request(f"{self._base}{path}", headers={"Authorization": f"Bearer {self._bearer(bundle)}"})
        try:
            raw = self._opener(req)
        except urlerror.HTTPError as exc:
            if exc.code in (400, 404):
                raise PurchaseRejected from None
            raise PurchaseUnavailable from None
        except (urlerror.URLError, OSError, TimeoutError):
            raise PurchaseUnavailable from None
        try:
            data = json.loads(raw)
        except ValueError:
            raise PurchaseUnavailable from None
        if not isinstance(data, dict):
            raise PurchaseUnavailable
        return data

    def _transaction(self, app, signed):
        info = self.verifier.decode(signed)
        if info.get("bundleId") != self.bundles[app] or info.get("environment") != self.environment:
            raise PurchaseRejected
        return info

    def transaction(self, app, txid):
        data = self._get(app, f"/inApps/v1/transactions/{quote(txid, safe='')}")
        signed = data.get("signedTransactionInfo")
        if not isinstance(signed, str):
            raise PurchaseUnavailable
        return self._transaction(app, signed)

    def subscription(self, app, txid):
        """(transaction, renewal info, status code) of the subscription group's last transaction."""
        data = self._get(app, f"/inApps/v1/subscriptions/{quote(txid, safe='')}")
        for group in data.get("data") or []:
            for item in group.get("lastTransactions") or []:
                signed = item.get("signedTransactionInfo")
                if not isinstance(signed, str):
                    continue
                info = self._transaction(app, signed)
                renewal = item.get("signedRenewalInfo")
                return info, (self.verifier.decode(renewal) if isinstance(renewal, str) else {}), item.get("status")
        raise PurchaseRejected


def _millis(value):
    if type(value) is not int or value <= 0:
        raise PurchaseUnavailable
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc)


class ApplePurchaseVerifier:
    """One-time Defense purchase (non-consumable) verified with the App Store Server API."""

    def __init__(self, client: AppleClient, product_id: str):
        self.client, self.product_id = client, product_id
        self.product_ids = (product_id,)

    def verify(self, purchase_token, account_id, acknowledge=True):
        info = self.client.transaction("niknolig-defense", transaction_id(purchase_token))
        if (info.get("productId") != self.product_id or info.get("type") != "Non-Consumable"
                or info.get("revocationDate") is not None
                or str(info.get("appAccountToken", "")).lower() != app_account_token(account_id)):
            raise PurchaseRejected


class AppleSubscriptionVerifier:
    """Auto-renewable AI subscription state from Apple (active, cancelled-but-paid, grace, refunds)."""

    def __init__(self, client: AppleClient, products):
        """`products` is one product id for both apps or a {app: product id} mapping."""
        self.client = client
        self.products = dict(products) if isinstance(products, dict) else {a: products for a in client.bundles}
        if set(self.products) != set(client.bundles) or not all(self.products.values()):
            raise ValueError("an Apple subscription product per app is required")
        self.product_ids = tuple(dict.fromkeys(self.products.values()))
        self.product_id = self.products["niknolig-defense"]

    def fetch(self, app, purchase_token, account_id):
        info, renewal, status = self.client.subscription(app, transaction_id(purchase_token))
        state = STATUS_STATES.get(status)
        if (state is None or info.get("productId") != self.products[app]
                or str(info.get("appAccountToken", "")).lower() != app_account_token(account_id)):
            raise PurchaseRejected  # revoked (status 5), foreign or unknown
        if info.get("revocationDate") is not None:
            raise PurchaseRejected
        renewing = renewal.get("autoRenewStatus") == 1
        if state == "active" and not renewing:
            state = "canceled"
        return {"state": state, "expires_at": _millis(info.get("expiresDate")),
                "auto_renewing": renewing, "linked_token": None, "acknowledged": True}

    def acknowledge(self, app, purchase_token):
        return None  # StoreKit transactions are finished by the app; Apple needs no server acknowledgement


class MultiStoreVerifier:
    """Routes by token prefix: "apple:" to Apple, everything else to Google Play."""

    def __init__(self, play, apple):
        if play is None and apple is None:
            raise ValueError("at least one store is required")
        self.play, self.apple = play, apple
        self.product_ids = tuple(dict.fromkeys(
            pid for v in (play, apple) if v is not None for pid in getattr(v, "product_ids", (v.product_id,))))
        self.product_id = self.product_ids[0]
        self.package_name = getattr(play, "package_name", None)
        self.packages = getattr(play, "packages", None)

    def _for(self, token):
        if is_apple_token(token):
            if self.apple is None:
                raise PurchaseUnavailable
            return self.apple
        if self.play is None:
            raise PurchaseUnavailable
        return self.play

    def verify(self, token, account_id, acknowledge=True):
        return self._for(token).verify(token, account_id, acknowledge=acknowledge)

    def fetch(self, app, token, account_id):
        return self._for(token).fetch(app, token, account_id)

    def acknowledge(self, app, token):
        return self._for(token).acknowledge(app, token)


def client_from_environment(env):
    """AppleClient from operator configuration, or None when APPLE_BILLING_ENABLED is not 1. Raises on invalid config."""
    if env.get("APPLE_BILLING_ENABLED") != "1":
        return None
    with open(env["APPLE_ROOT_CA_FILE"], "rb") as handle:
        verifier = SignedPayloadVerifier(handle.read())
    with open(env["APPLE_IAP_PRIVATE_KEY_FILE"], encoding="utf-8") as handle:
        private_key = handle.read()
    return AppleClient(
        issuer_id=env["APPLE_ISSUER_ID"].strip(), key_id=env["APPLE_KEY_ID"].strip(), private_key=private_key,
        bundles={"niknolig": env.get("APPLE_BUNDLE_ID_NIKNOLIG", "com.niknolig.app").strip(),
                 "niknolig-defense": env.get("APPLE_BUNDLE_ID_DEFENSE", "com.niknolig.defense").strip()},
        environment=env.get("APPLE_ENVIRONMENT", "Production").strip(), verifier=verifier)
