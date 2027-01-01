import base64
import json
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib import error as urlerror

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import apple_billing as ab
from entitlements import PurchaseRejected, PurchaseRetired, PurchaseUnavailable

BUNDLE = "com.niknolig.defense"
ACCOUNT = "account-1"


def make_cert(subject, issuer_name, key, signer_key, oid=None, days=30, *, ca=False, path_length=None,
              key_cert_sign=None):
    now = datetime.now(timezone.utc)
    key_cert_sign = ca if key_cert_sign is None else key_cert_sign
    builder = (x509.CertificateBuilder()
               .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
               .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_name)]))
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=days))
               .add_extension(x509.BasicConstraints(ca=ca, path_length=path_length if ca else None), critical=True)
               .add_extension(x509.KeyUsage(
                   digital_signature=not ca, content_commitment=False, key_encipherment=False,
                   data_encipherment=False, key_agreement=False, key_cert_sign=key_cert_sign,
                   crl_sign=key_cert_sign, encipher_only=False, decipher_only=False), critical=True))
    if oid:
        builder = builder.add_extension(x509.UnrecognizedExtension(oid, b"\x05\x00"), critical=False)
    return builder.sign(signer_key, hashes.SHA256())


class Pki:
    def __init__(self, leaf_oid=ab.LEAF_OID, *, mid_ca=True, mid_key_cert_sign=True,
                 root_path_length=1, leaf_ca=False, rsa_root=False):
        self.root_key = (rsa.generate_private_key(public_exponent=65537, key_size=2048) if rsa_root
                         else ec.generate_private_key(ec.SECP256R1()))
        self.mid_key, self.leaf_key = (ec.generate_private_key(ec.SECP256R1()) for _ in range(2))
        self.root = make_cert("Root", "Root", self.root_key, self.root_key, ca=True, path_length=root_path_length)
        self.mid = make_cert("Mid", "Root", self.mid_key, self.root_key, ab.INTERMEDIATE_OID,
                             ca=mid_ca, path_length=0 if mid_ca else None, key_cert_sign=mid_key_cert_sign)
        self.leaf = make_cert("Leaf", "Mid", self.leaf_key, self.mid_key, leaf_oid, ca=leaf_ca)
        self.root_pem = self.root.public_bytes(serialization.Encoding.PEM)

    def sign(self, payload):
        chain = [base64.b64encode(c.public_bytes(serialization.Encoding.DER)).decode() for c in (self.leaf, self.mid)]
        return jwt.encode(payload, self.leaf_key, algorithm="ES256", headers={"x5c": chain})


def transaction(**overrides):
    payload = {"bundleId": BUNDLE, "environment": "Production", "productId": "defense_full",
               "type": "Non-Consumable", "appAccountToken": ab.app_account_token(ACCOUNT),
               "purchaseDate": 1796083200000}
    payload.update(overrides)
    return payload


class FakeApple:
    def __init__(self, pki, responses):
        self.pki, self.responses, self.requests = pki, responses, []

    def __call__(self, req):
        self.requests.append(req)
        for fragment, body in self.responses.items():
            if fragment in req.full_url:
                if isinstance(body, Exception):
                    raise body
                return json.dumps(body).encode()
        raise urlerror.HTTPError(req.full_url, 404, "nf", {}, None)


def client(pki, responses, environment="Production"):
    key = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    fake = FakeApple(pki, responses)
    return ab.AppleClient(
        issuer_id="issuer", key_id="KEY1", private_key=key, environment=environment,
        bundles={"niknolig": "com.niknolig.app", "niknolig-defense": BUNDLE},
        verifier=ab.SignedPayloadVerifier(pki.root_pem), opener=fake), fake


