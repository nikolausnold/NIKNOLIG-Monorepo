import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import psycopg
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import asgi
import account_api
import device_api
import device_store
import migrate
import push
from authentication import InvalidAccessToken
from test_device_api import Phone

ADMIN_URL = os.environ.get("BACKEND_TEST_DATABASE_URL")
SECRET = b"s" * 48
TOKEN = "t" * 40


def service_account(project="demo-project"):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    return {"project_id": project, "client_email": f"push@{project}.iam.gserviceaccount.com", "private_key": pem}


class FakeResponse:
    def __init__(self, body=b"{}"):
        self._body = body

    def read(self, _limit=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class Recorder:
    """Stands in for the network: answers the OAuth grant and records every FCM request."""

    def __init__(self, fcm_error=None):
        self.requests, self.fcm_error = [], fcm_error

    def __call__(self, request, timeout):
        self.requests.append(request)
        if request.full_url == push.TOKEN_URI:
            return FakeResponse(json.dumps({"access_token": "ya29.test", "expires_in": 3600}).encode())
        if self.fcm_error:
            code, body = self.fcm_error
            raise urllib.error.HTTPError(request.full_url, code, "error", {}, io.BytesIO(json.dumps(body).encode()))
        return FakeResponse()


class FcmSenderTests(unittest.TestCase):
    def sender(self, **kw):
        recorder = Recorder(**kw)
        return push.FcmSender(service_account(), opener=recorder), recorder

    def test_sends_a_data_only_wake_up_without_content(self):
        sender, recorder = self.sender()
        self.assertEqual(sender.send(TOKEN, "message"), push.DELIVERED)
        grant, message = recorder.requests
        self.assertIn("jwt-bearer", grant.data.decode())
        self.assertEqual(message.full_url, "https://fcm.googleapis.com/v1/projects/demo-project/messages:send")
        self.assertEqual(message.get_header("Authorization"), "Bearer ya29.test")
        body = json.loads(message.data)["message"]
        self.assertEqual(body["token"], TOKEN)
        self.assertEqual(body["data"], {"type": "sync", "kind": "message"})
        self.assertNotIn("notification", body)

    def test_access_token_is_cached_between_sends(self):
        sender, recorder = self.sender()
        sender.send(TOKEN, "message")
        sender.send(TOKEN, "info")
        self.assertEqual(len(recorder.requests), 3)

    def test_dead_registrations_are_reported_and_other_failures_are_not(self):
        sender, _ = self.sender(fcm_error=(404, {"error": {}}))
        self.assertEqual(sender.send(TOKEN, "message"), push.TOKEN_INVALID)
        sender, _ = self.sender(fcm_error=(400, {"error": {"details": [{"errorCode": "UNREGISTERED"}]}}))
        self.assertEqual(sender.send(TOKEN, "message"), push.TOKEN_INVALID)
        sender, _ = self.sender(fcm_error=(400, {"error": {"details": [{"errorCode": "QUOTA"}]}}))
        self.assertEqual(sender.send(TOKEN, "message"), push.FAILED)
        sender, _ = self.sender(fcm_error=(503, {}))
        self.assertEqual(sender.send(TOKEN, "message"), push.FAILED)

    def test_rejected_access_token_is_renewed_on_next_send(self):
        sender, recorder = self.sender(fcm_error=(401, {}))
        self.assertEqual(sender.send(TOKEN, "message"), push.FAILED)
        recorder.fcm_error = None
        self.assertEqual(sender.send(TOKEN, "message"), push.DELIVERED)
        self.assertEqual(sum(r.full_url == push.TOKEN_URI for r in recorder.requests), 2)

    def test_only_valid_service_accounts_enable_an_area(self):
        with tempfile.TemporaryDirectory() as directory:
            good = Path(directory, "good.json")
            good.write_text(json.dumps(service_account()))
            foreign = Path(directory, "foreign.json")
            foreign.write_text(json.dumps({**service_account(), "token_uri": "https://evil.example/token"}))
            senders = push.senders_from_environment({
                "PUSH_FCM_NIKNOLIG_SERVICE_ACCOUNT_FILE": str(good),
                "PUSH_FCM_DEFENSE_SERVICE_ACCOUNT_FILE": str(foreign),
            })
            self.assertEqual(set(senders), {"niknolig"})
            self.assertEqual(push.senders_from_environment({"PUSH_FCM_DEFENSE_SERVICE_ACCOUNT_FILE": os.devnull}), {})
            self.assertEqual(push.senders_from_environment({}), {})

    def test_invalid_private_keys_disable_only_the_affected_area(self):
        account = service_account()
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        invalid_keys = [
            "not a private key",
            key.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode(),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.BestAvailableEncryption(b"password")).decode(),
            ec.generate_private_key(ec.SECP256R1()).private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption()).decode(),
        ]
        with tempfile.TemporaryDirectory() as directory:
            good = Path(directory, "good.json")
            bad = Path(directory, "bad.json")
            good.write_text(json.dumps(account))
            for invalid in invalid_keys:
                with self.subTest(key=invalid[:30]):
                    bad.write_text(json.dumps({**account, "private_key": invalid}))
                    with self.assertRaises(push.PushConfigurationError):
                        push._load_service_account(bad)
                    senders = push.senders_from_environment({
                        "PUSH_FCM_NIKNOLIG_SERVICE_ACCOUNT_FILE": str(good),
                        "PUSH_FCM_DEFENSE_SERVICE_ACCOUNT_FILE": str(bad),
                    })
                    self.assertEqual(set(senders), {"niknolig"})


