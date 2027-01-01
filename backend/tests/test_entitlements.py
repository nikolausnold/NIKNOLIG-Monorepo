import asyncio
import os
import sys
import tempfile
import threading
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

    def start_hardship(self, account):
        row = self.rows.get(account)
        if row and self.status(account)["state"] == "hardship":
            return self.status(account)
        if not row or not self.status(account).get("hardshipAvailable"):
            raise ent.Conflict
        row["hardship_ends_at"] = NOW + timedelta(hours=48)
        return self.status(account)

    def reverification_token(self, account):
        row = self.rows.get(account)
        if row and row["purchased_at"] and not row.get("revoked_at") and self.stale:
            return next(t for t, a in self.tokens.items() if a == account)

    stale = False

    def mark_verified(self, account, token, purchase):
        self.verified = (account, token, purchase)
        self.rows[account]["purchased_at"] = purchase.purchased_at

    def revoke(self, account, token):
        self.rows[account]["revoked_at"] = NOW

    def record_purchase(self, account, token, purchase):
        if self.tokens.setdefault(token, account) != account:
            raise ent.Conflict
        row = self.rows.setdefault(account, {"trial_started_at": None, "trial_ends_at": None, "purchased_at": None})
        row["purchased_at"] = purchase.purchased_at
        row["revoked_at"] = None
        return self.status(account)


