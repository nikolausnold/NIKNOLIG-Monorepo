"""Durable PostgreSQL adapters for the memory engine: encrypted records and a consent ledger.

Every statement is scoped by (app, subject), so the two app areas never see each other's
data. Memory content is AES-256-GCM ciphertext bound to app, subject and record id.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import secrets
import threading
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from starlette.concurrency import run_in_threadpool

from memory_engine import MAX_RECORDS_TOTAL, MemoryRecord

PURPOSE = "long-term-memory"
CONSENT_TTL_DAYS = 365
NONCE_BYTES = 12
_GLOBAL_INSERT_LOCK = 0x4D454D4F  # serialises inserts so the global ceiling is exact
_DECRYPT_FAILED = "memory record cannot be decrypted"


def load_encryption_key(path):
    """Read a 32-byte key (64 hex characters or base64) from an operator-provided file."""
    with open(path, encoding="ascii") as handle:
        text = handle.read().strip()
    if len(text) == 64 and all(char in "0123456789abcdefABCDEF" for char in text):
        return bytes.fromhex(text)
    try:
        raw = base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("memory encryption key must be base64") from None
    if len(raw) != 32:
        raise ValueError("memory encryption key must be 32 bytes")
    return raw


def receipt_hash(receipt: str) -> bytes:
    return hashlib.sha256(receipt.encode("ascii")).digest()


def _aad(app, subject, record_id):
    return f"{app}\x00{subject}\x00{record_id}".encode("utf-8")


class PostgresMemoryStore:
    def __init__(self, connect, key: bytes):
        if type(key) is not bytes or len(key) != 32:
            raise ValueError("memory encryption key must be 32 bytes")
        self._connect = connect
        self._aead = AESGCM(key)

    def _seal(self, record):
        nonce = secrets.token_bytes(NONCE_BYTES)
        return nonce + self._aead.encrypt(
            nonce, record.content.encode("utf-8"), _aad(record.app, record.subject, record.id))

    def _open(self, row):
        record_id, app, subject, kind, blob, created, updated, expires = row
        blob = bytes(blob)
        try:
            content = self._aead.decrypt(
                blob[:NONCE_BYTES], blob[NONCE_BYTES:], _aad(app, subject, record_id)).decode("utf-8")
        except (InvalidTag, UnicodeError, ValueError):
            raise RuntimeError(_DECRYPT_FAILED) from None
        return MemoryRecord(record_id, app, subject, kind, content, created, updated, expires)

    _COLUMNS = ("id, app, subject, kind, content_encrypted, created_at, updated_at, expires_at")

    def put(self, record, *, limit):
        with self._connect() as connection, connection.transaction():
            connection.execute("SELECT pg_advisory_xact_lock(%s)", (_GLOBAL_INSERT_LOCK,))
            per_owner = connection.execute(
                "SELECT count(*) FROM memory_records WHERE app = %s AND subject = %s",
                (record.app, record.subject)).fetchone()[0]
            total = connection.execute("SELECT count(*) FROM memory_records").fetchone()[0]
            if per_owner >= limit or total >= MAX_RECORDS_TOTAL:
                return False
            connection.execute(
                f"INSERT INTO memory_records ({self._COLUMNS}) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (record.id, record.app, record.subject, record.kind, self._seal(record),
                 record.created_at, record.updated_at, record.expires_at))
            return True

    def get(self, app, subject, record_id):
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT {self._COLUMNS} FROM memory_records WHERE id = %s AND app = %s AND subject = %s",
                (record_id, app, subject)).fetchone()
        return self._open(row) if row else None

    def replace(self, record):
        with self._connect() as connection, connection.transaction():
            cursor = connection.execute(
                "UPDATE memory_records SET kind = %s, content_encrypted = %s, created_at = %s, "
                "updated_at = %s, expires_at = %s WHERE id = %s AND app = %s AND subject = %s",
                (record.kind, self._seal(record), record.created_at, record.updated_at,
                 record.expires_at, record.id, record.app, record.subject))
            return cursor.rowcount == 1

    def list(self, app, subject):
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT {self._COLUMNS} FROM memory_records WHERE app = %s AND subject = %s "
                "ORDER BY created_at, id", (app, subject)).fetchall()
        return tuple(self._open(row) for row in rows)

    def delete(self, app, subject, record_id):
        with self._connect() as connection, connection.transaction():
            cursor = connection.execute(
                "DELETE FROM memory_records WHERE id = %s AND app = %s AND subject = %s",
                (record_id, app, subject))
            return cursor.rowcount == 1

    def delete_all(self, app, subject):
        with self._connect() as connection, connection.transaction():
            return connection.execute(
                "DELETE FROM memory_records WHERE app = %s AND subject = %s",
                (app, subject)).rowcount

    def purge_expired(self, now):
        """Removes expired rows of every owner, including users who never return."""
        with self._connect() as connection, connection.transaction():
            return connection.execute(
                "DELETE FROM memory_records WHERE expires_at <= %s", (now,)).rowcount

    def ping(self, lease=None):
        with self._connect() as connection:
            if lease is not None:
                lease.attach(connection)
            import migrate
            migrate.check_memory_ready(connection)

    async def ping_bounded(self):
        """Readiness ping whose connection is closed when the caller times out or is cancelled."""
        from device_store import _ConnectionLease
        lease = _ConnectionLease()
        task = asyncio.ensure_future(run_in_threadpool(self.ping, lease))
        try:
            await asyncio.shield(task)
        except BaseException:
            lease.close()
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            raise


class PostgresConsentLedger:
    """Server-side consent: the user's receipt is the only proof, and only its hash is stored."""

    def __init__(self, connect):
        self._connect = connect

    def grant(self, app, subject):
        """Records consent and returns (receipt, expires_at). A new grant replaces the old receipt."""
        receipt = secrets.token_urlsafe(32)
        with self._connect() as connection, connection.transaction():
            expires_at = connection.execute(
                "INSERT INTO memory_consents (app, subject, receipt_hash, granted_at, expires_at, revoked_at) "
                "VALUES (%s, %s, %s, now(), now() + make_interval(days => %s), NULL) "
                "ON CONFLICT (app, subject) DO UPDATE SET receipt_hash = EXCLUDED.receipt_hash, "
                "granted_at = EXCLUDED.granted_at, expires_at = EXCLUDED.expires_at, revoked_at = NULL "
                "RETURNING expires_at", (app, subject, receipt_hash(receipt), CONSENT_TTL_DAYS)).fetchone()[0]
        return receipt, expires_at

    def status(self, app, subject):
        with self._connect() as connection:
            row = connection.execute(
                "SELECT expires_at, revoked_at FROM memory_consents WHERE app = %s AND subject = %s "
                "AND revoked_at IS NULL AND expires_at > now()", (app, subject)).fetchone()
        return {"granted": row is not None, **({"expiresAt": row[0].isoformat()} if row else {})}

    def verify(self, principal, evidence, *, purpose, now):
        if purpose != PURPOSE or not isinstance(evidence, str) or not evidence.isascii():
            return False
        with self._connect() as connection:
            row = connection.execute(
                "SELECT receipt_hash FROM memory_consents WHERE app = %s AND subject = %s "
                "AND revoked_at IS NULL AND expires_at > now()",
                (principal.app, principal.subject)).fetchone()
        return row is not None and hmac.compare_digest(bytes(row[0]), receipt_hash(evidence))

    def withdraw(self, app, subject):
        """Withdraws consent and erases every stored memory in one transaction."""
        with self._connect() as connection, connection.transaction():
            erased = connection.execute(
                "DELETE FROM memory_records WHERE app = %s AND subject = %s", (app, subject)).rowcount
            connection.execute(
                "UPDATE memory_consents SET receipt_hash = NULL, revoked_at = now() "
                "WHERE app = %s AND subject = %s AND revoked_at IS NULL", (app, subject))
        return erased


class ExpiryJanitor:
    """Periodic durable cleanup of expired memories, independent of user activity."""

    def __init__(self, store, clock, interval=3600.0):
        self._store, self._clock, self._interval = store, clock, interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="memory-expiry", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            try:
                self._store.purge_expired(self._clock())
            except Exception:
                pass  # retried next interval; readiness reports a broken store
            self._stop.wait(self._interval)
