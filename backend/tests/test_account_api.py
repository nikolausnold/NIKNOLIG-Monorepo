import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import account_api

ISSUER = "https://abcdefgh.supabase.co/auth/v1"
USER = "6f1f7a52-6a52-4a39-9c2c-0d7a4a1d5f10"


class Response:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class SupabaseAdminTests(unittest.TestCase):
    def admin(self, outcome):
        calls = []

        def opener(request, timeout):
            calls.append((request, timeout))
            if isinstance(outcome, Exception):
                raise outcome
            return Response(outcome)

        return account_api.SupabaseAdmin(ISSUER, "service-key", opener), calls

    def test_deletes_the_user_with_the_service_key(self):
        admin, calls = self.admin(200)
        admin.delete_user(USER)
        request, timeout = calls[0]
        self.assertEqual(request.full_url, f"{ISSUER}/admin/users/{USER}")
        self.assertEqual(request.get_method(), "DELETE")
        self.assertEqual(request.get_header("Authorization"), "Bearer service-key")
        self.assertLessEqual(timeout, 10)

    def test_missing_user_counts_as_deleted_but_other_failures_do_not(self):
        http = lambda code: urllib.error.HTTPError(ISSUER, code, "x", {}, None)
        self.admin(http(404))[0].delete_user(USER)
        for outcome in (http(500), http(401), OSError("down")):
            with self.assertRaises(account_api.AccountAdminError):
                self.admin(outcome)[0].delete_user(USER)

    def test_rejects_non_uuid_user_and_unsafe_configuration(self):
        with self.assertRaises(ValueError):
            self.admin(200)[0].delete_user("../users")
        with self.assertRaises(ValueError):
            account_api.SupabaseAdmin("http://abcdefgh.supabase.co/auth/v1", "key")
        with self.assertRaises(ValueError):
            account_api.SupabaseAdmin(ISSUER, "")


class AccountDeletionTests(unittest.TestCase):
    def test_cleanup_is_wired_even_when_subscriptions_are_disabled(self):
        class Store:
            _connect = object()

        application = FastAPI()
        application.state.device_store = Store()
        with patch.object(account_api, "area_auth_settings", return_value=None), \
                patch.object(account_api.device_api, "principal_authenticator_from_env", return_value=object()), \
                patch.object(account_api, "install") as install:
            self.assertTrue(account_api.install_from_environment(application, {}))
        cleanup = install.call_args.kwargs["subscription_store"]
        self.assertIs(cleanup._connect, application.state.device_store._connect)

    def test_cleanup_failure_prevents_user_deletion(self):
        deleted = []

        class Store:
            def erase_principal(self, area, principal):
                pass

        class SubscriptionStore:
            def erase(self, area, principal):
                raise RuntimeError("database unavailable")

        class Admin:
            def delete_user(self, principal):
                deleted.append(principal)

        application = FastAPI()
        account_api.install(
            application, store=Store(), authenticate_principal=lambda token: ("account-1", "niknolig"),
            admin=Admin(), subscription_store=SubscriptionStore())
        response = TestClient(application).request(
            "DELETE", "/v1/account", headers={"Authorization": "Bearer " + "test-token"},
            json={"confirm": account_api.CONFIRMATION})
        self.assertEqual(503, response.status_code)
        self.assertEqual([], deleted)

    def test_subscription_data_is_erased_before_user_deletion(self):
        order = []

        class Store:
            def erase_principal(self, area, principal):
                order.append(("account-data", area, principal))

        class SubscriptionStore:
            def erase(self, area, principal):
                order.append(("subscription", area, principal))

        class Admin:
            def delete_user(self, principal):
                order.append(("user", principal))

        application = FastAPI()
        account_api.install(
            application, store=Store(), authenticate_principal=lambda token: ("account-1", "niknolig"),
            admin=Admin(), subscription_store=SubscriptionStore())
        response = TestClient(application).request(
            "DELETE",
            "/v1/account", headers={"Authorization": "Bearer " + "test-token"},
            json={"confirm": account_api.CONFIRMATION})
        self.assertEqual(200, response.status_code)
        self.assertEqual([
            ("account-data", "niknolig", "account-1"),
            ("subscription", "niknolig", "account-1"),
            ("user", "account-1"),
        ], order)


class RecordingStore:
    def __init__(self):
        self.calls = []

    def export_principal(self, area, principal):
        self.calls.append(("export", area, principal))
        return []

    def erase_principal(self, area, principal):
        self.calls.append(("erase", area, principal))