class FakeVerifier:
    def __init__(self, outcome=None):
        self.outcome = outcome
        self.calls = []

    def verify(self, token, account, acknowledge=True):
        self.calls.append((token, account))
        if self.outcome:
            raise self.outcome
        return ent.VerifiedPurchase(NOW, True)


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

    def test_hardship_is_a_separate_single_48_hour_window(self):
        trial_end = NOW + timedelta(days=5)
        row = {"trial_started_at": NOW, "trial_ends_at": trial_end, "purchased_at": None}
        self.assertTrue(ent.entitlement_status(row, trial_end)["hardshipAvailable"])
        started = trial_end + timedelta(hours=1)
        row["hardship_ends_at"] = started + timedelta(hours=48)
        status = ent.entitlement_status(row, started + timedelta(hours=47))
        self.assertEqual((status["state"], status["remainingSeconds"]), ("hardship", 3600))
        status = ent.entitlement_status(row, started + timedelta(hours=48))
        self.assertEqual((status["state"], status["hardshipAvailable"]), ("expired", False))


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

    def test_hardship_route_needs_ended_trial_and_defense_account(self):
        store = MemoryStore()
        c = client(store=store)
        self.assertEqual(c.post("/v1/entitlements/defense/hardship").status_code, 401)
        self.assertEqual(c.post("/v1/entitlements/defense/hardship", headers=auth("free")).status_code, 403)
        self.assertEqual(c.post("/v1/entitlements/defense/hardship", headers=auth()).status_code, 409)
        store.rows["user-1"] = {"trial_started_at": NOW - timedelta(days=6),
                                "trial_ends_at": NOW - timedelta(days=1), "purchased_at": None}
        self.assertTrue(c.get("/v1/entitlements/defense", headers=auth()).json()["hardshipAvailable"])
        started = c.post("/v1/entitlements/defense/hardship", headers=auth()).json()
        self.assertEqual((started["state"], started["remainingSeconds"]), ("hardship", 48 * 3600))

    def test_purchase_requires_verifier_and_matching_product(self):
        self.assertEqual(client().post("/v1/entitlements/defense/purchase", headers=auth(), json=PURCHASE).status_code, 503)
        c = client(FakeVerifier())
        wrong = c.post("/v1/entitlements/defense/purchase", headers=auth(), json={**PURCHASE, "productId": "other"})
        self.assertEqual(wrong.status_code, 400)
        extra = c.post("/v1/entitlements/defense/purchase", headers=auth(), json={**PURCHASE, "x": 1})
        self.assertEqual(extra.status_code, 400)

    def test_verified_purchase_is_recorded_and_bound_to_account(self):
        verifier = FakeVerifier()
        store = MemoryStore()
        c = client(verifier, store)
        body = c.post("/v1/entitlements/defense/purchase", headers=auth(), json=PURCHASE)
        self.assertEqual((body.status_code, body.json()["state"]), (200, "purchased"))
        self.assertEqual(verifier.calls, [(TOKEN, "user-1")])
        self.assertEqual(store.rows["user-1"]["purchased_at"], NOW)
        replay = c.post("/v1/entitlements/defense/purchase", headers=auth("defense2"), json=PURCHASE)
        self.assertEqual(replay.status_code, 409)

    def test_ineligible_purchase_remains_entitled_through_reverification(self):
        verifier = FakeVerifier()
        verifier.verify = lambda *args, **kwargs: ent.VerifiedPurchase(NOW, False)
        store = MemoryStore()
        c = client(verifier, store)
        response = c.post("/v1/entitlements/defense/purchase", headers=auth(), json=PURCHASE)
        self.assertEqual((response.status_code, response.json()["state"]), (200, "purchased"))
        store.stale = True
        self.assertEqual(c.get("/v1/entitlements/defense", headers=auth()).json()["state"], "purchased")
        self.assertFalse(store.verified[2].revenue_eligible)

    def test_app_account_token_is_only_returned_when_apple_billing_is_configured(self):
        play = FakeVerifier()
        self.assertNotIn("appAccountToken", client(play).get(
            "/v1/entitlements/defense", headers=auth()).json())
        multi_store = FakeVerifier()
        multi_store.apple = object()
        response = client(multi_store).get("/v1/entitlements/defense", headers=auth()).json()
        self.assertEqual(response["appAccountToken"], ent.apple_account_token("user-1"))

    def test_revoked_purchase_loses_access_on_next_status(self):
        store = MemoryStore()
        verifier = FakeVerifier()
        c = client(verifier, store)
        c.post("/v1/entitlements/defense/purchase", headers=auth(), json=PURCHASE)
        store.stale = True
        verifier.outcome = ent.PurchaseUnavailable()
        self.assertEqual(c.get("/v1/entitlements/defense", headers=auth()).json()["state"], "purchased")
        verifier.outcome = ent.PurchaseRejected()
        body = c.get("/v1/entitlements/defense", headers=auth()).json()
        self.assertEqual((body["state"], body["purchaseRevoked"]), ("trial_available", True))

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
    def test_periodic_funding_reverification_runs_without_client_traffic(self):
        verified = threading.Event()

        class Store:
            scanned = False

            def stale_funding_accounts(self, after, limit):
                if self.scanned:
                    return []
                self.scanned = True
                return ["user-1"]

            def reverification_token(self, account):
                return TOKEN

            def mark_verified(self, account, token, purchased_at):
                verified.set()

            def revoke(self, account, token):
                raise AssertionError("valid purchase was revoked")

        verifier = FakeVerifier()
        application = FastAPI()
        ent.install(application, store=Store(), authenticate_principal=authenticate,
                    verifier=verifier, product_id="defense_unlock")
        with TestClient(application):
            self.assertTrue(verified.wait(5))
        self.assertEqual([(TOKEN, "user-1")], verifier.calls)

    def test_disabled_or_incomplete_configuration_adds_no_routes(self):
        app = FastAPI()
        self.assertFalse(ent.install_from_environment(app, {}))
        self.assertFalse(ent.install_from_environment(app, {"ENTITLEMENTS_ENABLED": "1"}))
        self.assertEqual(TestClient(app).get("/v1/entitlements/defense").status_code, 404)

    def test_invalid_service_account_files_disable_entitlements_without_raising(self):
        import json
        base = {"ENTITLEMENTS_ENABLED": "1", "PLAY_PURCHASES_ENABLED": "1", "PLAY_PRODUCT_ID": "p"}
        for content in ("null", "[]", "not json", '{"client_email": "a"}'):
            with tempfile.NamedTemporaryFile("w") as handle:
                handle.write(content)
                handle.flush()
                env = {**base, "PLAY_SERVICE_ACCOUNT_FILE": handle.name}
                self.assertFalse(ent.install_from_environment(FastAPI(), env))
        multiline = json.dumps({"client_email": "a@b", "private_key": "k"}, indent=2)
        with tempfile.NamedTemporaryFile("w") as handle:
            handle.write(multiline)
            handle.flush()
            ent.PlayPurchaseVerifier(json.loads(multiline), "p", "q")

    def test_slow_body_gets_408_without_authentication(self):
        import asyncio
        app = FastAPI()
        ent.install(app, store=MemoryStore(), authenticate_principal=authenticate,
                    verifier=FakeVerifier(), product_id="defense_unlock")
        sent = []

        async def run():
            async def receive():
                await asyncio.sleep(10)

            async def send(message):
                sent.append(message)
            scope = {"type": "http", "method": "POST", "path": "/v1/entitlements/defense/purchase",
                     "raw_path": b"/v1/entitlements/defense/purchase", "query_string": b"", "root_path": "",
                     "headers": [(b"content-length", b"50"), (b"content-type", b"application/json")],
                     "scheme": "https", "server": ("t", 443), "client": ("c", 1), "http_version": "1.1"}
            with patch("device_api.BODY_DEADLINE_SECONDS", 0.2):
                await app(scope, receive, send)
        asyncio.run(run())
        self.assertEqual(sent[0]["status"], 408)

    def test_account_hash_is_stable_hex(self):
        self.assertEqual(len(ent.account_hash("user-1")), 64)
        self.assertEqual(ent.account_hash("user-1"), ent.account_hash("user-1"))


