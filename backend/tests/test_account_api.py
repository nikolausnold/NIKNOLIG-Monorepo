import sys
import unittest
import urllib.error
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
