"""End-to-end device link tests: two independent HTTP clients against a live server and PostgreSQL.

Unlike test_device_api (in-process TestClient), every request here crosses a real TCP socket. The two clients
share no state besides the server, mirroring two physical devices, and the server is restarted mid-test to
cover automatic reconnection. Account-token verification is replaced by a deterministic principal verifier
(JWT validation has its own tests); everything else is the production code path.
"""
import os
import socket
import sys
import threading
import time
import unittest
import uuid
from pathlib import Path

import httpx
import psycopg
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import asgi
import device_api
import device_security as sec
import device_store
import migrate
from authentication import InvalidAccessToken

SECRET = b"e" * 48
ADMIN_URL = os.environ.get("BACKEND_TEST_DATABASE_URL")


def principal(token):
    kind, _, rest = token.partition(":")
    sub, _, area = rest.partition(":")
    if kind != "principal" or not sub or area not in ("niknolig", "niknolig-defense"):
        raise InvalidAccessToken
    return sub, area


class LiveServer:
    def __init__(self, store, port):
        application = asgi.create_app(readiness_probe=lambda *_: None, environment="production")
        device_api.install(application, store=store, secret=SECRET, authenticate_principal=principal)
        self.server = uvicorn.Server(uvicorn.Config(application, host="127.0.0.1", port=port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self):
        self.thread.start()
        deadline = time.time() + 10
        while not self.server.started:
            if time.time() > deadline:
                raise RuntimeError("server did not start")
            time.sleep(0.05)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(10)


class Device:
    """Independent client: own HTTP connection pool, own Ed25519 key, own session state."""

    def __init__(self, base_url, area, account):
        self.http = httpx.Client(base_url=base_url, timeout=10)
        self.area, self.account = area, account
        self.key = Ed25519PrivateKey.generate()
        self.access = self.refresh_token = self.device_id = None

    def register(self):
        installation = str(uuid.uuid4())
        public = self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        response = self.http.post("/v1/devices", headers={"Authorization": f"Bearer principal:{self.account}:{self.area}"}, json={
            "installationId": installation, "publicKey": sec.b64url_encode(public),
            "proof": sec.b64url_encode(self.key.sign(sec.registration_message(self.area, installation, self.account))),
            "displayName": f"e2e-{self.area}"})
        assert response.status_code == 201, response.text
        self.device_id = response.json()["id"]
        self.open_session()

    def open_session(self):
        nonce = self.http.post(f"/v1/devices/{self.device_id}/challenge").json()["nonce"]
        signature = sec.b64url_encode(self.key.sign(sec.session_message(self.device_id, nonce)))
        response = self.http.post(f"/v1/devices/{self.device_id}/session", json={"nonce": nonce, "signature": signature})
        assert response.status_code == 201, response.text
        self.access, self.refresh_token = response.json()["accessToken"], response.json()["refreshToken"]

    def refresh(self):
        response = self.http.post("/v1/sessions/refresh", json={"refreshToken": self.refresh_token})
        if response.status_code == 200:
            self.access, self.refresh_token = response.json()["accessToken"], response.json()["refreshToken"]
        return response.status_code

    def request(self, method, path, body=None):
        """Mirrors the Android client: a 401 triggers refresh, then a fresh challenge session, then one retry."""
        for attempt in range(3):
            response = self.http.request(method, path, json=body, headers={"Authorization": f"Bearer {self.access}"})
            if response.status_code != 401:
                return response
            if attempt == 0 and self.refresh() == 200:
                continue
            self.open_session()
        return response

    def close(self):
        self.http.close()


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@unittest.skipUnless(ADMIN_URL, "explicit disposable PostgreSQL test database required")
class TwoClientEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.name = "device_e2e_" + uuid.uuid4().hex[:12]
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'CREATE DATABASE "{cls.name}"')
        params = psycopg.conninfo.conninfo_to_dict(ADMIN_URL)
        params["dbname"] = cls.name
        with psycopg.connect(**params) as connection:
            migrate.migrate(connection, approve_contract=True, approve_device_api=True)
        cls.store = device_store.DeviceStore(lambda: psycopg.connect(**params), SECRET)
        cls.port = free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{cls.name}" WITH (FORCE)')

    def setUp(self):
        self.server = LiveServer(self.store, self.port)
        self.server.start()
        self.addCleanup(lambda: self.server.stop())
        self.app = Device(self.base, "niknolig", f"user-{uuid.uuid4()}")
        self.defense = Device(self.base, "niknolig-defense", f"user-{uuid.uuid4()}")
        self.addCleanup(self.app.close)
        self.addCleanup(self.defense.close)
        self.app.register()
        self.defense.register()

    def restart_server(self):
        self.server.stop()
        self.server = LiveServer(self.store, self.port)
        self.server.start()

    def pair(self):
        offer = self.app.request("POST", "/v1/pairings").json()
        claimed = self.defense.request("POST", "/v1/pairings/claim", {"code": offer["code"]})
        self.assertEqual(claimed.status_code, 200, claimed.text)
        shown_on_app = self.app.request("GET", f"/v1/pairings/{offer['pairingId']}").json()["shortAuthString"]
        self.assertRegex(shown_on_app, r"^\d{6}$")
        self.assertEqual(shown_on_app, claimed.json()["shortAuthString"])
        self.assertEqual(self.app.request("POST", f"/v1/pairings/{offer['pairingId']}/confirm").status_code, 200)
        done = self.defense.request("POST", f"/v1/pairings/{offer['pairingId']}/confirm").json()
        self.assertEqual(done["state"], "confirmed")
        return done["linkId"]

    def app_link_id(self):
        links = [item for item in self.app.request("GET", "/v1/links").json()["links"] if item["state"] == "active"]
        self.assertEqual(len(links), 1)
        return links[0]["linkId"]

    def test_pairing_sharing_and_revocation_between_two_clients(self):
        link_id = self.pair()
        app_link = self.app_link_id()
        self.assertEqual(app_link, link_id)

        denied = self.app.request("GET", f"/v1/links/{app_link}/peer/status")
        self.assertEqual(denied.status_code, 403)

        grant = self.defense.request("POST", f"/v1/links/{link_id}/grants", {"scope": "status:read", "ttlSeconds": 300})
        self.assertEqual(grant.status_code, 201, grant.text)
        self.assertEqual(self.defense.request("PUT", "/v1/status", {"state": "ok", "detail": "e2e"}).status_code, 200)
        status = self.app.request("GET", f"/v1/links/{app_link}/peer/status")
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(status.json()["state"], "ok")

        self.assertEqual(self.defense.request("DELETE", f"/v1/grants/{grant.json()['grantId']}").status_code, 200)
        self.assertEqual(self.app.request("GET", f"/v1/links/{app_link}/peer/status").status_code, 403)

        self.assertEqual(self.app.request("DELETE", f"/v1/links/{app_link}").status_code, 200)
        remaining = [i for i in self.defense.request("GET", "/v1/links").json()["links"] if i["state"] == "active"]
        self.assertEqual(remaining, [])

    def test_clients_reconnect_after_server_restart_without_repairing(self):
        link_id = self.pair()
        self.assertEqual(self.defense.request("POST", f"/v1/links/{link_id}/grants",
                                              {"scope": "status:read", "ttlSeconds": 300}).status_code, 201)
        self.restart_server()
        self.assertEqual(self.defense.request("PUT", "/v1/status", {"state": "ok", "detail": "after restart"}).status_code, 200)
        status = self.app.request("GET", f"/v1/links/{self.app_link_id()}/peer/status")
        self.assertEqual((status.status_code, status.json()["detail"]), (200, "after restart"))

    def test_expired_access_token_is_renewed_by_rotating_refresh(self):
        self.pair()
        claims = sec.verify_access_token(SECRET, self.app.access)
        session_id = claims["sid"]
        self.app.access, expires = sec.issue_access_token(
            SECRET,
            device_id=uuid.UUID(self.app.device_id),
            session_id=uuid.UUID(session_id),
            area=self.app.area,
            now=int(time.time()) - sec.ACCESS_TOKEN_TTL_SECONDS - 1,
        )
        self.assertLess(expires, int(time.time()))
        rejected = self.app.http.get("/v1/links", headers={"Authorization": "Bearer " + self.app.access})
        self.assertEqual(rejected.status_code, 401)

        before = self.app.refresh_token
        recovered = self.app.request("GET", "/v1/links")
        self.assertEqual(recovered.status_code, 200, recovered.text)
        self.assertNotEqual(self.app.refresh_token, before)
        self.assertEqual(sec.verify_access_token(SECRET, self.app.access)["sid"], session_id)

    def test_lost_session_recovers_with_new_challenge_and_keeps_the_link(self):
        link_id = self.pair()
        self.assertEqual(self.app.request("DELETE", "/v1/sessions/current").status_code, 200)
        self.assertEqual(self.app.http.get("/v1/links", headers={"Authorization": f"Bearer {self.app.access}"}).status_code, 401)
        self.assertEqual(self.app.refresh(), 401)
        response = self.app.request("GET", "/v1/links")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([item["linkId"] for item in response.json()["links"] if item["state"] == "active"], [link_id])

    def test_refresh_token_replay_revokes_session_and_client_recovers(self):
        self.pair()
        stolen = self.app.refresh_token
        self.assertEqual(self.app.refresh(), 200)
        current_access = self.app.access
        current_refresh = self.app.refresh_token
        replay = self.app.http.post("/v1/sessions/refresh", json={"refreshToken": stolen})
        self.assertEqual(replay.status_code, 401)
        rejected_access = self.app.http.get("/v1/links", headers={"Authorization": "Bearer " + current_access})
        self.assertEqual(rejected_access.status_code, 401)
        rejected_refresh = self.app.http.post("/v1/sessions/refresh", json={"refreshToken": current_refresh})
        self.assertEqual(rejected_refresh.status_code, 401)
        recovered = self.app.request("GET", "/v1/links")
        self.assertEqual(recovered.status_code, 200, recovered.text)

    def test_device_with_foreign_account_cannot_reach_another_pairing(self):
        self.pair()
        outsider = Device(self.base, "niknolig-defense", f"user-{uuid.uuid4()}")
        self.addCleanup(outsider.close)
        outsider.register()
        offer = self.app.request("POST", "/v1/pairings").json()
        self.assertEqual(outsider.request("GET", f"/v1/pairings/{offer['pairingId']}").status_code, 404)

    def test_same_app_area_devices_cannot_link(self):
        second_app = Device(self.base, "niknolig", f"user-{uuid.uuid4()}")
        self.addCleanup(second_app.close)
        second_app.register()
        offer = self.app.request("POST", "/v1/pairings").json()
        self.assertGreaterEqual(second_app.request("POST", "/v1/pairings/claim", {"code": offer["code"]}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