class DeploymentTests(unittest.TestCase):
    def test_readiness_probes_entitlement_store(self):
        import asgi

        class Store(MemoryStore):
            fail = False

            def ping(self):
                if self.fail:
                    raise RuntimeError

        async def noop(*_, **__):
            return None
        store = Store()
        app = asgi.create_app(readiness_probe=noop, environment="production")
        ent.install(app, store=store, authenticate_principal=authenticate)
        client_ = TestClient(app)
        self.assertEqual(client_.get("/health/ready").status_code, 200)
        store.fail = True
        self.assertEqual(client_.get("/health/ready").status_code, 503)

    def test_proxy_and_compose_expose_and_configure_entitlements(self):
        backend = Path(__file__).resolve().parents[1]
        caddy = (backend / "Caddyfile").read_text()
        compose = (backend / "compose.production.yaml").read_text()
        for path in ("/v1/entitlements/defense", "/v1/entitlements/defense/trial", "/v1/entitlements/defense/purchase"):
            self.assertIn(path, caddy)
        for name in ("APPROVE_ENTITLEMENTS_SCHEMA", "PLAY_PURCHASES_ENABLED", "PLAY_PRODUCT_ID",
                     "PLAY_SERVICE_ACCOUNT_FILE", "play_service_account"):
            self.assertIn(name, compose)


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
            purchased_at = verifier.verify("tok", "user-1")
        return calls, purchased_at

    def test_valid_purchase_is_acknowledged_once(self):
        good = {"purchaseState": 0, "acknowledgementState": 0,
                "obfuscatedExternalAccountId": ent.account_hash("user-1"), "purchaseTimeMillis": "1796083200000"}
        calls, purchase = self.run_verify(good)
        self.assertTrue(calls[-1].endswith(":acknowledge"))
        self.assertEqual(datetime.fromtimestamp(1796083200, tz=timezone.utc), purchase.purchased_at)
        self.assertTrue(purchase.revenue_eligible)
        self.assertEqual(len(self.run_verify({**good, "acknowledgementState": 1})[0]), 1)

    def test_test_and_unrecognized_purchase_types_are_not_revenue(self):
        good = {"purchaseState": 0, "obfuscatedExternalAccountId": ent.account_hash("user-1"),
                "purchaseTimeMillis": "1796083200000"}
        for value in (0, 1, 2, None, False, "0"):
            with self.subTest(purchase_type=value):
                calls, purchase = self.run_verify({**good, "purchaseType": value})
                self.assertFalse(purchase.revenue_eligible)
                self.assertEqual(purchase.purchased_at, NOW)
                self.assertTrue(calls[-1].endswith(":acknowledge"))

    def test_wrong_account_or_state_is_rejected(self):
        for data in ({"purchaseState": 1, "obfuscatedExternalAccountId": ent.account_hash("user-1")},
                     {"purchaseState": 0, "obfuscatedExternalAccountId": ent.account_hash("other")},
                     {"purchaseState": 0}):
            with self.assertRaises(ent.PurchaseRejected):
                self.run_verify(data)

    def test_purchase_without_store_payment_time_is_unavailable(self):
        data = {"purchaseState": 0, "obfuscatedExternalAccountId": ent.account_hash("user-1")}
        with self.assertRaises(ent.PurchaseUnavailable):
            self.run_verify(data)

    def test_retired_http_status_is_distinct_from_unknown_token(self):
        from urllib.error import HTTPError
        from urllib.request import Request

        for status, exception in ((410, ent.PurchaseRetired), (404, ent.PurchaseRejected)):
            error = HTTPError("https://play.invalid", status, "not available", {}, None)
            with patch.object(ent.urlrequest, "urlopen", side_effect=error):
                with self.assertRaises(exception):
                    ent.PlayPurchaseVerifier._call(Request("https://play.invalid"))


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
            self.assertEqual(versions[-1], "005_defense_hardship_access")
            migrate.check_ready(connection)

    def test_legacy_revenue_is_quarantined_until_eligible_reverification(self):
        name = "revenue_upgrade_" + uuid.uuid4().hex[:10]
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'CREATE DATABASE "{name}"')
        try:
            params = dict(self.params, dbname=name)
            store = ent.EntitlementStore(lambda: psycopg.connect(**params))
            with psycopg.connect(**params) as connection:
                migrate.migrate(connection, approve_contract=True, approve_device_api=True,
                                approve_entitlements=True, approve_memory=True,
                                approve_ai_chat=True, approve_device_push=True)
                for version in (migrate.AI_SUBSCRIPTIONS, migrate.AI_SUBSCRIPTION_PRIVACY,
                                migrate.AI_SUBSCRIPTION_ACCOUNT_GUARDS):
                    migrate._apply_script(connection, version)
                connection.commit()
            for account, token in (("paid", "paid-token"), ("test", "test-token")):
                self.assertEqual(store.record_purchase(
                    account, token, ent.VerifiedPurchase(NOW, True))["state"], "purchased")
            with psycopg.connect(**params) as connection:
                migrate._apply_script(connection, migrate.PAYMENT_REVENUE_LEDGER)
                connection.execute(
                    "INSERT INTO ai_subscriptions (app, account_id, purchase_token_hash, purchase_token, "
                    "state, expires_at, auto_renewing, verified_at, verification_retry_at) "
                    "VALUES ('niknolig', 'subscriber', %s, 'subscription-token', 'active', "
                    "now() + interval '1 day', true, now(), now() + interval '1 day')",
                    (ent.token_hash("subscription-token"),))
                for token, revoked in (("subscription-token", False), ("old-refund", True)):
                    connection.execute(
                        "INSERT INTO payment_revenue_events "
                        "(event_key_hash, store, kind, source_token_hash, paid_at, verified_at, voided_at) "
                        "VALUES (%s, 'apple', 'subscription', %s, now(), now(), "
                        "CASE WHEN %s THEN now() END)",
                        (ent.token_hash(token), ent.token_hash(token), revoked))
                connection.commit()
                migrate.migrate(connection, approve_ai_subscriptions=True)
                migrate.check_ready(connection)
                rows = connection.execute(
                    "SELECT kind, voided_at IS NOT NULL, verified_at < now() - interval '1 day' "
                    "FROM payment_revenue_events ORDER BY kind, event_key_hash").fetchall()
                self.assertEqual(sum(kind == "purchase" and voided for kind, voided, _ in rows), 2)
                self.assertEqual(sum(kind == "subscription" and stale for kind, _, stale in rows), 2)
                self.assertEqual(sum(kind == "subscription" and voided for kind, voided, _ in rows), 1)
                self.assertEqual(connection.execute(
                    "SELECT verified_at < now() - interval '1 day', verification_retry_at IS NULL "
                    "FROM ai_subscriptions WHERE account_id = 'subscriber'").fetchone(), (True, True))
            self.assertEqual(store.reverification_token("paid"), "paid-token")
            self.assertEqual(store.reverification_token("test"), "test-token")
            store.mark_verified("paid", "paid-token", ent.VerifiedPurchase(NOW, True))
            store.mark_verified("test", "test-token", ent.VerifiedPurchase(NOW, False))
            store.record_purchase("test", "test-token", ent.VerifiedPurchase(NOW, False))
            store.record_purchase("new-test", "new-test-token", ent.VerifiedPurchase(NOW, False))
            store.mark_verified("new-test", "new-test-token", ent.VerifiedPurchase(NOW, False))
            store.record_purchase("new-paid", "new-paid-token", ent.VerifiedPurchase(NOW, True))
            with psycopg.connect(**params) as connection:
                rows = dict(connection.execute(
                    "SELECT source_token_hash, voided_at IS NULL FROM payment_revenue_events "
                    "WHERE kind = 'purchase'").fetchall())
                self.assertTrue(rows[ent.token_hash("paid-token")])
                self.assertFalse(rows[ent.token_hash("test-token")])
                self.assertNotIn(ent.token_hash("new-test-token"), rows)
                self.assertTrue(rows[ent.token_hash("new-paid-token")])
            self.assertEqual(store.status("paid")["state"], "purchased")
            self.assertEqual(store.status("test")["state"], "purchased")
        finally:
            with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
                admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')

    def test_trial_is_single_use_and_purchase_is_bound_to_one_account(self):
        account = "acct-" + uuid.uuid4().hex
        self.assertEqual(self.store.status(account)["state"], "trial_available")
        first = self.store.start_trial(account)
        self.assertEqual(first["state"], "trial")
        self.assertEqual(self.store.start_trial(account)["trialEndsAt"], first["trialEndsAt"])
        token = "purchase-" + uuid.uuid4().hex
        self.assertEqual(self.store.record_purchase(account, token, ent.VerifiedPurchase(NOW, True))["state"], "purchased")
        with self.assertRaises(ent.Conflict):
            self.store.record_purchase(account, "other-" + uuid.uuid4().hex, ent.VerifiedPurchase(NOW, True))
        with psycopg.connect(**self.params) as connection:
            self.assertEqual(connection.execute(
                "SELECT purchase_token FROM defense_entitlements WHERE account_id = %s",
                (account,)).fetchone()[0], token)
        with self.assertRaises(ent.Conflict):
            self.store.record_purchase("acct-" + uuid.uuid4().hex, token, ent.VerifiedPurchase(NOW, True))

    def test_revocation_removes_access_and_allows_new_purchase(self):
        account = "acct-" + uuid.uuid4().hex
        token = "purchase-" + uuid.uuid4().hex
        paid_at = NOW - timedelta(days=40)
        self.store.record_purchase(account, token, ent.VerifiedPurchase(paid_at, True))
        with psycopg.connect(**self.params) as connection:
            self.assertEqual(connection.execute(
                "SELECT purchased_at FROM defense_entitlements WHERE account_id = %s", (account,)
            ).fetchone()[0], paid_at)
        self.assertIsNone(self.store.reverification_token(account))
        with psycopg.connect(**self.params, autocommit=True) as admin:
            admin.execute("UPDATE defense_entitlements SET purchase_verified_at = now() - interval '7 hours' "
                          "WHERE account_id = %s", (account,))
        self.assertEqual(self.store.reverification_token(account), token)
        self.store.revoke(account, token)
        status = self.store.status(account)
        self.assertEqual((status["state"], status["purchaseRevoked"]), ("trial_available", True))
        self.assertEqual(self.store.record_purchase(
            account, "new-" + uuid.uuid4().hex, ent.VerifiedPurchase(NOW, True))["state"], "purchased")

    def test_ping_and_schema_drift_detection(self):
        self.store.ping()
        for statement in ("ALTER TABLE defense_entitlements DROP CONSTRAINT defense_entitlements_purchase_token_hash_key",
                          "DROP INDEX defense_entitlements_active_purchase_idx",
                          "ALTER TABLE defense_entitlements DROP CONSTRAINT defense_entitlements_trial_window"):
            with psycopg.connect(**self.params) as connection:
                connection.execute(statement)
                with self.assertRaises(RuntimeError):
                    migrate.check_ready(connection)
                connection.rollback()
        with psycopg.connect(**self.params) as connection:
            migrate.check_ready(connection)

    def test_hardship_requires_expired_trial_and_is_single_use(self):
        account = "acct-" + uuid.uuid4().hex
        with self.assertRaises(ent.Conflict):
            self.store.start_hardship(account)
        self.store.start_trial(account)
        with self.assertRaises(ent.Conflict):
            self.store.start_hardship(account)
        with psycopg.connect(**self.params, autocommit=True) as admin:
            admin.execute("UPDATE defense_entitlements SET trial_started_at = now() - interval '6 days', "
                          "trial_ends_at = now() - interval '1 day' WHERE account_id = %s", (account,))
        first = self.store.start_hardship(account)
        self.assertEqual(first["state"], "hardship")
        self.assertEqual(self.store.start_hardship(account)["hardshipEndsAt"], first["hardshipEndsAt"])
        with psycopg.connect(**self.params, autocommit=True) as admin:
            admin.execute("UPDATE defense_hardship_access SET started_at = now() - interval '49 hours', "
                          "ends_at = now() - interval '1 hour' WHERE account_id = %s", (account,))
        self.assertEqual(self.store.status(account)["state"], "expired")
        with self.assertRaises(ent.Conflict):
            self.store.start_hardship(account)

    def test_api_login_cannot_extend_or_delete_hardship_windows(self):
        import psycopg.errors
        account = "acct-" + uuid.uuid4().hex
        self.store.start_trial(account)
        with self.store._connect() as connection:
            for statement in ("UPDATE defense_hardship_access SET ends_at = ends_at", "DELETE FROM defense_hardship_access"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    connection.execute(statement)
                connection.rollback()

    def test_expired_trial_cannot_be_restarted(self):
        account = "acct-" + uuid.uuid4().hex
        self.store.start_trial(account)
        with psycopg.connect(**self.params, autocommit=True) as admin:
            admin.execute("UPDATE defense_entitlements SET trial_started_at = now() - interval '6 days', "
                          "trial_ends_at = now() - interval '1 day' WHERE account_id = %s", (account,))
        self.assertEqual(self.store.start_trial(account)["state"], "expired")


    def test_upgrade_from_pr229_003_keeps_trials_and_purchases(self):
        name = "entitlements_up_" + uuid.uuid4().hex[:10]
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'CREATE DATABASE "{name}"')
        try:
            params = dict(self.params, dbname=name)
            with psycopg.connect(**params) as connection:
                migrate.migrate(connection, approve_contract=True, approve_device_api=True)
                # Stop after 003 to reproduce the database state shipped by #229.
                migrate._apply_script(connection, migrate.ENTITLEMENTS)
                connection.execute(
                    "INSERT INTO defense_entitlements (account_id, trial_started_at, trial_ends_at, "
                    "purchase_token_hash, purchased_at) VALUES ('old', now() - interval '9 days', "
                    "now() - interval '4 days', %s, now() - interval '3 days')",
                    (ent.token_hash("old-token-0123456789"),))
                connection.execute(
                    "INSERT INTO defense_entitlements (account_id, trial_started_at, trial_ends_at) "
                    "VALUES ('trial', now(), now() + interval '5 days')")
                migrate.check_ready(connection)
                connection.commit()
                migrate.migrate(connection, approve_entitlements=True)
                migrate.check_ready(connection)
                versions = [r[0] for r in connection.execute(
                    "SELECT version FROM backend_schema_migrations ORDER BY version")]
                self.assertEqual(versions[-3:], [migrate.ENTITLEMENTS, migrate.ENTITLEMENTS_REVOCATION, migrate.HARDSHIP_ACCESS])
                row = connection.execute(
                    "SELECT purchase_token, purchase_verified_at = purchased_at, revoked_at "
                    "FROM defense_entitlements WHERE account_id = 'old'").fetchone()
                self.assertEqual(row, (None, True, None))
                self.assertEqual(connection.execute(
                    "SELECT count(*) FROM defense_entitlements").fetchone()[0], 2)
            old = ent.EntitlementStore(lambda: psycopg.connect(**params))
            self.assertEqual(old.status("old")["state"], "purchased")
            self.assertIsNone(old.reverification_token("old"))
            # A restore backfills the raw token so refunds become detectable.
            self.assertEqual(old.record_purchase(
                "old", "old-token-0123456789", ent.VerifiedPurchase(NOW, True))["state"], "purchased")
            with psycopg.connect(**params) as connection:
                self.assertEqual(connection.execute(
                    "SELECT purchase_token FROM defense_entitlements WHERE account_id = 'old'"
                ).fetchone()[0], "old-token-0123456789")
        finally:
            with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
                admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


    def test_upgrade_from_first_release_003_keeps_rows_and_records_004(self):
        name = "entitlements_leg_" + uuid.uuid4().hex[:10]
        fixture = Path(__file__).parent / "fixtures" / "003_defense_entitlements_first_release.sql"
        body = fixture.read_text(encoding="utf-8").partition("BEGIN;")[2].rpartition("COMMIT;")[0]
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'CREATE DATABASE "{name}"')
        try:
            params = dict(self.params, dbname=name)
            with psycopg.connect(**params) as connection:
                migrate.migrate(connection, approve_contract=True, approve_device_api=True)
                connection.execute(body)
                connection.execute(
                    "INSERT INTO backend_schema_migrations(version, checksum) VALUES (%s, %s)",
                    (migrate.ENTITLEMENTS, migrate.LEGACY_ENTITLEMENTS_CHECKSUM))
                connection.execute(
                    "INSERT INTO defense_entitlements (account_id, purchase_token_hash, purchase_token, "
                    "purchased_at, purchase_verified_at) VALUES ('old', %s, 'old-token-0123456789', "
                    "now(), now())", (ent.token_hash("old-token-0123456789"),))
                connection.commit()
                # Legacy 003 alone is ready, and so is the unchanged-state rerun without approval.
                migrate.check_ready(connection)
                migrate.migrate(connection)
                self.assertEqual(len(migrate._records(connection)), 4)
                migrate.migrate(connection, approve_entitlements=True)
                migrate.migrate(connection, approve_entitlements=True)
                migrate.check_ready(connection)
                self.assertEqual(
                    migrate._records(connection)[-2:],
                    [(migrate.ENTITLEMENTS_REVOCATION, migrate.checksum(migrate.ENTITLEMENTS_REVOCATION)),
                     (migrate.HARDSHIP_ACCESS, migrate.checksum(migrate.HARDSHIP_ACCESS))])
                self.assertEqual(connection.execute(
                    "SELECT count(*) FROM defense_entitlements").fetchone()[0], 1)
            store = ent.EntitlementStore(lambda: psycopg.connect(**params))
            self.assertEqual(store.status("old")["state"], "purchased")
        finally:
            with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
                admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


