import io
import json
import os
import secrets
import sys
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ai_subscriptions as subs
import chat_api
import chat_store as cs
import entitlements as ent
import migrate
from ai_support import ProviderResult
from authentication import InvalidAccessToken
from device_security import SlidingWindowLimiter

ADMIN_URL = os.environ.get("BACKEND_TEST_DATABASE_URL")
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
PRODUCT = "ai_extended_monthly"
TOKEN = "s" * 32


def authenticate(token):
    kind, _, rest = token.partition(":")
    subject, _, area = rest.partition(":")
    if kind != "tok" or not subject or area not in ("niknolig", "niknolig-defense"):
        raise InvalidAccessToken
    return subject, area


def headers(app, subject):
    return {"Authorization": f"Bearer tok:{subject}:{app}"}


def play_payload(account, **overrides):
    payload = {
        "subscriptionState": "SUBSCRIPTION_STATE_ACTIVE",
        "acknowledgementState": "ACKNOWLEDGEMENT_STATE_PENDING",
        "externalAccountIdentifiers": {"obfuscatedExternalAccountId": ent.account_hash(account)},
        "lineItems": [{"productId": PRODUCT, "expiryTime": "2026-12-31T00:00:00Z",
                       "autoRenewingPlan": {"autoRenewEnabled": True}}],
    }
    payload.update(overrides)
    return payload


def verifier():
    return subs.PlaySubscriptionVerifier(
        {"client_email": "svc@example.test", "private_key": "unused"},
        {"niknolig": "com.niknolig.app", "niknolig-defense": "com.niknolig.defense"}, PRODUCT)


class ViewTests(unittest.TestCase):
    def row(self, state, days, renewing=True):
        return {"state": state, "expires_at": NOW + timedelta(days=days), "auto_renewing": renewing}

    def test_price_and_absent_subscription(self):
        view = subs.subscription_view(None, NOW)
        self.assertEqual(("none", False, "4.99", 1), (view["state"], view["active"], view["priceEuro"], view["periodMonths"]))
        play = subs.subscription_view(None, NOW, product_id=PRODUCT, package_name="com.niknolig.app")
        self.assertEqual(PRODUCT, play["productId"])

    def test_access_only_for_paid_unexpired_states(self):
        for state in ("active", "canceled", "grace"):
            self.assertTrue(subs.subscription_view(self.row(state, 3), NOW)["active"], state)
            self.assertEqual("expired", subs.subscription_view(self.row(state, -1), NOW)["state"])
            self.assertFalse(subs.subscription_view(self.row(state, -1), NOW)["active"])
        for state in ("on_hold", "expired", "revoked"):
            self.assertFalse(subs.subscription_view(self.row(state, 3), NOW)["active"], state)

    def test_cancelled_subscription_is_active_but_not_renewing(self):
        view = subs.subscription_view(self.row("canceled", 3, renewing=False), NOW)
        self.assertEqual((True, False), (view["active"], view["autoRenewing"]))

    def test_on_hold_subscription_does_not_expose_play_purchase_product(self):
        row = dict(self.row("on_hold", 3), store="apple")
        view = subs.subscription_view(
            row, NOW, product_id=PRODUCT, package_name="com.niknolig.app")
        self.assertFalse(view["active"])
        self.assertNotIn("productId", view)

    def test_manage_link_points_to_play_for_this_app_and_product(self):
        row = dict(self.row("active", 30), store="google_play")
        view = subs.subscription_view(row, NOW, product_id=PRODUCT, package_name="com.niknolig.app")
        self.assertEqual(
            f"https://play.google.com/store/account/subscriptions?sku={PRODUCT}&package=com.niknolig.app",
            view["manageUrl"])
        self.assertEqual("google_play", view["store"])

    def test_manage_link_tracks_recorded_store(self):
        row = dict(self.row("active", 30), store="apple")
        view = subs.subscription_view(row, NOW, product_id=PRODUCT, package_name="com.niknolig.app")
        self.assertEqual("https://apps.apple.com/account/subscriptions", view["manageUrl"])
        self.assertEqual("apple", view["store"])
        self.assertEqual(PRODUCT, view["productId"])
        self.assertNotIn("manageUrl", subs.subscription_view(
            None, NOW, product_id=PRODUCT, package_name="com.niknolig.app"))