class RecordingAdmin:
    def __init__(self, failures=0):
        self.deleted = []
        self.failures = failures

    def delete_user(self, principal):
        if self.failures:
            self.failures -= 1
            raise account_api.AccountAdminError
        self.deleted.append(principal)


def synthetic_authenticator(token):
    """Maps synthetic tokens to (principal, area); anything else behaves like an invalid token."""
    accounts = {"token-nik": ("nik-user", "niknolig"), "token-def": ("def-user", "niknolig-defense")}
    if token == "token-down":
        raise account_api.AuthenticationUnavailable
    if token == "token-mismatch":
        raise account_api.AppAreaMismatch
    if token not in accounts:
        raise account_api.InvalidAccessToken
    return accounts[token]


class AccountRouteTests(unittest.TestCase):
    def client(self, admin=None, limits=None, store=None):
        self.store = store or RecordingStore()
        application = FastAPI()
        account_api.install(application, store=self.store, authenticate_principal=synthetic_authenticator,
                            admin=admin, limits=limits)
        return TestClient(application)

    @staticmethod
    def bearer(token):
        return {"Authorization": "Bearer " + token}

    def delete(self, client, token="token-nik", confirm=account_api.CONFIRMATION):
        return client.request("DELETE", "/v1/account", headers=self.bearer(token), json={"confirm": confirm})

    def test_session_failures_never_reach_the_data_and_do_not_disclose_the_reason(self):
        client = self.client(admin=RecordingAdmin())
        for headers in ({}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer "},
                        self.bearer("token-unknown"), self.bearer("token-mismatch")):
            with self.subTest(headers=headers):
                for response in (client.get("/v1/account/export", headers=headers),
                                 client.request("DELETE", "/v1/account", headers=headers,
                                                json={"confirm": account_api.CONFIRMATION})):
                    self.assertEqual(401, response.status_code)
                    self.assertEqual("UNAUTHENTICATED", response.json()["error"]["code"])
        self.assertEqual([], self.store.calls)

    def test_authentication_outage_is_reported_as_unavailable_not_as_sign_out(self):
        client = self.client(admin=RecordingAdmin())
        self.assertEqual(503, client.get("/v1/account/export", headers=self.bearer("token-down")).status_code)
        self.assertEqual(503, self.delete(client, "token-down").status_code)
        self.assertEqual([], self.store.calls)

    def test_export_is_limited_to_the_area_and_account_of_the_token(self):
        client = self.client()
        nik = client.get("/v1/account/export", headers=self.bearer("token-nik")).json()
        defense = client.get("/v1/account/export", headers=self.bearer("token-def")).json()
        self.assertEqual(("niknolig", "nik-user"), (nik["app"], nik["account"]["id"]))
        self.assertEqual(("niknolig-defense", "def-user"), (defense["app"], defense["account"]["id"]))
        self.assertEqual([("export", "niknolig", "nik-user"), ("export", "niknolig-defense", "def-user")],
                         self.store.calls)

    def test_export_failure_is_unavailable_without_details(self):
        class Broken(RecordingStore):
            def export_principal(self, area, principal):
                raise RuntimeError("secret database detail")

        response = self.client(store=Broken()).get("/v1/account/export", headers=self.bearer("token-nik"))
        self.assertEqual(503, response.status_code)
        self.assertNotIn("secret", response.text)

    def test_export_is_rate_limited_per_account(self):
        limits = {"export": account_api.sec.SlidingWindowLimiter(1, 3600),
                  "delete": account_api.sec.SlidingWindowLimiter(5, 3600)}
        client = self.client(limits=limits)
        self.assertEqual(200, client.get("/v1/account/export", headers=self.bearer("token-nik")).status_code)
        self.assertEqual(429, client.get("/v1/account/export", headers=self.bearer("token-nik")).status_code)
        self.assertEqual(200, client.get("/v1/account/export", headers=self.bearer("token-def")).status_code)

    def test_deletion_requires_explicit_confirmation_and_erases_nothing_without_it(self):
        admin = RecordingAdmin()
        client = self.client(admin=admin)
        for confirm in ("", "delete_account", "YES"):
            self.assertEqual(400, self.delete(client, confirm=confirm).status_code)
        self.assertEqual(422, client.request("DELETE", "/v1/account", headers=self.bearer("token-nik"),
                                             json={"confirm": 1}).status_code)
        self.assertEqual([], self.store.calls)
        self.assertEqual([], admin.deleted)

    def test_deletion_is_unavailable_without_an_admin_for_that_area(self):
        self.assertEqual(503, self.delete(self.client(admin=None)).status_code)
        client = self.client(admin={"niknolig-defense": RecordingAdmin()})
        response = self.delete(client, "token-nik")
        self.assertEqual("ACCOUNT_DELETION_UNAVAILABLE", response.json()["error"]["code"])
        self.assertEqual([], self.store.calls)

    def test_deletion_uses_only_the_admin_and_data_of_the_tokens_app(self):
        nik_admin, defense_admin = RecordingAdmin(), RecordingAdmin()
        client = self.client(admin={"niknolig": nik_admin, "niknolig-defense": defense_admin})
        self.assertEqual({"status": "deleted"}, self.delete(client, "token-def").json())
        self.assertEqual([("erase", "niknolig-defense", "def-user")], self.store.calls)
        self.assertEqual(["def-user"], defense_admin.deleted)
        self.assertEqual([], nik_admin.deleted)

    def test_failed_supabase_deletion_can_be_repeated_until_it_succeeds(self):
        admin = RecordingAdmin(failures=1)
        client = self.client(admin=admin)
        first = self.delete(client)
        self.assertEqual(503, first.status_code)
        self.assertEqual([], admin.deleted)
        self.assertEqual(200, self.delete(client).status_code)
        self.assertEqual(["nik-user"], admin.deleted)
        self.assertEqual([("erase", "niknolig", "nik-user")] * 2, self.store.calls)

    def test_deletion_is_rate_limited(self):
        limits = {"export": account_api.sec.SlidingWindowLimiter(6, 3600),
                  "delete": account_api.sec.SlidingWindowLimiter(1, 3600)}
        client = self.client(admin=RecordingAdmin(), limits=limits)
        self.assertEqual(200, self.delete(client).status_code)
        self.assertEqual(429, self.delete(client).status_code)


