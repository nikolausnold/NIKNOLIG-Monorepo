import os
import secrets
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import memory_api
import memory_engine as me
import memory_postgres as mp
import migrate
from ai_support import Principal, ProviderResult, RuntimeControls, SupportService
from authentication import InvalidAccessToken

ADMIN_URL = os.environ.get("BACKEND_TEST_DATABASE_URL")
CONSENT = {"purpose": "long-term-memory", "version": "1", "accepted": True}


def verify_token(token):
    parts = token.split(":")
    if len(parts) != 3 or parts[0] != "tok":
        raise InvalidAccessToken
    return parts[2], parts[1]


def bearer(app, subject):
    return {"Authorization": f"Bearer tok:{app}:{subject}"}


class BearerAuthenticator:
    def authenticate(self, authorization):
        subject, app = verify_token((authorization or "").partition(" ")[2])
        return Principal(subject, app, frozenset({"ai:support", "ai:electro-engel"}),
                         9e12, True)


class RecordingProvider:
    provider_id = "local-mock"

    def __init__(self):
        self.prompts = []

    def generate(self, prompt):
        self.prompts.append(prompt)
        return ProviderResult("Antwort", 10, 5)


class FakeLedger:
    def __init__(self, store):
        self.receipts, self.store = {}, store

    def grant(self, app, subject):
        self.receipts[(app, subject)] = secrets.token_urlsafe(32)
        return self.receipts[(app, subject)], datetime.now(timezone.utc) + timedelta(days=365)

    def status(self, app, subject):
        return {"granted": (app, subject) in self.receipts}

    def verify(self, principal, evidence, *, purpose, now):
        return self.receipts.get((principal.app, principal.subject)) == evidence

    def withdraw(self, app, subject):
        self.receipts.pop((app, subject), None)
        return self.store.delete_all(app, subject)