class SignedPayloadTests(unittest.TestCase):
    def test_valid_chain_is_accepted(self):
        pki = Pki()
        self.assertEqual("x", ab.SignedPayloadVerifier(pki.root_pem).decode(pki.sign({"a": "x"}))["a"])

    def test_valid_chain_with_rsa_trust_anchor_is_accepted(self):
        pki = Pki(rsa_root=True)
        self.assertEqual("x", ab.SignedPayloadVerifier(pki.root_pem).decode(pki.sign({"a": "x"}))["a"])

    def test_foreign_root_is_rejected(self):
        with self.assertRaises(PurchaseUnavailable):
            ab.SignedPayloadVerifier(Pki().root_pem).decode(Pki().sign({"a": 1}))

    def test_leaf_without_apple_marker_is_rejected(self):
        pki = Pki(leaf_oid=x509.ObjectIdentifier("1.2.3.4"))
        with self.assertRaises(PurchaseUnavailable):
            ab.SignedPayloadVerifier(pki.root_pem).decode(pki.sign({"a": 1}))

    def test_invalid_ca_key_usage_and_path_length_are_rejected(self):
        for options in ({"mid_ca": False}, {"mid_key_cert_sign": False}, {"root_path_length": 0},
                        {"leaf_ca": True}):
            pki = Pki(**options)
            with self.assertRaises(PurchaseUnavailable, msg=str(options)):
                ab.SignedPayloadVerifier(pki.root_pem).decode(pki.sign({"a": 1}))

    def test_unsigned_or_garbage_payloads_are_rejected(self):
        verifier = ab.SignedPayloadVerifier(Pki().root_pem)
        for bad in ("garbage", jwt.encode({"a": 1}, "k" * 32, algorithm="HS256")):
            with self.assertRaises(PurchaseUnavailable):
                verifier.decode(bad)


class PurchaseTests(unittest.TestCase):
    def verifier(self, pki, info, environment="Production"):
        apple, fake = client(pki, {"/transactions/": {"signedTransactionInfo": pki.sign(info)}}, environment)
        return ab.ApplePurchaseVerifier(apple, "defense_full"), fake

    def test_valid_purchase_is_accepted_and_requests_are_signed(self):
        pki = Pki()
        verifier, fake = self.verifier(pki, transaction(price=4990))
        purchase = verifier.verify("apple:2000000123456789", ACCOUNT)
        self.assertEqual(purchase.purchased_at, datetime.fromtimestamp(1796083200, tz=timezone.utc))
        self.assertTrue(purchase.revenue_eligible)
        auth = fake.requests[0].get_header("Authorization").split(" ")[1]
        header = jwt.get_unverified_header(auth)
        self.assertEqual(("ES256", "KEY1"), (header["alg"], header["kid"]))
        claims = jwt.decode(auth, options={"verify_signature": False})
        self.assertEqual(("issuer", "appstoreconnect-v1", BUNDLE), (claims["iss"], claims["aud"], claims["bid"]))
        self.assertLessEqual(claims["exp"] - time.time(), 1200)

    def test_purchase_without_positive_price_grants_access_without_revenue(self):
        pki = Pki()
        for price in (None, 0, -1, True, "4990"):
            with self.subTest(price=price):
                verifier, _ = self.verifier(pki, transaction(price=price))
                purchase = verifier.verify("apple:2000000123456789", ACCOUNT)
                self.assertFalse(purchase.revenue_eligible)

    def test_sandbox_purchase_grants_access_without_revenue(self):
        pki = Pki()
        verifier, _ = self.verifier(pki, transaction(environment="Sandbox"), environment="Sandbox")
        purchase = verifier.verify("apple:2000000123456789", ACCOUNT)
        self.assertEqual(purchase.purchased_at, datetime.fromtimestamp(1796083200, tz=timezone.utc))
        self.assertFalse(purchase.revenue_eligible)

    def test_refunded_foreign_or_wrong_product_is_rejected(self):
        for override in ({"revocationDate": 1}, {"appAccountToken": ab.app_account_token("other")},
                         {"productId": "other"}, {"bundleId": "com.niknolig.app"},
                         {"environment": "Sandbox"}, {"type": "Consumable"}):
            pki = Pki()
            verifier, _ = self.verifier(pki, transaction(**override))
            with self.assertRaises(PurchaseRejected, msg=str(override)):
                verifier.verify("apple:2000000123456789", ACCOUNT)

    def test_purchase_without_store_payment_time_is_unavailable(self):
        pki = Pki()
        verifier, _ = self.verifier(pki, transaction(purchaseDate=None))
        with self.assertRaises(PurchaseUnavailable):
            verifier.verify("apple:2000000123456789", ACCOUNT)

    def test_malformed_token_and_apple_outage(self):
        pki = Pki()
        verifier, _ = self.verifier(pki, transaction())
        for token in ("apple:abc", "apple:", "plain-play-token-xxxxxxxx"):
            with self.assertRaises(PurchaseRejected):
                verifier.verify(token, ACCOUNT)
        down, _ = client(pki, {"/transactions/": urlerror.HTTPError("u", 500, "e", {}, None)})
        with self.assertRaises(PurchaseUnavailable):
            ab.ApplePurchaseVerifier(down, "defense_full").verify("apple:2000000123456789", ACCOUNT)