class AccountEnvironmentTests(unittest.TestCase):
    NIK = "https://niknolig-proj.supabase.co/auth/v1"
    DEF = "https://defense-proj.supabase.co/auth/v1"

    def configure(self, environ, read_secret):
        class Store:
            _connect = object()

        application = FastAPI()
        application.state.device_store = Store()
        with patch.object(account_api.device_api, "principal_authenticator_from_env", return_value=object()), \
                patch.object(account_api, "install") as install, \
                patch("database.read_secret", side_effect=read_secret):
            self.assertTrue(account_api.install_from_environment(application, environ))
        return install.call_args.kwargs["admin"]

    @staticmethod
    def auth(prefix, issuer):
        return {f"{prefix}AUTH_ISSUER": issuer, f"{prefix}AUTH_JWKS_URL": issuer + "/.well-known/jwks.json",
                f"{prefix}AUTH_AUDIENCE": "authenticated"}

    def test_each_app_gets_an_admin_bound_to_its_own_supabase_project_and_key(self):
        environ = {**self.auth("NIKNOLIG_", self.NIK), **self.auth("DEFENSE_", self.DEF),
                   "NIKNOLIG_ACCOUNT_ADMIN_KEY_FILE": "/run/nik", "DEFENSE_ACCOUNT_ADMIN_KEY_FILE": "/run/def"}
        admin = self.configure(environ, lambda path: {"/run/nik": "nik-key", "/run/def": "def-key"}[path])
        self.assertEqual({"niknolig", "niknolig-defense"}, set(admin))
        self.assertEqual((self.NIK, "nik-key"), (admin["niknolig"]._base, admin["niknolig"]._key))
        self.assertEqual((self.DEF, "def-key"), (admin["niknolig-defense"]._base, admin["niknolig-defense"]._key))

    def test_deletion_stays_disabled_for_an_app_without_its_own_admin_key(self):
        environ = {**self.auth("NIKNOLIG_", self.NIK), **self.auth("DEFENSE_", self.DEF),
                   "DEFENSE_ACCOUNT_ADMIN_KEY_FILE": "/run/def"}
        admin = self.configure(environ, lambda path: "def-key")
        self.assertEqual({"niknolig-defense"}, set(admin))

    def test_unreadable_or_empty_key_disables_only_that_app(self):
        def read(path):
            if path == "/run/nik":
                raise OSError("missing")
            return ""

        environ = {**self.auth("NIKNOLIG_", self.NIK), **self.auth("DEFENSE_", self.DEF),
                   "NIKNOLIG_ACCOUNT_ADMIN_KEY_FILE": "/run/nik", "DEFENSE_ACCOUNT_ADMIN_KEY_FILE": "/run/def"}
        self.assertEqual({}, self.configure(environ, read))


if __name__ == "__main__":
    unittest.main()