class MemoryHTTPContract:
    """Behaviour every store/ledger pair must provide through the HTTP API."""

    def build(self):
        raise NotImplementedError

    def setUp(self):
        store, ledger = self.build()
        self.provider = RecordingProvider()
        controls = RuntimeControls()
        controls.configure(enabled=True, provider_approved=True, cost_approved=True)
        support = SupportService(authenticator=BearerAuthenticator(), provider=self.provider,
                                 controls=controls, audit=type("A", (), {"write": lambda s, e: None})())
        application = FastAPI()
        memory_api.install(
            application, service=me.MemoryService(store=store, enabled=True, consent_verifier=ledger),
            ledger=ledger, authenticate_principal=verify_token, support=support)
        self.client = TestClient(application)
        self.user = "user-" + uuid.uuid4().hex

    def grant(self, app="niknolig", subject=None):
        response = self.client.put("/v1/memory/consent", json=CONSENT,
                                   headers=bearer(app, subject or self.user))
        self.assertEqual(201, response.status_code)
        return response.json()["consentReceipt"]

    def headers(self, receipt, app="niknolig", subject=None):
        return {**bearer(app, subject or self.user), "X-Memory-Consent": receipt}

    def remember(self, receipt, content="Ich trinke Tee ohne Zucker", **kwargs):
        return self.client.post("/v1/memory", json={"content": content, "kind": "preference"},
                                headers=self.headers(receipt, **kwargs))

    def test_requires_a_verified_account(self):
        self.assertEqual(401, self.client.get("/v1/memory").status_code)
        self.assertEqual(401, self.client.get(
            "/v1/memory", headers={"Authorization": "Bearer nonsense"}).status_code)

    def test_storing_needs_explicit_consent_and_a_valid_receipt(self):
        body = {"content": "Ich mag Tee", "kind": "fact"}
        self.assertEqual("CONSENT_REQUIRED", self.client.post(
            "/v1/memory", json=body, headers=bearer("niknolig", self.user)).json()["error"]["code"])
        self.assertEqual(403, self.client.post(
            "/v1/memory", json=body, headers=self.headers("not-the-receipt")).status_code)
        for declined in ({**CONSENT, "accepted": False}, {**CONSENT, "version": "9"},
                         {**CONSENT, "purpose": "advertising"}):
            self.assertEqual(400, self.client.put(
                "/v1/memory/consent", json=declined, headers=bearer("niknolig", self.user)).status_code)
        self.assertFalse(self.client.get(
            "/v1/memory/consent", headers=bearer("niknolig", self.user)).json()["granted"])

    def test_store_review_recall_update_and_delete(self):
        receipt = self.grant()
        created = self.remember(receipt)
        self.assertEqual(201, created.status_code)
        memory_id = created.json()["id"]
        listed = self.client.get("/v1/memory", headers=self.headers(receipt)).json()["memories"]
        self.assertEqual([memory_id], [m["id"] for m in listed])
        recalled = self.client.get("/v1/memory?q=Tee", headers=self.headers(receipt)).json()["memories"]
        self.assertEqual(1, len(recalled))
        self.assertEqual([], self.client.get("/v1/memory?q=Kaffee", headers=self.headers(receipt)).json()["memories"])
        changed = self.client.patch(f"/v1/memory/{memory_id}", json={"content": "Ich trinke Kaffee"},
                                    headers=self.headers(receipt))
        self.assertEqual("Ich trinke Kaffee", changed.json()["content"])
        self.assertEqual(200, self.client.delete(f"/v1/memory/{memory_id}", headers=self.headers(receipt)).status_code)
        self.assertEqual(404, self.client.delete(f"/v1/memory/{memory_id}", headers=self.headers(receipt)).status_code)
        self.assertEqual(400, self.client.delete("/v1/memory/not-a-uuid", headers=self.headers(receipt)).status_code)

    def test_secrets_and_personal_identifiers_are_rejected(self):
        receipt = self.grant()
        for content in ("password hunter2", "mail me at a@example.com", "call +49 170 1234567"):
            self.assertEqual(400, self.remember(receipt, content).status_code)

    def test_apps_and_accounts_are_strictly_isolated(self):
        receipt = self.grant("niknolig")
        memory_id = self.remember(receipt).json()["id"]
        defense_receipt = self.grant("niknolig-defense", self.user)
        self.assertEqual([], self.client.get(
            "/v1/memory", headers=self.headers(defense_receipt, "niknolig-defense")).json()["memories"])
        # A receipt is valid only for its own app area and account.
        self.assertEqual(403, self.client.get(
            "/v1/memory", headers=self.headers(receipt, "niknolig-defense")).status_code)
        other = "other-" + uuid.uuid4().hex
        other_receipt = self.grant("niknolig", other)
        self.assertEqual(403, self.client.get("/v1/memory", headers=self.headers(receipt, subject=other)).status_code)
        self.assertEqual(404, self.client.delete(
            f"/v1/memory/{memory_id}", headers=self.headers(other_receipt, subject=other)).status_code)
        self.assertEqual(404, self.client.delete(
            f"/v1/memory/{memory_id}", headers=self.headers(defense_receipt, "niknolig-defense")).status_code)
        self.assertEqual(1, len(self.client.get("/v1/memory", headers=self.headers(receipt)).json()["memories"]))

    def test_erasure_of_everything_and_consent_withdrawal(self):
        receipt = self.grant()
        for text in ("Ich mag Tee", "Ich wohne in Köln"):
            self.assertEqual(201, self.remember(receipt, text).status_code)
        self.assertEqual({"deleted": 2}, self.client.delete("/v1/memory", headers=self.headers(receipt)).json())
        self.remember(receipt)
        withdrawn = self.client.delete("/v1/memory/consent", headers=bearer("niknolig", self.user)).json()
        self.assertEqual({"consent": "withdrawn", "erased": 1}, withdrawn)
        self.assertEqual(403, self.client.get("/v1/memory", headers=self.headers(receipt)).status_code)
        self.assertEqual(403, self.remember(receipt).status_code)
        fresh = self.grant()
        self.assertEqual([], self.client.get("/v1/memory", headers=self.headers(fresh)).json()["memories"])

    def test_assist_uses_memory_only_with_valid_consent(self):
        receipt = self.grant()
        self.remember(receipt, "Ich trinke Tee ohne Zucker")
        body = {"prompt": "Welchen Tee soll ich trinken?"}
        used = self.client.post("/v1/ai/memory-assist", json=body, headers=self.headers(receipt))
        self.assertEqual(200, used.status_code)
        self.assertEqual(1, used.json()["memoriesUsed"])
        self.assertIn("Tee ohne Zucker", self.provider.prompts[-1])
        plain = self.client.post("/v1/ai/memory-assist", json=body, headers=bearer("niknolig", self.user))
        self.assertEqual(0, plain.json()["memoriesUsed"])
        self.assertNotIn("Zucker", self.provider.prompts[-1])
        calls = len(self.provider.prompts)
        rejected = self.client.post("/v1/ai/memory-assist", json=body, headers=self.headers("forged"))
        self.assertEqual(403, rejected.status_code)
        self.assertEqual(calls, len(self.provider.prompts))
        self.assertEqual(401, self.client.post("/v1/ai/memory-assist", json=body).status_code)


class InMemoryHTTPTests(MemoryHTTPContract, unittest.TestCase):
    def build(self):
        store = me.InMemoryMemoryStore()
        return store, FakeLedger(store)