class SubscriptionTests(unittest.TestCase):
    def fetch(self, status, renew=1, renewal_overrides=None, unrelated_first=False,
              environment="Production", **overrides):
        pki = Pki()
        expires = int((time.time() + 86400) * 1000)
        info = transaction(productId="ai_monthly", type="Auto-Renewable Subscription", expiresDate=expires,
                           originalTransactionId="2000000123456789", environment=environment)
        info.update(overrides)
        renewal = {"autoRenewStatus": renew,
                   "gracePeriodExpiresDate": int((time.time() + 172800) * 1000)}
        renewal.update(renewal_overrides or {})
        transactions = [{
            "status": status, "signedTransactionInfo": pki.sign(info),
            "signedRenewalInfo": pki.sign(renewal)}]
        if unrelated_first:
            unrelated = {**info, "originalTransactionId": "2000000987654321"}
            transactions.insert(0, {
                "status": 2, "signedTransactionInfo": pki.sign(unrelated),
                "signedRenewalInfo": pki.sign(renewal)})
        body = {"data": [{"lastTransactions": transactions}]}
        apple, _ = client(pki, {"/subscriptions/": body}, environment)
        return ab.AppleSubscriptionVerifier(apple, "ai_monthly").fetch(
            "niknolig-defense", "apple:2000000123456789", ACCOUNT)

    def test_subscription_status_matches_requested_original_transaction_id(self):
        self.assertEqual("active", self.fetch(1, unrelated_first=True)["state"])

    def test_states(self):
        active = self.fetch(1)
        self.assertEqual(("active", True), (active["state"], active["auto_renewing"]))
        self.assertEqual("canceled", self.fetch(1, renew=0)["state"])
        self.assertEqual("grace", self.fetch(4)["state"])
        self.assertEqual("on_hold", self.fetch(3)["state"])
        self.assertEqual("expired", self.fetch(2)["state"])
        self.assertTrue(self.fetch(1)["acknowledged"])

    def test_revoked_refunded_and_foreign_are_rejected(self):
        cases = ((5, {}, PurchaseRetired),
                 (5, {"appAccountToken": ab.app_account_token("other")}, PurchaseRejected),
                 (1, {"revocationDate": 1}, PurchaseRetired),
                 (1, {"appAccountToken": ab.app_account_token("other")}, PurchaseRejected),
                 (1, {"productId": "other"}, PurchaseRejected), (9, {}, PurchaseRejected))
        for status, override, error in cases:
            with self.assertRaises(error, msg=f"{status}{override}"):
                self.fetch(status, **override)

    def test_latest_charge_is_the_payment_and_free_trials_are_not(self):
        paid = self.fetch(1, transactionId="2000000555", price=4990)["payment"]
        self.assertEqual(("2000000555", datetime.fromtimestamp(1796083200, tz=timezone.utc)),
                         (paid["order_id"], paid["paid_at"]))
        for override in ({"offerDiscountType": "FREE_TRIAL", "price": 4990}, {}, {"price": 0},
                         {"price": -1}, {"price": "4990"}, {"price": True}, {"price": 4.99},
                         {"environment": "Sandbox", "price": 4990}):
            with self.subTest(override=override):
                result = self.fetch(1, transactionId="2000000555", **override)
                self.assertEqual(result["state"], "active")
                self.assertIsNone(result["payment"])

    def test_refunded_renewals_are_reported(self):
        pki = Pki()
        info = transaction(productId="ai_monthly", originalTransactionId="2000000123456789",
                           expiresDate=int((time.time() + 86400) * 1000))
        refunded = {**info, "transactionId": "2000000111", "revocationDate": 1}
        apple, fake = client(pki, {
            "/subscriptions/": {"data": [{"lastTransactions": [{
                "status": 1, "signedTransactionInfo": pki.sign(info), "signedRenewalInfo": pki.sign({})}]}]},
            "/v2/history/": {"signedTransactions": [pki.sign(refunded)], "hasMore": False}})
        result = ab.AppleSubscriptionVerifier(apple, "ai_monthly").fetch(
            "niknolig-defense", "apple:2000000123456789", ACCOUNT)
        self.assertEqual(["2000000111"], result["voided_orders"])
        self.assertTrue(any("revoked=true" in r.full_url for r in fake.requests))

    def test_grace_status_uses_verified_grace_expiry(self):
        expiry = int((time.time() + 86400) * 1000)
        result = self.fetch(4, expiresDate=int((time.time() - 86400) * 1000),
                            renewal_overrides={"gracePeriodExpiresDate": expiry})
        self.assertEqual(datetime.fromtimestamp(expiry / 1000, tz=timezone.utc), result["expires_at"])