class VerifierTests(unittest.TestCase):
    def fetch(self, payload, account="acct", app="niknolig", order=None):
        calls = []

        def call(request, oauth=False):
            calls.append((request.method, request.full_url))
            return order if "/orders/" in request.full_url else payload

        play = verifier()
        with patch.object(play, "_access_token", return_value="t"), patch.object(play, "_call", side_effect=call):
            return play.fetch(app, TOKEN, account), calls

    def test_valid_subscription_is_verified_without_acknowledgement(self):
        info, calls = self.fetch(play_payload("acct"))
        self.assertEqual(("active", True), (info["state"], info["auto_renewing"]))
        self.assertEqual(datetime(2026, 12, 31, tzinfo=timezone.utc), info["expires_at"])
        self.assertTrue(info["acknowledged"] is False)
        self.assertEqual(["GET"], [method for method, _ in calls])
        self.assertIn("/com.niknolig.app/purchases/subscriptionsv2/tokens/", calls[0][1])
        calls.clear()
        play = verifier()
        with patch.object(play, "_access_token", return_value="t"), patch.object(
                play, "_call", side_effect=lambda request, oauth=False: calls.append(
                    (request.method, request.full_url)) or {}):
            play.acknowledge("niknolig", TOKEN)
        self.assertIn(f"/purchases/subscriptions/{PRODUCT}/tokens/", calls[0][1])
        self.assertEqual(["POST"], [method for method, _ in calls])
        acknowledged = play_payload("acct", acknowledgementState="ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED")
        self.assertTrue(self.fetch(acknowledged)[0]["acknowledged"])

    def test_only_charged_renewals_become_payments(self):
        def item(**extra):
            return [{"productId": PRODUCT, "expiryTime": "2026-12-31T00:00:00Z",
                     "autoRenewingPlan": {"autoRenewEnabled": True}, **extra}]

        payload = play_payload("acct", startTime="2026-01-01T00:00:00Z",
                               lineItems=item(latestSuccessfulOrderId="GPA.1..2"))
        order = {"orderId": "GPA.1..2", "purchaseToken": TOKEN, "state": "PROCESSED",
                 "total": {"units": "4", "nanos": 990000000},
                 "orderHistory": {"processedEvent": {"eventTime": "2026-11-30T23:59:59-05:00"}}}
        info, calls = self.fetch(payload, order=order)
        paid = info["payment"]
        self.assertEqual("GPA.1..2", paid["order_id"])
        self.assertEqual(datetime(2026, 12, 1, 4, 59, 59, tzinfo=timezone.utc), paid["paid_at"])
        self.assertIn("/com.niknolig.app/orders/GPA.1..2", calls[1][1])
        for invalid in (None, {}, dict(order, orderId="other"), dict(order, purchaseToken="other"),
                        dict(order, state="PENDING"), dict(order, orderHistory={}),
                        dict(order, total={}), dict(order, total=None), dict(order, total={"units": "0"}),
                        dict(order, total={"units": "-1"}), dict(order, total={"nanos": -1}),
                        dict(order, total={"units": "0", "nanos": True}),
                        dict(order, orderHistory={"processedEvent": {"eventTime": "9999-12-01T00:00:00Z"}}),
                        dict(order, orderHistory={"processedEvent": {"eventTime": "2026-12-01T00:00:00"}}),
                        dict(order, orderHistory={"processedEvent": {"eventTime": "not-a-time"}})):
            self.assertIsNone(self.fetch(payload, order=invalid)[0]["payment"])
        self.assertIsNotNone(self.fetch(payload, order=dict(order, total={"nanos": 1}))[0]["payment"])
        for payload in (play_payload("acct", startTime="2026-01-01T00:00:00Z", lineItems=item()),
                        play_payload("acct", startTime="2026-01-01T00:00:00Z", testPurchase={},
                                     lineItems=item(latestSuccessfulOrderId="GPA.1")),
                        play_payload("acct", startTime="2026-01-01T00:00:00Z",
                                     lineItems=item(latestSuccessfulOrderId="GPA.1", offerPhase={"freeTrial": {}}))):
            self.assertIsNone(self.fetch(payload)[0]["payment"])

    def test_order_lookup_failure_does_not_reject_subscription(self):
        play = verifier()
        payload = play_payload("acct", lineItems=[{
            "productId": PRODUCT, "expiryTime": "2026-12-31T00:00:00Z",
            "latestSuccessfulOrderId": "GPA.1"}])
        with patch.object(play, "_access_token", return_value="t"), patch.object(
                play, "_call", side_effect=[payload, ent.PurchaseUnavailable]):
            info = play.fetch("niknolig", TOKEN, "acct")
        self.assertEqual("active", info["state"])
        self.assertIsNone(info["payment"])

    def test_voided_reads_large_complete_pages_and_paginates(self):
        play = verifier()
        requests = []
        items = [{"purchaseToken": "x" * 150, "orderId": str(i)} for i in range(500)]
        responses = [
            {"voidedPurchases": items, "tokenPagination": {"nextPageToken": "next/+"}},
            {"voidedPurchases": [{"purchaseToken": "last", "orderId": "renewal"}]},
            {"voidedPurchases": [{"purchaseToken": "sub", "orderId": "order"}]},
        ]
        def open_page(request, timeout):
            requests.append(request.full_url)
            return io.BytesIO(json.dumps(responses.pop(0)).encode())

        with patch.object(play, "_access_token", return_value="t"), patch.object(
                subs.urlrequest, "urlopen", side_effect=open_page):
            result = play.voided("niknolig", NOW)
        self.assertGreater(len(json.dumps(items)), 65536)
        self.assertEqual(502, len(result))
        self.assertEqual(("purchase", "last", "renewal"), result[-2])
        self.assertEqual(("subscription", "sub", "order"), result[-1])
        self.assertIn("token=next%2F%2B", requests[1])
        self.assertIn("type=1", requests[2])

    def test_voided_rejects_oversized_truncated_and_unbounded_pages(self):
        play = verifier()
        for raw in (b'{"voidedPurchases":[', b'{"voidedPurchases":[]}' + b" " * 100):
            with self.subTest(raw=raw), patch.object(play, "_access_token", return_value="t"), patch.object(
                    subs, "VOIDED_MAX_RESPONSE_BYTES", 64), patch.object(
                    subs.urlrequest, "urlopen", return_value=io.BytesIO(raw)):
                with self.assertRaises(ent.PurchaseUnavailable):
                    play.voided("niknolig", NOW)
        with patch.object(play, "_access_token", return_value="t"), patch.object(
                subs, "VOIDED_MAX_PAGES", 2), patch.object(
                play, "_call_voided", return_value={"tokenPagination": {"nextPageToken": "next"}}):
            with self.assertRaises(ent.PurchaseUnavailable):
                play.voided("niknolig", NOW)

    def test_foreign_wrong_product_pending_and_unknown_are_rejected(self):
        for payload in (play_payload("someone-else"),
                        play_payload("acct", lineItems=[{"productId": "other", "expiryTime": "2026-12-31T00:00:00Z"}]),
                        play_payload("acct", subscriptionState="SUBSCRIPTION_STATE_PENDING"),
                        play_payload("acct", subscriptionState="SUBSCRIPTION_STATE_UNSPECIFIED"),
                        play_payload("acct", externalAccountIdentifiers=None),
                        play_payload("acct", lineItems=[])):
            with self.assertRaises(ent.PurchaseRejected):
                self.fetch(payload)

    def test_unacknowledged_expired_subscription_is_not_acknowledged(self):
        info, calls = self.fetch(play_payload("acct", subscriptionState="SUBSCRIPTION_STATE_EXPIRED"))
        self.assertEqual(("expired", ["GET"]), (info["state"], [m for m, _ in calls]))