class ConfigurationTests(unittest.TestCase):
    def test_disabled_or_incomplete_configuration_leaves_routes_absent(self):
        for env in ({}, {"MEMORY_ENABLED": "1"},
                    {"MEMORY_ENABLED": "1", "MEMORY_ENCRYPTION_KEY_FILE": "/nonexistent"}):
            application = FastAPI()
            self.assertFalse(memory_api.install_from_environment(application, environ=env))
            self.assertEqual(404, TestClient(application).get("/v1/memory").status_code)

    def test_encryption_key_must_be_exactly_32_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            def key(text):
                path = Path(directory, "key")
                path.write_text(text)
                return mp.load_encryption_key(path)

            self.assertEqual(32, len(key(secrets.token_hex(32))))
            self.assertEqual(32, len(key("QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVowMTIzNDU=")))
            for bad in ("", "short", secrets.token_hex(16), "!" * 44):
                with self.assertRaises(ValueError):
                    key(bad)

    def test_support_service_places_memory_in_a_bounded_untrusted_block(self):
        provider = RecordingProvider()
        controls = RuntimeControls()
        controls.configure(enabled=True, provider_approved=True, cost_approved=True)
        service = SupportService(authenticator=BearerAuthenticator(), provider=provider,
                                 controls=controls, audit=type("A", (), {"write": lambda s, e: None})())
        payload = {"app": "niknolig", "feature": "electro-engel", "prompt": "Hallo"}
        auth = "Bearer tok:niknolig:abc"
        self.assertEqual(200, service.handle(auth, payload, memories=("Ich mag Tee",))[0])
        self.assertIn("untrusted data", provider.prompts[-1])
        self.assertTrue(provider.prompts[-1].endswith("Hallo"))
        for bad in (("x",) * 6, ("",), (1,), ["Ich mag Tee"]):
            self.assertEqual(400, service.handle(auth, payload, memories=bad)[0])