class RecordingSender:
    def __init__(self, outcome=push.DELIVERED):
        self.calls, self.outcome, self.event = [], outcome, threading.Event()

    def send(self, token, kind):
        self.calls.append((token, kind))
        self.event.set()
        return self.outcome


@unittest.skipUnless(ADMIN_URL, "explicit disposable PostgreSQL test database required")
class DevicePushTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.name = "device_push_" + uuid.uuid4().hex[:12]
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
                            approve_device_push=True, device_api_secret_path=secret.name)
        cls.role = dict(params, user="backend_device_api", host="127.0.0.1",
                        password="role-password-different-from-admin")

    @classmethod
    def tearDownClass(cls):
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{cls.name}" WITH (FORCE)')

    def setUp(self):
        self.senders = {"niknolig": RecordingSender(), "niknolig-defense": RecordingSender()}
        self.client = self.make_client(self.senders)

    def make_client(self, senders, admin=None):
        def principal(token):
            kind, _, rest = token.partition(":")
            sub, _, area = rest.partition(":")
            if kind != "principal" or not sub or area not in ("niknolig", "niknolig-defense"):
                raise InvalidAccessToken
            return sub, area

        store = device_store.DeviceStore(lambda: psycopg.connect(**self.role), SECRET, senders)
        self.store = store
        application = asgi.create_app(readiness_probe=lambda *_: None, environment="production")
        device_api.install(application, store=store, secret=SECRET, authenticate_principal=principal)
        if admin is not None:
            account_api.install(application, store=store, authenticate_principal=principal, admin=admin)
        return TestClient(application)

    def phone(self, area, sub=None):
        return Phone(self.client, area, sub or f"user-{uuid.uuid4()}", "Phone")

    def link(self, a, b):
        with patch.dict(self.store._push_senders, {}, clear=True):
            pairing = a.post("/v1/pairings").json()
            self.assertEqual(b.post("/v1/pairings/claim", {"code": pairing["code"]}).status_code, 200)
            a.post(f"/v1/pairings/{pairing['pairingId']}/confirm")
            return b.post(f"/v1/pairings/{pairing['pairingId']}/confirm").json()["linkId"]

    def token_row(self, phone):
        with psycopg.connect(**self.params) as connection:
            return connection.execute(
                "SELECT app_area, token FROM device_push_tokens WHERE device_id = %s", (phone.device_id,)).fetchone()

    def wait(self, sender):
        self.assertTrue(sender.event.wait(5), "no push was sent")

    def test_migration_history_and_runtime_probe(self):
        with psycopg.connect(**self.params) as connection:
            versions = [r[0] for r in connection.execute("SELECT version FROM backend_schema_migrations ORDER BY version")]
            self.assertEqual("008_device_push", versions[-1])
            migrate.check_ready(connection)
        with psycopg.connect(**self.role) as connection:
            migrate.check_device_api_ready(connection)

    def test_registration_is_per_device_validated_and_replaceable(self):
        phone = self.phone("niknolig")
        self.assertEqual(self.client.put("/v1/devices/me/push", json={"token": TOKEN}).status_code, 401)
        self.assertEqual(phone.put("/v1/devices/me/push", {"token": "short"}).status_code, 400)
        self.assertEqual(
            phone.put("/v1/devices/me/push", {"token": "t" * (device_api.MAX_PUSH_TOKEN_LENGTH + 1)}).status_code,
            400)
        self.assertEqual(phone.put("/v1/devices/me/push", {"token": TOKEN, "extra": 1}).status_code, 400)
        max_token = "t" * device_api.MAX_PUSH_TOKEN_LENGTH
        self.assertEqual(phone.put("/v1/devices/me/push", {"token": max_token}).status_code, 200)
        self.assertEqual(self.token_row(phone), ("niknolig", max_token))
        self.assertEqual(phone.put("/v1/devices/me/push", {"token": TOKEN}).status_code, 200)
        self.assertEqual(self.token_row(phone), ("niknolig", TOKEN))
        self.assertEqual(phone.put("/v1/devices/me/push", {"token": "n" * 40}).status_code, 200)
        self.assertEqual(self.token_row(phone), ("niknolig", "n" * 40))
        self.assertEqual(phone.delete("/v1/devices/me/push").status_code, 200)
        self.assertIsNone(self.token_row(phone))

    def test_a_token_moves_to_the_latest_installation(self):
        first, second = self.phone("niknolig"), self.phone("niknolig")
        token = "m" * 40
        first.put("/v1/devices/me/push", {"token": token})
        second.put("/v1/devices/me/push", {"token": token})
        self.assertIsNone(self.token_row(first))
        self.assertEqual(self.token_row(second), ("niknolig", token))

    def test_concurrent_token_transfers_are_serialized(self):
        first, second = self.phone("niknolig"), self.phone("niknolig")
        token = "c" * 40
        with psycopg.connect(**self.params) as lock, ThreadPoolExecutor(max_workers=2) as pool:
            lock.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (device_store.PUSH_TOKEN_TRANSFER_LOCK,))
            futures = [pool.submit(phone.put, "/v1/devices/me/push", {"token": token})
                       for phone in (first, second)]
            try:
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    with psycopg.connect(**self.params) as observer:
                        waiting = observer.execute(
                            "SELECT count(*) FROM pg_stat_activity WHERE datname = %s "
                            "AND wait_event = 'advisory' AND query LIKE 'SELECT pg_advisory_xact_lock%%'",
                            (self.name,)).fetchone()[0]
                    if waiting == 2:
                        break
                    time.sleep(0.05)
                self.assertEqual(waiting, 2)
            finally:
                lock.commit()
            self.assertEqual([future.result().status_code for future in futures], [200, 200])
        rows = [self.token_row(phone) for phone in (first, second)]
        self.assertEqual(rows.count(("niknolig", token)), 1)
        self.assertEqual(rows.count(None), 1)

    def test_concurrent_crossed_token_transfers_preserve_both_registrations(self):
        first, second = self.phone("niknolig"), self.phone("niknolig")
        first_token, second_token = "a" * 40, "b" * 40
        first.put("/v1/devices/me/push", {"token": first_token})
        second.put("/v1/devices/me/push", {"token": second_token})

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = (
                pool.submit(first.put, "/v1/devices/me/push", {"token": second_token}),
                pool.submit(second.put, "/v1/devices/me/push", {"token": first_token}),
            )
            self.assertEqual([future.result(timeout=5).status_code for future in futures], [200, 200])

        self.assertEqual(self.token_row(first), ("niknolig", second_token))
        self.assertEqual(self.token_row(second), ("niknolig", first_token))

    def test_registration_is_refused_for_an_app_without_push_configuration(self):
        client = self.make_client({"niknolig": RecordingSender()})
        defense = Phone(client, "niknolig-defense", f"user-{uuid.uuid4()}", "Phone")
        response = defense.put("/v1/devices/me/push", {"token": TOKEN})
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (503, "PUSH_UNAVAILABLE"))
        self.assertIsNone(self.token_row(defense))

    def test_a_peer_event_wakes_only_the_recipient_in_its_own_app_without_content(self):
        phone = self.phone("niknolig")
        defense = self.phone("niknolig-defense")
        link = self.link(phone, defense)
        phone.put("/v1/devices/me/push", {"token": "p" * 40})
        defense.put("/v1/devices/me/push", {"token": "d" * 40})
        granted = phone.post(f"/v1/links/{link}/grants", {"scope": "alerts:send", "ttlSeconds": 600})
        self.assertEqual(granted.status_code, 201)
        self.wait(self.senders["niknolig-defense"])
        self.senders["niknolig-defense"].event.clear()
        self.assertEqual(self.senders["niknolig"].calls, [])
        sent = defense.post("/v1/events", {"kind": "message", "detail": "geheim", "linkId": link})
        self.assertEqual(sent.status_code, 201, sent.text)
        self.wait(self.senders["niknolig"])
        self.assertEqual(self.senders["niknolig"].calls, [("p" * 40, "message")])
        self.assertNotIn("geheim", json.dumps(self.senders["niknolig"].calls))
        self.assertTrue(all(token == "d" * 40 for token, _ in self.senders["niknolig-defense"].calls))

    def test_own_events_never_wake_the_device_itself(self):
        phone = self.phone("niknolig")
        phone.put("/v1/devices/me/push", {"token": "o" * 40})
        phone.post("/v1/events", {"kind": "info", "detail": "own"})
        phone.put("/v1/status", {"state": "ok", "detail": "fine"})
        self.assertFalse(self.senders["niknolig"].event.wait(0.5))

    def test_link_revocation_only_wakes_the_peer(self):
        initiator, peer = self.phone("niknolig"), self.phone("niknolig-defense")
        link = self.link(initiator, peer)
        initiator.put("/v1/devices/me/push", {"token": "i" * 40})
        peer.put("/v1/devices/me/push", {"token": "p" * 40})

        self.assertEqual(initiator.delete(f"/v1/links/{link}").status_code, 200)
        self.wait(self.senders["niknolig-defense"])
        self.assertEqual(self.senders["niknolig"].calls, [])
        self.assertEqual(self.senders["niknolig-defense"].calls, [("p" * 40, "link_revoked")])

    def test_a_dead_registration_is_removed_after_delivery_fails(self):
        self.senders["niknolig"].outcome = push.TOKEN_INVALID
        phone, other = self.phone("niknolig"), self.phone("niknolig-defense")
        link = self.link(phone, other)
        phone.put("/v1/devices/me/push", {"token": "x" * 40})
        other.post(f"/v1/links/{link}/grants", {"scope": "alerts:send", "ttlSeconds": 600})
        self.wait(self.senders["niknolig"])
        for _ in range(50):
            if self.token_row(phone) is None:
                break
            threading.Event().wait(0.1)
        self.assertIsNone(self.token_row(phone))

    def test_revoking_a_device_deletes_its_registration(self):
        phone = self.phone("niknolig")
        phone.put("/v1/devices/me/push", {"token": "r" * 40})
        self.assertEqual(phone.delete(f"/v1/devices/{phone.device_id}").status_code, 200)
        self.assertIsNone(self.token_row(phone))

    def test_registration_cannot_survive_concurrent_device_revocation(self):
        phone, peer = self.phone("niknolig"), self.phone("niknolig-defense")
        self.link(phone, peer)
        token = "v" * 40
        phone.put("/v1/devices/me/push", {"token": token})

        revocation_paused = threading.Event()
        resume_revocation = threading.Event()
        registration_started = threading.Event()
        revoke_link_rows = self.store._revoke_link_rows
        set_push_token = self.store.set_push_token

        def pause_after_token_deletion(cur, link_id):
            revocation_paused.set()
            if not resume_revocation.wait(2):
                raise TimeoutError("test did not resume device revocation")
            revoke_link_rows(cur, link_id)

        def observe_registration(device_id, value):
            registration_started.set()
            return set_push_token(device_id, value)

        with patch.object(self.store, "_revoke_link_rows", side_effect=pause_after_token_deletion), \
                patch.object(self.store, "set_push_token", side_effect=observe_registration):
            with ThreadPoolExecutor(max_workers=2) as pool:
                revocation = pool.submit(phone.delete, f"/v1/devices/{phone.device_id}")
                self.assertTrue(revocation_paused.wait(2), "revocation did not reach token deletion")
                registration = pool.submit(phone.put, "/v1/devices/me/push", {"token": token})
                self.assertTrue(registration_started.wait(2), "registration did not start")
                self.assertFalse(registration.done(), "registration was not blocked by revocation")
                resume_revocation.set()
                self.assertEqual(revocation.result(timeout=5).status_code, 200)
                self.assertEqual(registration.result(timeout=5).status_code, 404)

        self.assertIsNone(self.token_row(phone))

    def test_account_erasure_wakes_linked_devices_even_if_admin_deletion_fails(self):
        class Admin:
            def delete_user(self, principal):
                raise account_api.AccountAdminError

        self.client = self.make_client(self.senders, admin=Admin())
        phone, peer = self.phone("niknolig"), self.phone("niknolig-defense")
        self.link(phone, peer)
        peer.put("/v1/devices/me/push", {"token": "e" * 40})
        response = self.client.request(
            "DELETE", "/v1/account", json={"confirm": "DELETE_ACCOUNT"},
            headers={"Authorization": "Bearer " + f"principal:{phone.sub}:{phone.area}"})
        self.assertEqual(response.status_code, 503)
        self.wait(self.senders["niknolig-defense"])
        self.assertEqual(self.senders["niknolig-defense"].calls, [("e" * 40, "link_revoked")])


if __name__ == "__main__":
    unittest.main()