class PlayOAuthFailureTests(unittest.TestCase):
    def verifier(self):
        key = ("-----BEGIN PRIVATE KEY-----\n" "x\n" "-----END PRIVATE KEY-----")
        return ent.PlayPurchaseVerifier({"client_email": "a@b.c", "private_key": key}, "pkg", "prod")

    def test_token_endpoint_errors_are_unavailable_not_rejections(self):
        import urllib.error
        verifier = self.verifier()
        error = urllib.error.HTTPError("u", 400, "invalid_grant", {}, None)
        with patch.object(ent.jwt, "encode", return_value="a.b.c"), \
                patch.object(ent.urlrequest, "urlopen", side_effect=error):
            with self.assertRaises(ent.PurchaseUnavailable):
                verifier.verify("t" * 20, "acct")

    def test_purchase_endpoint_400_is_still_a_rejection(self):
        import urllib.error
        error = urllib.error.HTTPError("u", 400, "bad", {}, None)
        with patch.object(ent.urlrequest, "urlopen", side_effect=error), \
                self.assertRaises(ent.PurchaseRejected):
            ent.PlayPurchaseVerifier._call(object())


class ReadinessDeadlineTests(unittest.TestCase):
    def test_probes_share_one_deadline(self):
        import asyncio
        import asgi
        import time

        class Slow(MemoryStore):
            def ping(self):
                time.sleep(0.4)

        async def slow(*_, **__):
            await asyncio.sleep(0.4)
        app = asgi.create_app(readiness_probe=slow, environment="production")
        ent.install(app, store=Slow(), authenticate_principal=authenticate)
        with patch.object(asgi, "READINESS_DEADLINE_SECONDS", 0.6):
            started = time.monotonic()
            response = TestClient(app).get("/health/ready")
        self.assertEqual(response.status_code, 503)
        self.assertLess(time.monotonic() - started, 1.5)


