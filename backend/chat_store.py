"""PostgreSQL adapter for the AI chat: encrypted history plus a durable, atomic usage ledger.

Every statement is scoped by (app, subject), so NIKNOLIG and NIKNOLIG Defense never see each
other's conversations or counters. Titles and message bodies are AES-256-GCM ciphertext bound to
kind, app, subject and row id. Usage reservations run under one advisory lock, so the call, cost
and budget ceilings are exact even with concurrent requests and multiple API processes.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date
import secrets
import threading
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from starlette.concurrency import run_in_threadpool

NONCE_BYTES = 12
MAX_MESSAGES = 400
MAX_CONVERSATIONS = 100
LIST_LIMIT = 50
USAGE_RETENTION_DAYS = 35
_USAGE_LOCK = 0x41494348  # serialises reservations so ceilings are exact
_DECRYPT_FAILED = "chat record cannot be decrypted"


class ChatStoreError(Exception):
    pass


class NotFound(ChatStoreError):
    pass


class ConversationFull(ChatStoreError):
    pass


class LimitReached(ChatStoreError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


# Default monthly ceiling (10 USD in micro-USD). Higher values need the explicit approval checked in
# ai_budget.approved_monthly_cap; an optional BudgetPolicy lowers the ceiling to verified revenue.
MAX_GLOBAL_MONTHLY_COST = 10_000_000
ERASED_SUBJECT = "~erased"


@dataclass(frozen=True)
class ChatLimits:
    """Daily ceilings per UTC day plus one global monthly ceiling; cost is in whole micro-USD.

    The ledger column is still named cost_micro_eur (schema 007 is unchanged); it holds micro-USD.
    """
    user_daily_calls: int = 40
    user_daily_cost: int = 50_000
    app_daily_cost: int = 1_000_000
    global_daily_cost: int = 1_500_000
    global_monthly_cost: int = MAX_GLOBAL_MONTHLY_COST

    def __post_init__(self):
        if any(type(v) is not int or v < 1 for v in vars(self).values()):
            raise ValueError("invalid chat limits")


@dataclass(frozen=True)
class StoredMessage:
    id: UUID
    seq: int
    role: str
    content: str
    created_at: float


def _aad(kind, app, subject, row_id):
    return f"{kind}\x00{app}\x00{subject}\x00{row_id}".encode("utf-8")


class UsageLedger:
    """Durable, atomic usage ledger shared by the chat and the support route (one advisory lock)."""

    def __init__(self, connect, budget=None):
        self._connect = connect
        self._budget = budget

    def reserve(self, app, subject, day: date, *, cost, limits: ChatLimits):
        """Atomically count one call and reserve its maximum cost, or raise LimitReached."""
        with self._connect() as connection, connection.transaction():
            connection.execute("SELECT pg_advisory_xact_lock(%s)", (_USAGE_LOCK,))
            row = connection.execute(
                "SELECT calls, cost_micro_eur FROM ai_usage WHERE app = %s AND subject = %s AND day = %s",
                (app, subject, day)).fetchone()
            calls, spent = row or (0, 0)
            app_spent, total_spent = connection.execute(
                "SELECT COALESCE(SUM(cost_micro_eur) FILTER (WHERE app = %s), 0), "
                "COALESCE(SUM(cost_micro_eur), 0) FROM ai_usage WHERE day = %s",
                (app, day)).fetchone()
            (month_spent,) = connection.execute(
                "SELECT COALESCE(SUM(cost_micro_eur), 0) FROM ai_usage WHERE day >= %s AND day <= %s",
                (day.replace(day=1), day)).fetchone()
            monthly_ceiling = limits.global_monthly_cost
            if self._budget is not None:
                monthly_ceiling = min(monthly_ceiling, self._budget.monthly_ceiling(
                    connection, day.replace(day=1)))
            if calls >= limits.user_daily_calls:
                raise LimitReached("DAILY_LIMIT_REACHED")
            if spent + cost > limits.user_daily_cost:
                raise LimitReached("COST_LIMIT_REACHED")
            if (app_spent + cost > limits.app_daily_cost or total_spent + cost > limits.global_daily_cost
                    or month_spent + cost > monthly_ceiling):
                raise LimitReached("BUDGET_EXHAUSTED")
            connection.execute(
                "INSERT INTO ai_usage (app, subject, day, calls, cost_micro_eur) VALUES (%s, %s, %s, 1, %s) "
                "ON CONFLICT (app, subject, day) DO UPDATE SET calls = ai_usage.calls + 1, "
                "cost_micro_eur = ai_usage.cost_micro_eur + EXCLUDED.cost_micro_eur",
                (app, subject, day, cost))
            return {"calls": calls + 1, "cost": spent + cost}

    def settle(self, app, subject, day: date, *, reserved, actual, input_tokens, output_tokens,
               refund_call=False):
        """Replace the reserved cost with the measured one (never below zero)."""
        with self._connect() as connection, connection.transaction():
            row = connection.execute(
                "UPDATE ai_usage SET calls = calls - %s, input_tokens = input_tokens + %s, "
                "output_tokens = output_tokens + %s, "
                "cost_micro_eur = GREATEST(cost_micro_eur - %s + %s, 0) "
                "WHERE app = %s AND subject = %s AND day = %s RETURNING calls, cost_micro_eur",
                (1 if refund_call else 0, input_tokens, output_tokens, reserved, actual,
                 app, subject, day)).fetchone()
            return {"calls": row[0], "cost": row[1]} if row else {"calls": 0, "cost": 0}

    def usage(self, app, subject, day: date):
        with self._connect() as connection:
            row = connection.execute(
                "SELECT calls, cost_micro_eur, input_tokens, output_tokens FROM ai_usage "
                "WHERE app = %s AND subject = %s AND day = %s", (app, subject, day)).fetchone()
        calls, cost, input_tokens, output_tokens = row or (0, 0, 0, 0)
        return {"calls": calls, "cost": cost, "inputTokens": input_tokens, "outputTokens": output_tokens}


class PostgresChatStore(UsageLedger):
    def __init__(self, connect, key: bytes, budget=None):
        if type(key) is not bytes or len(key) != 32:
            raise ValueError("chat encryption key must be 32 bytes")
        super().__init__(connect, budget)
        self._aead = AESGCM(key)

    def _seal(self, text, kind, app, subject, row_id):
        nonce = secrets.token_bytes(NONCE_BYTES)
        return nonce + self._aead.encrypt(
            nonce, text.encode("utf-8"), _aad(kind, app, subject, row_id))

    def _open(self, blob, kind, app, subject, row_id):
        blob = bytes(blob)
        try:
            return self._aead.decrypt(
                blob[:NONCE_BYTES], blob[NONCE_BYTES:], _aad(kind, app, subject, row_id)
            ).decode("utf-8")
        except (InvalidTag, UnicodeError, ValueError):
            raise RuntimeError(_DECRYPT_FAILED) from None

    def ping(self, lease=None):
        with self._connect() as connection:
            if lease is not None:
                lease.attach(connection)
            import migrate
            migrate.check_ai_chat_ready(connection)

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

    # -- conversations ------------------------------------------------------------------------

    def _owner_check(self, connection, app, subject, conversation_id, *, lock=False):
        row = connection.execute(
            "SELECT app, subject, message_count FROM ai_conversations WHERE id = %s"
            + (" FOR UPDATE" if lock else ""), (conversation_id,)).fetchone()
        if row is None:
            return None
        if (row[0], row[1]) != (app, subject):
            raise NotFound  # indistinguishable from a missing conversation
        return row[2]

    def _message(self, row, app, subject):
        message_id, seq, role, blob, created = row
        return StoredMessage(message_id, seq, role,
                             self._open(blob, "message", app, subject, message_id), created)

    _MESSAGE_COLUMNS = "id, seq, role, content_encrypted, created_at"

    def prepare(self, app, subject, conversation_id: UUID, client_id: UUID, *, history_limit):
        """Return (stored answer for this client_id or None, recent history, message_count)."""
        with self._connect() as connection:
            count = self._owner_check(connection, app, subject, conversation_id)
            if count is None:
                return None, [], 0
            answered = self._answer(connection, app, subject, conversation_id, client_id)
            rows = connection.execute(
                f"SELECT {self._MESSAGE_COLUMNS} FROM ai_messages WHERE conversation_id = %s "
                "ORDER BY seq DESC LIMIT %s", (conversation_id, history_limit)).fetchall()
        history = [self._message(row, app, subject) for row in reversed(rows)]
        return answered, history, count

    def _answer(self, connection, app, subject, conversation_id, client_id):
        row = connection.execute(
            f"SELECT {self._MESSAGE_COLUMNS} FROM ai_messages WHERE conversation_id = %s AND client_id = %s",
            (conversation_id, client_id)).fetchone()
        if row is None:
            return None
        user = self._message(row, app, subject)
        reply = connection.execute(
            f"SELECT {self._MESSAGE_COLUMNS} FROM ai_messages WHERE conversation_id = %s AND seq = %s",
            (conversation_id, user.seq + 1)).fetchone()
        return (user, self._message(reply, app, subject)) if reply else None

    def append_exchange(self, app, subject, conversation_id: UUID, client_id: UUID, *,
                        user_text, assistant_text, title, now):
        """Store a completed exchange atomically; a repeated client_id returns the stored one."""
        with self._connect() as connection, connection.transaction():
            connection.execute(
                "INSERT INTO ai_conversations (id, app, subject, title_encrypted, message_count, "
                "created_at, updated_at) VALUES (%s, %s, %s, %s, 0, %s, %s) ON CONFLICT (id) DO NOTHING",
                (conversation_id, app, subject,
                 self._seal(title, "title", app, subject, conversation_id), now, now))
            count = self._owner_check(connection, app, subject, conversation_id, lock=True)
            existing = self._answer(connection, app, subject, conversation_id, client_id)
            if existing is not None:
                return existing
            if count + 2 > MAX_MESSAGES:
                raise ConversationFull
            user_id, assistant_id = uuid4(), uuid4()
            for message_id, seq, role, text, client in (
                (user_id, count + 1, "user", user_text, client_id),
                (assistant_id, count + 2, "assistant", assistant_text, None),
            ):
                connection.execute(
                    "INSERT INTO ai_messages (id, conversation_id, seq, role, client_id, "
                    "content_encrypted, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (message_id, conversation_id, seq, role, client,
                     self._seal(text, "message", app, subject, message_id), now))
            connection.execute(
                "UPDATE ai_conversations SET message_count = %s, updated_at = %s WHERE id = %s",
                (count + 2, now, conversation_id))
            connection.execute(
                "DELETE FROM ai_conversations WHERE id IN (SELECT id FROM ai_conversations "
                "WHERE app = %s AND subject = %s ORDER BY updated_at DESC, id OFFSET %s)",
                (app, subject, MAX_CONVERSATIONS))
            return (StoredMessage(user_id, count + 1, "user", user_text, now),
                    StoredMessage(assistant_id, count + 2, "assistant", assistant_text, now))

    def list_conversations(self, app, subject):
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, title_encrypted, message_count, created_at, updated_at FROM ai_conversations "
                "WHERE app = %s AND subject = %s ORDER BY updated_at DESC, id LIMIT %s",
                (app, subject, LIST_LIMIT)).fetchall()
        return [{"id": str(row[0]), "title": self._open(row[1], "title", app, subject, row[0]),
                 "messageCount": row[2], "createdAt": row[3], "updatedAt": row[4]} for row in rows]

    def get_conversation(self, app, subject, conversation_id: UUID):
        with self._connect() as connection:
            meta = connection.execute(
                "SELECT title_encrypted, message_count, created_at, updated_at FROM ai_conversations "
                "WHERE id = %s AND app = %s AND subject = %s", (conversation_id, app, subject)).fetchone()
            if meta is None:
                raise NotFound
            rows = connection.execute(
                f"SELECT {self._MESSAGE_COLUMNS} FROM ai_messages WHERE conversation_id = %s ORDER BY seq",
                (conversation_id,)).fetchall()
        return {
            "id": str(conversation_id),
            "title": self._open(meta[0], "title", app, subject, conversation_id),
            "messageCount": meta[1], "createdAt": meta[2], "updatedAt": meta[3],
            "messages": [self._message(row, app, subject) for row in rows],
        }

    def delete_conversation(self, app, subject, conversation_id: UUID):
        with self._connect() as connection:
            deleted = connection.execute(
                "DELETE FROM ai_conversations WHERE id = %s AND app = %s AND subject = %s",
                (conversation_id, app, subject)).rowcount
        if not deleted:
            raise NotFound

    def delete_all(self, app, subject, *, include_usage=False):
        with self._connect() as connection, connection.transaction():
            deleted = connection.execute(
                "DELETE FROM ai_conversations WHERE app = %s AND subject = %s", (app, subject)).rowcount
            if include_usage:
                # Erasure must not reset the global spend: move the cost to an anonymous aggregate row.
                connection.execute("SELECT pg_advisory_xact_lock(%s)", (_USAGE_LOCK,))
                connection.execute(
                    "INSERT INTO ai_usage (app, subject, day, calls, input_tokens, output_tokens, cost_micro_eur) "
                    "SELECT app, %s, day, 0, SUM(input_tokens), SUM(output_tokens), SUM(cost_micro_eur) "
                    "FROM ai_usage WHERE app = %s AND subject = %s GROUP BY app, day "
                    "ON CONFLICT (app, subject, day) DO UPDATE SET "
                    "input_tokens = ai_usage.input_tokens + EXCLUDED.input_tokens, "
                    "output_tokens = ai_usage.output_tokens + EXCLUDED.output_tokens, "
                    "cost_micro_eur = ai_usage.cost_micro_eur + EXCLUDED.cost_micro_eur",
                    (ERASED_SUBJECT, app, subject))
                connection.execute("DELETE FROM ai_usage WHERE app = %s AND subject = %s", (app, subject))
        return deleted

    def export(self, app, subject):
        return [self.get_conversation(app, subject, UUID(item["id"]))
                for item in self.list_conversations(app, subject)]

    def purge(self, *, conversations_before, usage_before: date):
        with self._connect() as connection, connection.transaction():
            connection.execute(
                "DELETE FROM ai_conversations WHERE updated_at < %s", (conversations_before,))
            connection.execute("DELETE FROM ai_usage WHERE day < %s", (usage_before,))


class RetentionJanitor:
    """Periodic durable cleanup of old conversations and usage rows, independent of activity."""

    def __init__(self, store, clock, *, retention_days, interval=3600.0):
        self._store, self._clock = store, clock
        self._retention_days, self._interval = retention_days, interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="chat-retention", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        from datetime import datetime, timedelta, timezone
        while not self._stop.is_set():
            try:
                now = self._clock()
                today = datetime.fromtimestamp(now, timezone.utc).date()
                self._store.purge(
                    conversations_before=now - self._retention_days * 86400,
                    usage_before=today - timedelta(days=USAGE_RETENTION_DAYS))
            except Exception:
                pass  # retried next interval; readiness reports a broken store
            self._stop.wait(self._interval)