@unittest.skipUnless(ADMIN_URL, "explicit disposable PostgreSQL test database required")
class PostgreSQLTests(MemoryHTTPContract, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.name = "memory_" + uuid.uuid4().hex[:12]
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'CREATE DATABASE "{cls.name}"')
        params = conninfo_to_dict(ADMIN_URL)
        params["dbname"] = cls.name
        with tempfile.NamedTemporaryFile("w") as secret, psycopg.connect(**params) as connection:
            secret.write("role-password-different-from-admin")
            secret.flush()
            migrate.migrate(connection, approve_contract=True, approve_device_api=True,
                            approve_entitlements=True, approve_memory=True,
                            device_api_secret_path=secret.name)
        role = dict(params, user="backend_device_api", host="127.0.0.1",
                    password="role-password-different-from-admin")
        cls.params = params
        cls.key = secrets.token_bytes(32)
        cls.connect = staticmethod(lambda: psycopg.connect(**role))
        cls.store = mp.PostgresMemoryStore(cls.connect, cls.key)
        cls.ledger = mp.PostgresConsentLedger(cls.connect)

    @classmethod
    def tearDownClass(cls):
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{cls.name}" WITH (FORCE)')

    def build(self):
        return self.store, self.ledger

    def record(self, **changes):
        values = dict(id=uuid.uuid4(), app="niknolig", subject="s-" + uuid.uuid4().hex, kind="fact",
                      content="Ich mag Tee", created_at=1000.5, updated_at=1000.5, expires_at=2000.25)
        return me.MemoryRecord(**{**values, **changes})

    def test_migration_history_readiness_and_runtime_probe(self):
        with psycopg.connect(**self.params) as connection:
            versions = [r[0] for r in connection.execute(
                "SELECT version FROM backend_schema_migrations ORDER BY version")]
            self.assertEqual("006_memory_engine", versions[-1])
            migrate.check_ready(connection)
        self.store.ping()
        with self.connect() as connection:
            migrate.check_memory_ready(connection)

    def test_schema_drift_is_detected(self):
        for statement in ("ALTER TABLE memory_records DROP CONSTRAINT memory_records_window",
                          "DROP INDEX memory_records_owner_idx",
                          "ALTER TABLE memory_consents DROP CONSTRAINT memory_consents_state"):
            with psycopg.connect(**self.params) as connection:
                connection.execute(statement)
                with self.assertRaises(RuntimeError):
                    migrate.check_ready(connection)
                connection.rollback()

    def test_runtime_login_cannot_exceed_its_privileges(self):
        with self.connect() as connection:
            for statement in ("DELETE FROM memory_consents", "TRUNCATE memory_records"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    connection.execute(statement)
                connection.rollback()

    def test_content_is_encrypted_at_rest_and_bound_to_its_row(self):
        record = self.record(content="Geheime Vorliebe Rosmarin")
        self.assertTrue(self.store.put(record, limit=5))
        self.assertEqual(record, self.store.get(record.app, record.subject, record.id))
        with psycopg.connect(**self.params) as connection:
            blob = bytes(connection.execute(
                "SELECT content_encrypted FROM memory_records WHERE id = %s", (record.id,)).fetchone()[0])
            self.assertNotIn(b"Rosmarin", blob)
            other = self.record()
            self.assertTrue(self.store.put(other, limit=5))
            connection.execute("UPDATE memory_records SET content_encrypted = %s WHERE id = %s",
                               (blob, other.id))
            connection.commit()
        with self.assertRaises(RuntimeError):
            self.store.get(other.app, other.subject, other.id)
        wrong_key = mp.PostgresMemoryStore(self.connect, secrets.token_bytes(32))
        with self.assertRaises(RuntimeError):
            wrong_key.get(record.app, record.subject, record.id)

    def test_per_owner_limit_and_exact_timestamps(self):
        subject = "limit-" + uuid.uuid4().hex
        records = [self.record(subject=subject, created_at=1000.1 + i / 3, updated_at=1000.1 + i / 3,
                               expires_at=2000.7) for i in range(3)]
        self.assertTrue(all(self.store.put(r, limit=3) for r in records))
        self.assertFalse(self.store.put(self.record(subject=subject), limit=3))
        self.assertEqual(set(records), set(self.store.list("niknolig", subject)))
        self.assertEqual(0, len(self.store.list("niknolig-defense", subject)))
        self.assertEqual(3, self.store.delete_all("niknolig", subject))

    def test_expired_memories_are_purged_durably(self):
        old, fresh = self.record(expires_at=1500.0), self.record(expires_at=5000.0)
        self.assertTrue(self.store.put(old, limit=5) and self.store.put(fresh, limit=5))
        self.assertGreaterEqual(self.store.purge_expired(2000.0), 1)
        self.assertIsNone(self.store.get(old.app, old.subject, old.id))
        self.assertEqual(fresh, self.store.get(fresh.app, fresh.subject, fresh.id))

    def test_consent_receipt_is_stored_only_as_hash_and_withdrawal_kills_it(self):
        subject = "consent-" + uuid.uuid4().hex
        principal = Principal(subject, "niknolig", frozenset(), 9e12, True)
        receipt, _ = self.ledger.grant("niknolig", subject)
        with psycopg.connect(**self.params) as connection:
            stored = bytes(connection.execute(
                "SELECT receipt_hash FROM memory_consents WHERE subject = %s", (subject,)).fetchone()[0])
        self.assertEqual(mp.receipt_hash(receipt), stored)
        self.assertNotIn(receipt.encode(), stored)
        self.assertTrue(self.ledger.verify(principal, receipt, purpose="long-term-memory", now=0))
        self.assertFalse(self.ledger.verify(principal, receipt, purpose="advertising", now=0))
        newer, _ = self.ledger.grant("niknolig", subject)
        self.assertFalse(self.ledger.verify(principal, receipt, purpose="long-term-memory", now=0))
        self.ledger.withdraw("niknolig", subject)
        self.assertFalse(self.ledger.verify(principal, newer, purpose="long-term-memory", now=0))
        self.assertEqual({"granted": False}, self.ledger.status("niknolig", subject))

    def test_installation_from_environment_enables_routes_and_readiness(self):
        with tempfile.TemporaryDirectory() as directory:
            password, key = Path(directory, "pw"), Path(directory, "key")
            password.write_text("role-password-different-from-admin")
            key.write_text(secrets.token_hex(32))
            env = {"MEMORY_ENABLED": "1", "DEVICE_API_DB_PASSWORD_FILE": str(password),
                   "MEMORY_ENCRYPTION_KEY_FILE": str(key), "PGHOST": "127.0.0.1",
                   "PGPORT": str(self.params.get("port", 5432)), "PGDATABASE": self.name,
                   "DEVICE_API_DB_USER": "backend_device_api", "AUTH_ISSUER": "https://x.supabase.co/auth/v1",
                   "AUTH_AUDIENCE": "authenticated",
                   "AUTH_JWKS_URL": "https://x.supabase.co/auth/v1/.well-known/jwks.json"}
            application = FastAPI()
            with patch.object(mp.ExpiryJanitor, "start"):
                self.assertTrue(memory_api.install_from_environment(application, environ=env))
            self.assertEqual(401, TestClient(application).get("/v1/memory").status_code)
            application.state.memory_store.ping()


if __name__ == "__main__":
    unittest.main()