class EntitlementPingBoundedTests(unittest.IsolatedAsyncioTestCase):
    class Connection:
        def __init__(self):
            self.closed = threading.Event()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.close()

        def close(self):
            self.closed.set()

        def execute(self, *_):
            return None

    async def test_ping_bounded_passes_a_connection_lease(self):
        store = ent.EntitlementStore(lambda: None)
        received = []
        store.ping = received.append

        await store.ping_bounded()

        self.assertEqual(1, len(received))
        self.assertIsNotNone(received[0])

    async def test_timeout_closes_an_attached_entitlement_connection(self):
        connection = self.Connection()
        entered_check = threading.Event()
        finish_check = threading.Event()

        def check(_):
            entered_check.set()
            finish_check.wait(timeout=2)

        store = ent.EntitlementStore(lambda: connection)
        with patch("migrate.check_entitlements_ready", side_effect=check):
            ping = asyncio.create_task(store.ping_bounded())
            self.assertTrue(await asyncio.to_thread(entered_check.wait, 1))
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(ping, timeout=0.05)
            self.assertTrue(connection.closed.is_set())
            finish_check.set()

    async def test_repeated_cancellation_closes_an_attached_connection(self):
        connection = self.Connection()
        entered_check = threading.Event()
        finish_check = threading.Event()

        def check(_):
            entered_check.set()
            finish_check.wait(timeout=2)

        store = ent.EntitlementStore(lambda: connection)
        with patch("migrate.check_entitlements_ready", side_effect=check):
            ping = asyncio.create_task(store.ping_bounded())
            self.assertTrue(await asyncio.to_thread(entered_check.wait, 1))
            ping.cancel()
            ping.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await ping
            self.assertTrue(connection.closed.is_set())
            finish_check.set()

    async def test_cancellation_closes_a_connection_that_arrives_late(self):
        connection = self.Connection()
        connecting = threading.Event()
        finish_connect = threading.Event()

        def connect():
            connecting.set()
            finish_connect.wait(timeout=2)
            return connection

        store = ent.EntitlementStore(connect)
        ping = asyncio.create_task(store.ping_bounded())
        self.assertTrue(await asyncio.to_thread(connecting.wait, 1))
        ping.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await ping
        finish_connect.set()
        self.assertTrue(await asyncio.to_thread(connection.closed.wait, 1))

    async def test_timeout_closes_a_connection_that_arrives_late(self):
        connection = self.Connection()
        connecting = threading.Event()
        finish_connect = threading.Event()

        def connect():
            connecting.set()
            finish_connect.wait(timeout=2)
            return connection

        store = ent.EntitlementStore(connect)
        ping = asyncio.create_task(store.ping_bounded())
        self.assertTrue(await asyncio.to_thread(connecting.wait, 1))
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(ping, timeout=0.05)
        finish_connect.set()
        self.assertTrue(await asyncio.to_thread(connection.closed.wait, 1))


if __name__ == "__main__":
    unittest.main()