class ConfigurationTests(unittest.TestCase):
    def test_erasure_allows_an_unprovisioned_schema(self):
        class Connection:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def execute(self, query):
                self.query = query
                return self

            def fetchone(self):
                return (None,)

        connection = Connection()
        subs.SubscriptionStore(lambda: connection).erase("niknolig", "account")
        self.assertIn("to_regclass", connection.query)

    def test_background_workers_start_without_client_traffic(self):
        acknowledged = threading.Event()
        reverified = threading.Event()

        class Service:
            class Store:
                scanned = False

                def stale_funding_accounts(self, after, limit):
                    if self.scanned:
                        return []
                    self.scanned = True
                    return [("niknolig", "account")]

            store = Store()

            def retry_due_acknowledgements(self):
                acknowledged.set()

            def reverify_funding(self, app, account_id):
                reverified.set()

        application = FastAPI()
        subs.install(application, service=Service(), authenticate_principal=authenticate)
        with TestClient(application):
            self.assertTrue(acknowledged.wait(5))
            self.assertTrue(reverified.wait(5))

    def test_subscription_routes_are_proxied_in_both_deployments(self):
        backend = Path(__file__).resolve().parents[1]
        for filename, upstream in (("Caddyfile", "api:8000"),
                                   ("Caddyfile.staging", "127.0.0.1:8001")):
            config = (backend / filename).read_text()
            self.assertIn("@subscriptions path /v1/subscriptions/ai /v1/subscriptions/ai/purchase", config)
            self.assertIn(f"handle @subscriptions {{\n\t\treverse_proxy {upstream}", config)

    def test_routes_are_absent_without_complete_configuration(self):
        for env in ({}, {"AI_SUBSCRIPTIONS_ENABLED": "1"},
                    {"AI_SUBSCRIPTIONS_ENABLED": "1", "PLAY_AI_SUBSCRIPTION_PRODUCT_ID": "p"},
                    {"AI_SUBSCRIPTIONS_ENABLED": "1", "PLAY_AI_SUBSCRIPTION_PRODUCT_ID": "p",
                     "PLAY_SERVICE_ACCOUNT_FILE": "/nonexistent"}):
            application = FastAPI()
            self.assertFalse(subs.install_from_environment(application, env))
            self.assertEqual(404, TestClient(application).get("/v1/subscriptions/ai").status_code)

    def test_invalid_enabled_subscription_configuration_selects_basic(self):
            self.assertFalse(chat_api.subscription_checker({}, None)("niknolig", "account"))
            checker = chat_api.subscription_checker({"AI_SUBSCRIPTIONS_ENABLED": "1"}, None)
            self.assertFalse(checker("niknolig", "account"))

    def test_paid_plan_requires_a_purchase_verifier(self):
        paid = cs.ChatLimits(user_daily_calls=50)
        basic = cs.ChatLimits(user_daily_calls=5)
        service = chat_api.ChatService(store=None, provider=None, limits=paid, basic_limits=basic)
        self.assertEqual(("basic", basic), service._plan("niknolig", "account"))
        verified = chat_api.ChatService(store=None, provider=None, limits=paid, basic_limits=basic,
                                        extended=lambda app, subject: True)
        self.assertEqual(("extended", paid), verified._plan("niknolig", "account"))

    def test_basic_limits_never_exceed_the_paid_limits(self):
        paid = cs.ChatLimits()
        basic = chat_api.basic_limits_from_environment({}, paid)
        self.assertEqual((10, 15_000), (basic.user_daily_calls, basic.user_daily_cost))
        self.assertEqual(paid.global_monthly_cost, basic.global_monthly_cost)
        capped = chat_api.basic_limits_from_environment({"CHAT_BASIC_USER_DAILY_CALLS": "999"}, paid)
        self.assertEqual(paid.user_daily_calls, capped.user_daily_calls)

    def test_entitlement_price_is_4_99(self):
        self.assertEqual("4.99", ent.entitlement_status(None, NOW)["priceEuro"])


class FakeVerifier:
    def __init__(self, packages=None):
        self.packages = packages or {"niknolig": "com.niknolig.app", "niknolig-defense": "com.niknolig.defense"}
        self.calls = []
        self.outcome = None
        self.info = {"state": "active", "auto_renewing": True, "linked_token": None,
                     "expires_at": datetime.now(timezone.utc) + timedelta(days=30), "acknowledged": True}
        self.acknowledgements = []
        self.ack_outcome = None

    def fetch(self, app, token, account):
        self.calls.append((app, token, account))
        if self.outcome is not None:
            raise self.outcome
        return dict(self.info)

    def acknowledge(self, app, token):
        self.acknowledgements.append((app, token))
        if self.ack_outcome is not None:
            raise self.ack_outcome


