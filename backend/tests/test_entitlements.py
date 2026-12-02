import os
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import psycopg
from psycopg.conninfo import conninfo_to_dict
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import entitlements as ent
import migrate
from authentication import AppAreaMismatch, InvalidAccessToken

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


class MemoryStore:
    def __init__(self):
        self.rows = {}
        self.tokens = {}

    def status(self, account):
        return ent.entitlement_status(self.rows.get(account), NOW)

    def start_trial(self, account):
        row = self.rows.setdefault(account, {"trial_started_at": None, "trial_ends_at": None, "purchased_at": None})
        if row["trial_started_at"] is None:
            row.update(trial_started_at=NOW, trial_ends_at=NOW + timedelta(days=5))
        return self.status(account)

    def record_purchase(self, account, token):
        if self.tokens.setdefault(token, account) != account:
            raise ent.Conflict
        row = self.rows.setdefault(account, {"trial_started_at": None, "trial_ends_at": None, "purchased_at": None})
        row["purchased_at"] = row["purchased_at"] or NOW
        return self.status(account)


class FakeVerifier:
    def __init__(self, outcome=None):
        self.outcome = outcome
        self.calls = []

    def verify(self, token, account):
        self.calls.append((token, account))
        if self.outcome:
            raise self.outcome


def authenticate(token):
    if token == "defense":
        return "user-1", "niknolig-defense"
    if token == "defense2":
        return "user-2", "niknolig-defense"
    if token == "free":
        return "user-1", "niknolig"
    raise InvalidAccessToken


def client(verifier=None, store=None):
    app = FastAPI()
    ent.install(app, store=store or MemoryStore(), authenticate_principal=authenticate,
                verifier=verifier, product_id="defense_unlock")
    return TestClient(app)


def auth(token="defense"):
    return {"Authorization": f"Bearer {token}"}


TOKEN = "t" * 32
PURCHASE = {"productId": "defense_unlock", "purchaseToken": TOKEN}


class StatusTests(unittest.TestCase):
    def test_states(self):
        self.assertEqual(ent.entitlement_status(None, NOW)["state"], "trial_available")
        row = {"trial_started_at": NOW, "trial_ends_at": NOW + timedelta(days=5), "purchased_at": None}
        status = ent.entitlement_status(row, NOW + timedelta(days=1))
        self.assertEqual((status["state"], status["remainingSeconds"]), ("trial", 4 * 86400))
        self.assertEqual(ent.entitlement_status(row, NOW + timedelta(days=5))["state"], "expired")
        row["purchased_at"] = NOW
        self.assertEqual(ent.entitlement_status(row, NOW + timedelta(days=9))["state"], "purchased")


class RouteTests(unittest.TestCase):
    def test_requires_defense_authentication(self):
        c = client()
        self.assertEqual(c.get("/v1/entitlements/defense").status_code, 401)
        self.assertEqual(c.get("/v1/entitlements/defense", headers=auth("bad")).status_code, 401)
        self.assertEqual(c.get("/v1/entitlements/defense", headers=auth("free")).status_code, 403)

    def test_trial_starts_once_per_account(self):
        c = client()
        first = c.post("/v1/entitlements/defense/trial", headers=auth()).json()
        self.assertEqual(first["state"], "trial")
        again = c.post("/v1/entitlements/defense/trial", headers=auth()).json()
        self.assertEqual(again["trialEndsAt"], first["trialEndsAt"])
        self.assertEqual(c.get("/v1/entitlements/defense", headers=auth("defense2")).json()["state"], "trial_available")

    def test_purchase_requires_verifier_and_matching_product(self):
        self.assertEqual(client().post("/v1/entitlements/defense/purchase", headers=auth(), json=PURCHASE).status_code, 503)
        c = client(FakeVerifier())
        wrong = c.post("/v1/entitlements/defense/purchase", headers=auth(), json={**PURCHASE, "productId": "other"})
        self.assertEqual(wrong.status_code, 400)
        extra = c.post("/v1/entitlements/defense/purchase", headers=auth(), json={**PURCHASE, "x": 1})
        self.assertEqual(extra.status_code, 400)

    def test_verified_purchase_is_recorded_and_bound_to_account(self):
        verifier = FakeVerifier()
        c = client(verifier)
        body = c.post("/v1/entitlements/defense/purchase", headers=auth(), json=PURCHASE)
        self.assertEqual((body.status_code, body.json()["state"]), (200, "purchased"))
        self.assertEqual(verifier.calls, [(TOKEN, "user-1")])
        replay = c.post("/v1/entitlements/defense/purchase", headers=auth("defense2"), json=PURCHASE)
        self.assertEqual(replay.status_code, 409)

    def test_rejected_and_unavailable_purchases_grant_nothing(self):
        for outcome, status in ((ent.PurchaseRejected(), 402), (ent.PurchaseUnavailable(), 503)):
            c = client(FakeVerifier(outcome))
            self.assertEqual(c.post("/v1/entitlements/defense/purchase", headers=auth(), json=PURCHASE).status_code, status)
            self.assertEqual(c.get("/v1/entitlements/defense", headers=auth()).json()["state"], "trial_available")

    def test_oversized_body_is_rejected(self):
        c = client(FakeVerifier())
        response = c.post("/v1/entitlements/defense/purchase", headers=auth(), content=b"{" + b" " * 5000 + b"}",
                          )
        self.assertEqual(response.status_code, 413)