class ConfigurationTests(unittest.TestCase):
    def env(self, directory, **extra):
        pki = Pki()
        key = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        (Path(directory) / "root.pem").write_bytes(pki.root_pem)
        (Path(directory) / "key.p8").write_bytes(key)
        env = {"AI_SUBSCRIPTIONS_ENABLED": "1", "APPLE_BILLING_ENABLED": "1", "APPLE_ISSUER_ID": "iss",
               "APPLE_KEY_ID": "K1", "APPLE_ROOT_CA_FILE": f"{directory}/root.pem",
               "APPLE_IAP_PRIVATE_KEY_FILE": f"{directory}/key.p8",
               "APPLE_AI_SUBSCRIPTION_PRODUCT_ID": "ai_monthly"}
        env.update(extra)
        return env

    def test_defense_entitlements_require_apple_product_id(self):
        import tempfile
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import entitlements as ent

        with tempfile.TemporaryDirectory() as directory:
            env = {**self.env(directory), "ENTITLEMENTS_ENABLED": "1",
                   "DEVICE_API_DB_PASSWORD_FILE": "unused", "PGHOST": "localhost",
                   "PGDATABASE": "test", "DEVICE_API_DB_USER": "test"}
            with patch("database.read_secret", return_value="password"), \
                    patch("device_api.principal_authenticator_from_env", return_value=lambda token: None):
                for value in (None, "", "   ", "defense_full"):
                    with self.subTest(product_id=value):
                        config = dict(env)
                        if value is not None:
                            config["APPLE_DEFENSE_PRODUCT_ID"] = value
                        app = FastAPI()
                        self.assertEqual(value == "defense_full", ent.install_from_environment(app, config))
                        if value != "defense_full":
                            self.assertEqual(404, TestClient(app).get("/v1/entitlements/defense").status_code)

    def test_apple_only_subscription_service_is_built_and_reports_apple_fields(self):
        import tempfile
        import ai_subscriptions as subs
        with tempfile.TemporaryDirectory() as directory:
            service = subs.service_from_environment(self.env(directory), connect=lambda: None)
        self.assertEqual(("ai_monthly",), service.product_ids)
        view = service._view("niknolig", ACCOUNT, None, datetime.now(timezone.utc))
        self.assertNotIn("manageUrl", view)
        self.assertEqual(ab.app_account_token(ACCOUNT), view["appAccountToken"])
        row = {"state": "active", "expires_at": datetime.now(timezone.utc) + timedelta(days=1),
               "auto_renewing": True, "store": "apple"}
        self.assertEqual(subs.APPLE_MANAGE_URL, service._view(
            "niknolig", ACCOUNT, row, datetime.now(timezone.utc))["manageUrl"])

    def test_incomplete_or_invalid_configuration_disables_the_service(self):
        import tempfile
        import ai_subscriptions as subs
        with tempfile.TemporaryDirectory() as directory:
            for extra in ({"APPLE_ENVIRONMENT": "Staging"}, {"APPLE_ISSUER_ID": ""},
                          {"APPLE_AI_SUBSCRIPTION_PRODUCT_ID": ""}, {"APPLE_ROOT_CA_FILE": "/nonexistent"}):
                self.assertIsNone(subs.service_from_environment(self.env(directory, **extra), connect=lambda: None), extra)


class RoutingTests(unittest.TestCase):
    class Store:
        product_id = "p"

        def __init__(self, name):
            self.name = name

        def verify(self, token, account, acknowledge=True):
            return self.name

        def fetch(self, app, token, account):
            return self.name

    def test_prefix_selects_the_store(self):
        multi = ab.MultiStoreVerifier(self.Store("play"), self.Store("apple"))
        self.assertEqual("apple", multi.fetch("a", "apple:1234567890", "x"))
        self.assertEqual("play", multi.fetch("a", "long-play-token-1234", "x"))

    def test_missing_store_is_unavailable(self):
        multi = ab.MultiStoreVerifier(None, self.Store("apple"))
        with self.assertRaises(PurchaseUnavailable):
            multi.fetch("a", "long-play-token-1234", "x")
        with self.assertRaises(ValueError):
            ab.MultiStoreVerifier(None, None)


if __name__ == "__main__":
    unittest.main()