class FakeChatProvider:
    provider_id = "local-mock"
    model_id = "fake"

    def complete(self, messages, max_tokens):
        return ProviderResult("Antwort", 40, 10)


@unittest.skipUnless(ADMIN_URL, "explicit disposable PostgreSQL test database required")
class PostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.name = "subs_" + uuid.uuid4().hex[:12]
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'CREATE DATABASE "{cls.name}"')
        params = conninfo_to_dict(ADMIN_URL)
        params["dbname"] = cls.name
        cls.params = params
        with tempfile.NamedTemporaryFile("w") as secret, psycopg.connect(**params) as connection:
            secret.write("role-password-different-from-admin")
            secret.flush()
            migrate.migrate(connection, approve_contract=True, approve_device_api=True,
                            approve_entitlements=True, approve_memory=True, approve_ai_chat=True,
                            approve_device_push=True, approve_ai_subscriptions=True,
                            device_api_secret_path=secret.name)
        role = dict(params, user="backend_device_api", host="127.0.0.1",
                    password="role-password-different-from-admin")
        cls.connect = staticmethod(lambda: psycopg.connect(**role))

    @classmethod
    def tearDownClass(cls):
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{cls.name}" WITH (FORCE)')

    def setUp(self):
        self.user = "user-" + uuid.uuid4().hex
        self.play = FakeVerifier()
        self.store = subs.SubscriptionStore(self.connect)
        self.service = subs.SubscriptionService(self.store, self.play, PRODUCT)
        application = FastAPI()
        subs.install(application, service=self.service, authenticate_principal=authenticate)
        self.client = TestClient(application)
        self.token = "tok-" + uuid.uuid4().hex

    def purchase(self, app="niknolig", subject=None, token=None, product=PRODUCT):
        return self.client.post("/v1/subscriptions/ai/purchase", headers=headers(app, subject or self.user),
                                json={"productId": product, "purchaseToken": token or self.token})

    def expire(self, app="niknolig", subject=None, **assignments):
        sets = ", ".join(f"{k} = {v}" for k, v in assignments.items())
        with psycopg.connect(**self.params, autocommit=True) as admin:
            admin.execute(f"UPDATE ai_subscriptions SET {sets} WHERE app = %s AND account_id = %s",
                          (app, subject or self.user))

    def test_migration_history_readiness_and_runtime_probe(self):
        with psycopg.connect(**self.params) as connection:
            migrate.migrate(connection, approve_contract=True, approve_device_api=True,
                            approve_entitlements=True, approve_memory=True, approve_ai_chat=True,
                            approve_device_push=True, approve_ai_subscriptions=True)
            versions = [r[0] for r in connection.execute(
                "SELECT version FROM backend_schema_migrations ORDER BY version")]
            self.assertEqual("013_defense_revenue_reverification", versions[-1])
            migrate.check_ready(connection)
        self.store.ping()
        with self.connect() as connection:
            privileges = connection.execute(
                "SELECT has_table_privilege(current_user, 'public.ai_subscriptions', 'DELETE'), "
                "has_table_privilege(current_user, 'public.ai_subscription_token_tombstones', 'DELETE'), "
                "has_table_privilege(current_user, 'public.ai_subscription_account_guards', 'UPDATE'), "
                "has_table_privilege(current_user, 'public.ai_subscription_account_guards', 'DELETE')"
            ).fetchone()
            self.assertEqual((True, False, True, False), privileges)

    def test_requires_authentication(self):
        self.assertEqual(401, self.client.get("/v1/subscriptions/ai").status_code)
        self.assertEqual(401, self.client.get("/v1/subscriptions/ai", headers={"Authorization": "Bearer x"}).status_code)
        self.assertEqual(401, self.client.post("/v1/subscriptions/ai/purchase",
                                               json={"productId": PRODUCT, "purchaseToken": TOKEN}).status_code)

    def test_purchase_is_verified_recorded_and_reported(self):
        self.assertFalse(self.client.get("/v1/subscriptions/ai", headers=headers("niknolig", self.user)).json()["active"])
        response = self.purchase()
        self.assertEqual(200, response.status_code, response.text)
        body = response.json()
        self.assertEqual((True, "active", True, "4.99"), (body["active"], body["state"], body["autoRenewing"], body["priceEuro"]))
        self.assertIn("package=com.niknolig.app", body["manageUrl"])
        self.assertEqual(("niknolig", self.token, self.user), self.play.calls[0])
        self.assertTrue(self.client.get("/v1/subscriptions/ai", headers=headers("niknolig", self.user)).json()["active"])
        self.assertEqual("google_play", body["store"])

    def test_store_specific_management_link_is_returned(self):
        import apple_billing

        apple = FakeVerifier()
        apple.product_id = PRODUCT
        self.play.product_id = PRODUCT
        multi = apple_billing.MultiStoreVerifier(self.play, apple)
        multi.packages = self.play.packages
        service = subs.SubscriptionService(self.store, multi, PRODUCT)
        application = FastAPI()
        subs.install(application, service=service, authenticate_principal=authenticate)
        client = TestClient(application)

        for store, token, expected in (
                ("apple", "apple:2000000123456789", "https://apps.apple.com/account/subscriptions"),
                ("google_play", "play-" + uuid.uuid4().hex,
                 f"https://play.google.com/store/account/subscriptions?sku={PRODUCT}&package=com.niknolig.app")):
            subject = f"{store}-{uuid.uuid4().hex}"
            response = client.post(
                "/v1/subscriptions/ai/purchase", headers=headers("niknolig", subject),
                json={"productId": PRODUCT, "purchaseToken": token})
            self.assertEqual(200, response.status_code, response.text)
            self.assertEqual((store, expected), (response.json()["store"], response.json()["manageUrl"]))

    def test_apple_purchase_cannot_double_bill_an_account_with_an_active_play_subscription(self):
        import apple_billing

        class FakeApple(FakeVerifier):
            product_id = PRODUCT

        apple = FakeApple()
        self.play.product_id = PRODUCT
        multi = apple_billing.MultiStoreVerifier(self.play, apple)
        multi.packages = self.play.packages
        service = subs.SubscriptionService(self.store, multi, PRODUCT)
        application = FastAPI()
        subs.install(application, service=service, authenticate_principal=authenticate)
        client = TestClient(application)
        self.assertEqual(200, self.purchase().status_code)
        response = client.post("/v1/subscriptions/ai/purchase", headers=headers("niknolig", self.user),
                               json={"productId": PRODUCT, "purchaseToken": "apple:2000000123456789"})
        self.assertEqual(409, response.status_code)
        self.assertEqual("apple", apple_billing.PREFIX[:-1])
        self.assertTrue(apple.calls and apple.calls[0][1].startswith("apple:"))

    def ceiling(self, policy, day=None):
        today = day or datetime.now(timezone.utc).date()
        with self.connect() as connection:
            return policy.monthly_ceiling(connection, today.replace(day=1))

    def test_monthly_ai_budget_counts_each_verified_payment_once(self):
        import ai_budget
        import payment_ledger

        policy = ai_budget.BudgetPolicy(approved_cap=10**9, base_allowance=100, revenue_share_percent=100,
                                        net_subscription=1000)
        before = self.ceiling(policy)
        order = "GPA." + uuid.uuid4().hex
        self.play.info["payment"] = {"order_id": order, "paid_at": datetime.now(timezone.utc)}
        self.assertEqual(200, self.purchase().status_code)
        self.assertEqual(before + 1000, self.ceiling(policy))
        # Re-verification, restore on another device and a repeated redeem never count the payment twice.
        self.assertEqual(200, self.purchase().status_code)
        claim = self.store.claim_stale_token("niknolig", self.user)
        self.assertIsNone(claim)
        self.expire(verified_at="now() - interval '2 hours'")
        token, revision = self.store.claim_stale_token("niknolig", self.user)
        self.assertTrue(self.store.apply_verification("niknolig", self.user, token, dict(self.play.info), revision))
        self.assertEqual(before + 1000, self.ceiling(policy))
        # A new renewal is a new payment; a payment in a past month belongs to that month only.
        self.play.info["payment"] = {"order_id": order + "..1", "paid_at": datetime.now(timezone.utc)}
        self.expire(verified_at="now() - interval '2 hours'")
        token, revision = self.store.claim_stale_token("niknolig", self.user)
        self.store.apply_verification("niknolig", self.user, token, dict(self.play.info), revision)
        self.assertEqual(before + 2000, self.ceiling(policy))
        self.assertEqual(before, self.ceiling(policy, datetime.now(timezone.utc).date() - timedelta(days=62)))
        # A refund voids exactly that payment.
        self.store.void_payment(payment_ledger.subscription_key(self.token, order + "..1"))
        self.assertEqual(before + 1000, self.ceiling(policy))
        # Refunding the whole subscription voids every payment of the token.
        self.play.outcome = ent.PurchaseRejected
        self.expire(verified_at="now() - interval '2 hours'")
        self.service.status("niknolig", self.user)
        self.assertEqual(before, self.ceiling(policy))

    def test_reverification_corrects_legacy_payment_time_without_reopening_refund(self):
        import payment_ledger

        order = "GPA." + uuid.uuid4().hex
        key = payment_ledger.subscription_key(self.token, order)
        old_time = datetime(2026, 12, 1, tzinfo=timezone.utc)
        actual_time = datetime(2026, 11, 30, 23, 58, tzinfo=timezone.utc)
        with self.connect() as connection:
            payment_ledger.record(connection, kind="subscription", purchase_token=self.token,
                                  event_key=key, paid_at=old_time)
            payment_ledger.void_event(connection, key)
            subs.record_payment(connection, self.token, {"payment": {"order_id": order, "paid_at": actual_time}})
            row = connection.execute(
                "SELECT paid_at, voided_at FROM payment_revenue_events WHERE event_key_hash = %s", (key,)
            ).fetchone()
            self.assertEqual(actual_time, row[0])
            self.assertIsNotNone(row[1])

    def test_stale_store_verification_stops_counting_revenue(self):
        import ai_budget

        policy = ai_budget.BudgetPolicy(approved_cap=10**9, base_allowance=100, revenue_share_percent=100,
                                        net_subscription=1000)
        before = self.ceiling(policy)
        self.play.info["payment"] = {"order_id": "GPA." + uuid.uuid4().hex, "paid_at": datetime.now(timezone.utc)}
        self.assertEqual(200, self.purchase().status_code)
        self.assertEqual(before + 1000, self.ceiling(policy))
        with psycopg.connect(**self.params, autocommit=True) as admin:
            admin.execute("UPDATE payment_revenue_events SET verified_at = now() - interval '2 hours'")
        self.assertEqual(100, self.ceiling(policy))

    def test_voided_google_payments_are_processed(self):
        import ai_budget
        import payment_ledger

        policy = ai_budget.BudgetPolicy(approved_cap=10**9, base_allowance=100, revenue_share_percent=100,
                                        net_subscription=1000)
        before = self.ceiling(policy)
        order = "GPA." + uuid.uuid4().hex
        self.play.info["payment"] = {"order_id": order, "paid_at": datetime.now(timezone.utc)}
        self.assertEqual(200, self.purchase().status_code)
        self.assertEqual(before + 1000, self.ceiling(policy))
        self.play.voided = lambda app, since: [("subscription", self.token, order)] if app == "niknolig" else []
        self.assertEqual(1, self.service.process_voided())
        self.assertEqual(before, self.ceiling(policy))

    def test_purchase_is_persisted_before_acknowledgement_and_acknowledgement_retries(self):
        self.play.info["acknowledged"] = False
        self.play.ack_outcome = ent.PurchaseUnavailable
        self.assertEqual(200, self.purchase().status_code)
        with psycopg.connect(**self.params) as connection:
            row = connection.execute(
                "SELECT purchase_token, acknowledged FROM ai_subscriptions WHERE app = %s AND account_id = %s",
                ("niknolig", self.user)).fetchone()
        self.assertEqual((self.token, False), row)
        self.assertEqual([("niknolig", self.token)], self.play.acknowledgements)
        self.expire(acknowledgement_retry_at="now() - interval '1 second'")
        self.play.ack_outcome = None
        self.service.status("niknolig", self.user)
        self.assertEqual(2, len(self.play.acknowledgements))
        with psycopg.connect(**self.params) as connection:
            self.assertTrue(connection.execute(
                "SELECT acknowledged FROM ai_subscriptions WHERE app = %s AND account_id = %s",
                ("niknolig", self.user)).fetchone()[0])

    def test_scheduled_acknowledgement_retries_without_client_requests(self):
        self.play.info["acknowledged"] = False
        self.play.ack_outcome = ent.PurchaseUnavailable
        self.assertEqual(200, self.purchase().status_code)
        self.expire(acknowledgement_retry_at="now() - interval '1 second'")
        self.play.ack_outcome = None
        self.service.retry_due_acknowledgements()
        self.assertEqual([("niknolig", self.token)] * 2, self.play.acknowledgements)
        with psycopg.connect(**self.params) as connection:
            self.assertTrue(connection.execute(
                "SELECT acknowledged FROM ai_subscriptions WHERE app = %s AND account_id = %s",
                ("niknolig", self.user)).fetchone()[0])

    def test_scheduled_claims_are_coalesced_across_workers(self):
        self.play.info.update(acknowledged=False, state="on_hold")
        self.play.ack_outcome = ent.PurchaseUnavailable
        self.assertEqual(200, self.purchase().status_code)
        self.expire(acknowledgement_retry_at="now() - interval '1 second'")
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda _: self.store.claim_due_acknowledgement(), range(2)))
        self.assertEqual(1, sum(claim is not None for claim in claims))
        self.assertEqual(("niknolig", self.user, self.token), next(c for c in claims if c))

    def test_concurrent_first_redemptions_for_one_account_keep_one_token(self):
        barrier = threading.Barrier(2)
        original_fetch = self.play.fetch

        tokens = ("first-token-" + uuid.uuid4().hex, "second-token-" + uuid.uuid4().hex)
        seen = set()
        seen_lock = threading.Lock()

        def wait_for_first_fetch(*args):
            with seen_lock:
                first = args[1] not in seen
                seen.add(args[1])
            result = original_fetch(*args)
            if first:
                barrier.wait(timeout=5)
            return result

        self.play.fetch = wait_for_first_fetch

        def purchase(token):
            return self.purchase(token=token).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = sorted(pool.map(purchase, tokens))
        self.assertEqual([200, 409], statuses)
        with psycopg.connect(**self.params) as connection:
            row = connection.execute(
                "SELECT purchase_token FROM ai_subscriptions WHERE app = %s AND account_id = %s",
                ("niknolig", self.user)).fetchone()
        self.assertIn(row[0], tokens)

    def test_restore_of_the_same_token_is_idempotent(self):
        self.assertEqual(200, self.purchase().status_code)
        self.assertEqual(200, self.purchase().status_code)
        with psycopg.connect(**self.params) as connection:
            count = connection.execute("SELECT count(*) FROM ai_subscriptions WHERE account_id = %s", (self.user,)).fetchone()[0]
        self.assertEqual(1, count)

    def test_rejected_or_wrong_product_grants_nothing(self):
        self.play.outcome = ent.PurchaseRejected
        self.assertEqual(402, self.purchase().status_code)
        self.assertEqual(400, self.purchase(product="other").status_code)
        self.assertEqual(400, self.client.post("/v1/subscriptions/ai/purchase", headers=headers("niknolig", self.user),
                                               json={"productId": PRODUCT, "purchaseToken": "short"}).status_code)
        self.play.outcome = ent.PurchaseUnavailable
        self.assertEqual(503, self.purchase().status_code)
        self.assertFalse(self.service.is_extended("niknolig", self.user))

    def test_one_token_can_never_unlock_a_second_account(self):
        self.assertEqual(200, self.purchase().status_code)
        other = self.purchase(subject="other-" + uuid.uuid4().hex)
        self.assertEqual(409, other.status_code)
        self.assertEqual(409, self.purchase(app="niknolig-defense", subject="d-" + uuid.uuid4().hex).status_code)

    def test_account_erasure_keeps_only_hash_tombstone(self):
        self.assertEqual(200, self.purchase().status_code)
        other_token = "defense-" + uuid.uuid4().hex
        self.assertEqual(200, self.purchase(app="niknolig-defense", token=other_token).status_code)
        self.store.erase("niknolig", self.user)
        with psycopg.connect(**self.params) as connection:
            self.assertEqual(0, connection.execute(
                "SELECT count(*) FROM ai_subscriptions WHERE app = %s AND account_id = %s",
                ("niknolig", self.user)).fetchone()[0])
            self.assertEqual(1, connection.execute(
                "SELECT count(*) FROM ai_subscription_token_tombstones WHERE purchase_token_hash = %s",
                (ent.token_hash(self.token),)).fetchone()[0])
            self.assertEqual(0, connection.execute(
                "SELECT count(*) FROM ai_subscriptions WHERE purchase_token = %s",
                (self.token,)).fetchone()[0])
            self.assertEqual(1, connection.execute(
                "SELECT count(*) FROM ai_subscriptions WHERE app = %s AND account_id = %s",
                ("niknolig-defense", self.user)).fetchone()[0])
        self.assertEqual(409, self.purchase(subject="after-delete-" + uuid.uuid4().hex).status_code)

    def test_account_erasure_blocks_an_inflight_first_redemption(self):
        token = "inflight-" + uuid.uuid4().hex
        fetching = threading.Event()
        continue_fetch = threading.Event()
        original_fetch = self.play.fetch

        def delayed_fetch(app, purchase_token, account_id):
            if purchase_token == token:
                fetching.set()
                self.assertTrue(continue_fetch.wait(5))
            return original_fetch(app, purchase_token, account_id)

        self.play.fetch = delayed_fetch
        with ThreadPoolExecutor(max_workers=1) as pool:
            redemption = pool.submit(self.service.redeem, "niknolig", self.user, token)
            self.assertTrue(fetching.wait(5))
            self.store.erase("niknolig", self.user)
            continue_fetch.set()
            with self.assertRaises(ent.Conflict):
                redemption.result(timeout=5)

        with psycopg.connect(**self.params) as connection:
            self.assertIsNone(connection.execute(
                "SELECT purchase_token FROM ai_subscriptions WHERE app = %s AND account_id = %s",
                ("niknolig", self.user)).fetchone())
            guard = connection.execute(
                "SELECT deleted_at IS NOT NULL FROM ai_subscription_account_guards "
                "WHERE app = %s AND account_hash = %s",
                ("niknolig", bytes.fromhex(ent.account_hash(self.user)))).fetchone()
        self.assertEqual((True,), guard)

    def test_stale_verification_cannot_overwrite_a_newer_terminal_result(self):
        self.assertEqual(200, self.purchase().status_code)
        self.expire(verified_at="now() - interval '2 hours'")
        token, old_revision = self.store.claim_stale_token("niknolig", self.user)
        new_revision = self.store.begin_verification("niknolig", self.user)
        expired = dict(self.play.info, state="expired",
                       expires_at=datetime.now(timezone.utc) - timedelta(days=1))
        self.assertTrue(self.store.apply_verification(
            "niknolig", self.user, token, expired, new_revision))
        self.assertFalse(self.store.apply_verification(
            "niknolig", self.user, token, self.play.info, old_revision))
        row, _ = self.store.row("niknolig", self.user)
        self.assertEqual("expired", row["state"])

    def test_second_concurrent_subscription_is_refused_but_a_linked_renewal_is_not(self):
        self.assertEqual(200, self.purchase().status_code)
        self.assertEqual(409, self.purchase(token="tok-new-" + uuid.uuid4().hex).status_code)
        new = "tok-linked-" + uuid.uuid4().hex
        self.play.info["linked_token"] = self.token
        self.assertEqual(200, self.purchase(token=new).status_code)

    def test_unlinked_replacement_requires_fresh_terminal_verification(self):
        self.assertEqual(200, self.purchase().status_code)
        self.expire(expires_at="now() - interval '1 day'")
        replacement = "replacement-" + uuid.uuid4().hex
        self.assertEqual(409, self.purchase(token=replacement).status_code)
        self.assertEqual(self.token, self.play.calls[-1][1])
        original_fetch = self.play.fetch

        def unavailable_old(app, token, account):
            if token == self.token:
                raise ent.PurchaseUnavailable
            return original_fetch(app, token, account)

        self.play.fetch = unavailable_old
        self.assertEqual(503, self.purchase(token=replacement).status_code)
        self.play.fetch = original_fetch
        self.play.info.update(state="expired", expires_at=datetime.now(timezone.utc) - timedelta(days=1))
        def expired_old(app, token, account):
            info = original_fetch(app, token, account)
            if token == replacement:
                info.update(state="active", expires_at=datetime.now(timezone.utc) + timedelta(days=30))
            return info
        self.play.fetch = expired_old
        self.assertEqual(200, self.purchase(token=replacement).status_code)

    def test_retired_old_token_allows_verified_replacement(self):
        self.assertEqual(200, self.purchase().status_code)
        replacement = "replacement-" + uuid.uuid4().hex
        original_fetch = self.play.fetch

        def retired_old(app, token, account):
            if token == self.token:
                raise ent.PurchaseRetired
            return original_fetch(app, token, account)

        self.play.fetch = retired_old
        self.assertEqual(200, self.purchase(token=replacement).status_code)
        self.assertEqual([self.token, replacement], [call[1] for call in self.play.calls])

    def test_on_hold_past_expiry_is_not_rechecked_until_hourly_refresh(self):
        self.assertEqual(200, self.purchase().status_code)
        self.expire(expires_at="now() - interval '1 minute'", verified_at="now() - interval '2 hours'")
        self.play.info.update(state="on_hold", expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
        self.play.calls.clear()
        self.service.status("niknolig", self.user)
        self.service.status("niknolig", self.user)
        self.assertEqual(1, len(self.play.calls))
        self.expire(verified_at="now() - interval '2 hours'")
        self.service.status("niknolig", self.user)
        self.assertEqual(2, len(self.play.calls))

    def test_apps_are_separate(self):
        self.assertEqual(200, self.purchase(app="niknolig").status_code)
        self.assertFalse(self.client.get("/v1/subscriptions/ai", headers=headers("niknolig-defense", self.user)).json()["active"])
        self.assertTrue(self.service.is_extended("niknolig", self.user))
        self.assertFalse(self.service.is_extended("niknolig-defense", self.user))

    def test_refund_expiry_and_cancellation_are_picked_up_by_reverification(self):
        self.assertEqual(200, self.purchase().status_code)
        self.play.calls.clear()
        self.assertTrue(self.service.is_extended("niknolig", self.user))
        self.assertEqual([], self.play.calls)  # fresh: no Play call
        self.expire(verified_at="now() - interval '2 hours'")
        self.play.info.update(state="canceled", auto_renewing=False)
        view = self.service.status("niknolig", self.user)
        self.assertEqual((True, "canceled", False), (view["active"], view["state"], view["autoRenewing"]))
        self.expire(verified_at="now() - interval '2 hours'")
        self.play.info.update(state="expired", expires_at=datetime.now(timezone.utc) - timedelta(days=1))
        self.assertFalse(self.service.is_extended("niknolig", self.user))
        self.assertEqual("expired", self.service.status("niknolig", self.user)["state"])

    def test_play_outage_keeps_only_unexpired_verified_access(self):
        self.assertEqual(200, self.purchase().status_code)
        self.expire(verified_at="now() - interval '2 hours'")
        self.play.outcome = ent.PurchaseUnavailable
        self.assertTrue(self.service.is_extended("niknolig", self.user))
        self.expire(expires_at="now() - interval '1 minute'")
        self.assertFalse(self.service.is_extended("niknolig", self.user))

    def test_play_outage_refresh_is_throttled(self):
        self.assertEqual(200, self.purchase().status_code)
        self.expire(verified_at="now() - interval '2 hours'")
        self.play.outcome = ent.PurchaseUnavailable
        self.service.status("niknolig", self.user)
        self.service.status("niknolig", self.user)
        self.assertEqual(2, len(self.play.calls))

    def test_unknown_token_at_play_revokes_access(self):
        self.assertEqual(200, self.purchase().status_code)
        self.expire(verified_at="now() - interval '2 hours'")
        self.play.outcome = ent.PurchaseRejected
        self.assertFalse(self.service.is_extended("niknolig", self.user))
        self.assertEqual("revoked", self.service.status("niknolig", self.user)["state"])

    def test_permanent_acknowledgement_rejection_refreshes_terminal_status(self):
        self.play.info["acknowledged"] = False
        self.play.ack_outcome = ent.PurchaseRejected
        original_fetch = self.play.fetch
        fetches = 0

        def expired_after_rejection(app, token, account):
            nonlocal fetches
            fetches += 1
            info = original_fetch(app, token, account)
            if fetches > 1:
                info.update(state="expired", expires_at=datetime.now(timezone.utc) - timedelta(days=1))
            return info

        self.play.fetch = expired_after_rejection
        self.assertEqual(200, self.purchase().status_code)
        self.assertEqual(2, fetches)
        with psycopg.connect(**self.params) as connection:
            row = connection.execute(
                "SELECT state, acknowledged FROM ai_subscriptions WHERE app = %s AND account_id = %s",
                ("niknolig", self.user)).fetchone()
        self.assertEqual(("expired", False), row)
        self.expire(acknowledgement_retry_at="now() - interval '1 second'")
        self.service.retry_due_acknowledgements()
        self.assertEqual(1, len(self.play.acknowledgements))

    def test_chat_uses_basic_limits_until_the_subscription_is_verified(self):
        chat_store = cs.PostgresChatStore(self.connect, secrets.token_bytes(32))
        paid = cs.ChatLimits(user_daily_calls=3)
        basic = cs.ChatLimits(user_daily_calls=1, user_daily_cost=paid.user_daily_cost)
        service = chat_api.ChatService(
            store=chat_store, provider=FakeChatProvider(), limits=paid, basic_limits=basic,
            extended=self.service.is_extended, audit=lambda *a, **k: None)
        application = FastAPI()
        chat_api.install(application, service=service, authenticate_principal=authenticate,
                         limits={"send": SlidingWindowLimiter(1000, 60), "read": SlidingWindowLimiter(1000, 60),
                                 "write": SlidingWindowLimiter(1000, 60)})
        chat = TestClient(application)

        def send():
            return chat.post("/v1/chat/messages", headers=headers("niknolig", self.user), json={
                "conversationId": str(uuid.uuid4()), "clientMessageId": str(uuid.uuid4()), "message": "Hallo"})

        first = send()
        self.assertEqual((200, "basic", 1), (first.status_code, first.json()["usage"]["plan"], first.json()["usage"]["callsLimit"]))
        self.assertEqual("DAILY_LIMIT_REACHED", send().json()["error"]["code"])
        self.assertEqual(200, self.purchase().status_code)
        upgraded = send()
        self.assertEqual((200, "extended", 3), (upgraded.status_code, upgraded.json()["usage"]["plan"],
                                                 upgraded.json()["usage"]["callsLimit"]))
        usage = chat.get("/v1/chat/usage", headers=headers("niknolig", self.user)).json()
        self.assertEqual("extended", usage["plan"])


if __name__ == "__main__":
    unittest.main()