class EnvironmentTests(unittest.TestCase):
    def test_disabled_or_incomplete_configuration_adds_no_routes(self):
        app = FastAPI()
        self.assertFalse(ent.install_from_environment(app, {}))
        self.assertFalse(ent.install_from_environment(app, {"ENTITLEMENTS_ENABLED": "1"}))
        self.assertEqual(TestClient(app).get("/v1/entitlements/defense").status_code, 404)

    def test_account_hash_is_stable_hex(self):
        self.assertEqual(len(ent.account_hash("user-1")), 64)
        self.assertEqual(ent.account_hash("user-1"), ent.account_hash("user-1"))


class VerifierTests(unittest.TestCase):
    def make(self):
        return ent.PlayPurchaseVerifier({"client_email": "a@b", "private_key": "k"}, "com.niknolig.defense", "defense_unlock")

    def run_verify(self, data):
        verifier = self.make()
        calls = []

        def fake_call(request):
            calls.append(request.full_url)
            return data if "acknowledge" not in request.full_url else {}

        with patch.object(ent.PlayPurchaseVerifier, "_access_token", return_value="x"), \
                patch.object(ent.PlayPurchaseVerifier, "_call", staticmethod(fake_call)):
            verifier.verify("tok", "user-1")
        return calls

    def test_valid_purchase_is_acknowledged_once(self):
        good = {"purchaseState": 0, "acknowledgementState": 0, "obfuscatedExternalAccountId": ent.account_hash("user-1")}
        self.assertTrue(self.run_verify(good)[-1].endswith(":acknowledge"))
        self.assertEqual(len(self.run_verify({**good, "acknowledgementState": 1})), 1)

    def test_wrong_account_or_state_is_rejected(self):
        for data in ({"purchaseState": 1, "obfuscatedExternalAccountId": ent.account_hash("user-1")},
                     {"purchaseState": 0, "obfuscatedExternalAccountId": ent.account_hash("other")},
                     {"purchaseState": 0}):
            with self.assertRaises(ent.PurchaseRejected):
                self.run_verify(data)


ADMIN_URL = os.environ.get("BACKEND_TEST_DATABASE_URL")


@unittest.skipUnless(ADMIN_URL, "explicit disposable PostgreSQL test database required")
class PostgreSQLStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.name = "entitlements_" + uuid.uuid4().hex[:12]
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'CREATE DATABASE "{cls.name}"')
        params = conninfo_to_dict(ADMIN_URL)
        params["dbname"] = cls.name
        with tempfile.NamedTemporaryFile("w") as secret, psycopg.connect(**params) as connection:
            secret.write("role-password-different-from-admin")
            secret.flush()
            migrate.migrate(connection, approve_contract=True, approve_device_api=True,
                            approve_entitlements=True, device_api_secret_path=secret.name)
        role = dict(params, user="backend_device_api", host="127.0.0.1",
                    password="role-password-different-from-admin")
        cls.params = params
        cls.store = ent.EntitlementStore(lambda: psycopg.connect(**role))

    @classmethod
    def tearDownClass(cls):
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{cls.name}" WITH (FORCE)')

    def test_migration_history_and_readiness(self):
        with psycopg.connect(**self.params) as connection:
            versions = [r[0] for r in connection.execute("SELECT version FROM backend_schema_migrations ORDER BY version")]
            self.assertEqual(versions[-1], "003_defense_entitlements")
            migrate.check_ready(connection)

    def test_trial_is_single_use_and_purchase_is_bound_to_one_account(self):
        account = "acct-" + uuid.uuid4().hex
        self.assertEqual(self.store.status(account)["state"], "trial_available")
        first = self.store.start_trial(account)
        self.assertEqual(first["state"], "trial")
        self.assertEqual(self.store.start_trial(account)["trialEndsAt"], first["trialEndsAt"])
        token = "purchase-" + uuid.uuid4().hex
        self.assertEqual(self.store.record_purchase(account, token)["state"], "purchased")
        self.assertEqual(self.store.record_purchase(account, "other-" + uuid.uuid4().hex)["state"], "purchased")
        with self.assertRaises(ent.Conflict):
            self.store.record_purchase("acct-" + uuid.uuid4().hex, token)

    def test_expired_trial_cannot_be_restarted(self):
        account = "acct-" + uuid.uuid4().hex
        self.store.start_trial(account)
        with psycopg.connect(**self.params, autocommit=True) as admin:
            admin.execute("UPDATE defense_entitlements SET trial_started_at = now() - interval '6 days', "
                          "trial_ends_at = now() - interval '1 day' WHERE account_id = %s", (account,))
        self.assertEqual(self.store.start_trial(account)["state"], "expired")


if __name__ == "__main__":
    unittest.main()
