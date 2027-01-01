"""Store-verified payment ledger: the single source of truth for revenue-based AI budgets.

Every verified payment (one-time Defense purchase or subscription renewal) becomes exactly one row keyed by
a store-derived event key, so re-verification, restore, redeeming on another device or the same payment
reported by several code paths can never be counted twice. Rows carry the verified payment time, so the
budget of a UTC month only sees payments made in that month. Refunds void the row; rows hold no account
identifier and stay after account deletion. A missing table (schema 012 not applied) records nothing,
which can only lower the budget.
"""

from __future__ import annotations

import hashlib

import psycopg

KINDS = ("subscription", "purchase")


def store_of(purchase_token: str) -> str:
    return "apple" if purchase_token.startswith("apple:") else "google_play"


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def token_digest(purchase_token: str) -> bytes:
    return _digest(purchase_token)


def purchase_key(purchase_token: str) -> bytes:
    """A one-time purchase is paid once per store token."""
    return _digest(purchase_token)


def subscription_key(purchase_token: str, order_id: str) -> bytes:
    """Each renewal is its own payment, identified by the store's order or transaction id."""
    return _digest(f"subscription\x00{purchase_token}\x00{order_id}")


def record(connection, *, kind: str, purchase_token: str, event_key: bytes, paid_at, reopen: bool = False) -> None:
    """Idempotently stores a verified payment and refreshes its verification time.

    A voided (refunded) payment stays voided unless `reopen` is set, which only the one-time purchase
    flow does after the store confirms the purchase is valid again.
    """
    if kind not in KINDS:
        raise ValueError("invalid payment kind")
    try:
        with connection.transaction():
            connection.execute(
                "INSERT INTO payment_revenue_events "
                "(event_key_hash, store, kind, source_token_hash, paid_at, verified_at) "
                "VALUES (%s, %s, %s, %s, LEAST(%s, now()), now()) "
                "ON CONFLICT (event_key_hash) DO UPDATE SET verified_at = now(), "
                "paid_at = CASE WHEN EXCLUDED.store = 'google_play' AND EXCLUDED.kind = 'subscription' "
                "THEN EXCLUDED.paid_at ELSE payment_revenue_events.paid_at END, "
                "voided_at = CASE WHEN %s THEN NULL ELSE payment_revenue_events.voided_at END "
                "WHERE payment_revenue_events.source_token_hash = EXCLUDED.source_token_hash "
                "AND payment_revenue_events.store = EXCLUDED.store AND payment_revenue_events.kind = EXCLUDED.kind",
                (event_key, store_of(purchase_token), kind, token_digest(purchase_token), paid_at, reopen))
    except psycopg.errors.UndefinedTable:
        return


def void_token(connection, purchase_token: str) -> None:
    """Voids every payment made with a token (full refund, revocation or foreign token)."""
    _void(connection, "source_token_hash = %s", (token_digest(purchase_token),))


def void_event(connection, event_key: bytes) -> None:
    _void(connection, "event_key_hash = %s", (event_key,))


def _void(connection, where, params) -> None:
    try:
        with connection.transaction():
            connection.execute(
                f"UPDATE payment_revenue_events SET voided_at = now() WHERE {where} AND voided_at IS NULL",
                params)
    except psycopg.errors.UndefinedTable:
        return


def counts(connection, month_start, *, max_age_seconds: dict) -> tuple[int, int]:
    """(subscription payments, purchase payments) made in the UTC month of `month_start`.

    Only unvoided payments whose store verification is fresh count; a stale verification lowers the budget.
    """
    if connection.execute("SELECT to_regclass('public.payment_revenue_events')").fetchone()[0] is None:
        return 0, 0
    rows = connection.execute(
        "SELECT kind, count(*) FROM payment_revenue_events "
        "WHERE voided_at IS NULL "
        "AND paid_at >= %s::date AT TIME ZONE 'UTC' "
        "AND paid_at < (%s::date + interval '1 month') AT TIME ZONE 'UTC' "
        "AND verified_at >= now() - make_interval(secs => CASE kind WHEN 'subscription' THEN %s ELSE %s END) "
        "GROUP BY kind",
        (month_start, month_start, max_age_seconds["subscription"], max_age_seconds["purchase"])).fetchall()
    found = dict(rows)
    return int(found.get("subscription", 0)), int(found.get("purchase", 0))
