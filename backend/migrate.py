"""Transactional, checksummed migrations; the proposed product schema stays opt-in."""

import argparse
import hashlib
import os
from pathlib import Path

from psycopg import sql

import database


MIGRATIONS = Path(__file__).resolve().parent / "migrations"
BASELINE = "000_health_runtime"
CONTRACT = "001_initial_contract"
DEVICE_API = "002_device_api"
ENTITLEMENTS = "003_defense_entitlements"
ENTITLEMENTS_REVOCATION = "004_defense_entitlements_revocation"
HARDSHIP_ACCESS = "005_defense_hardship_access"
MEMORY_ENGINE = "006_memory_engine"
AI_CHAT = "007_ai_chat"
DEVICE_PUSH = "008_device_push"
AI_SUBSCRIPTIONS = "009_ai_subscriptions"
AI_SUBSCRIPTION_PRIVACY = "010_ai_subscription_privacy_and_retries"
AI_SUBSCRIPTION_ACCOUNT_GUARDS = "011_ai_subscription_account_guards"
PAYMENT_REVENUE_LEDGER = "012_payment_revenue_ledger"
DEFENSE_REVENUE_REVERIFICATION = "013_defense_revenue_reverification"
# Checksum of 003 as first released in #230 (it already contained the 004 columns); #232 slimmed
# 003 and moved those columns into 004. Databases that applied the first release keep working.
LEGACY_ENTITLEMENTS_CHECKSUM = "4304c1b8411980a1416815bf6e6e691ddecee20b90bada22368235bf64ae133f"
# The first 003 only differs from the final schema in the purchase_pair check; this aligns it.
LEGACY_ENTITLEMENTS_BRIDGE = """
ALTER TABLE defense_entitlements DROP CONSTRAINT defense_entitlements_purchase_pair;
ALTER TABLE defense_entitlements
    ADD CONSTRAINT defense_entitlements_purchase_pair
        CHECK ((purchase_token_hash IS NULL) = (purchased_at IS NULL)
            AND (purchase_verified_at IS NULL) = (purchased_at IS NULL)
            AND (purchase_token IS NULL OR purchased_at IS NOT NULL));
"""
ENTITLEMENT_TABLES = ("defense_entitlements", "defense_hardship_access")
MEMORY_TABLES = ("memory_consents", "memory_records")
AI_CHAT_TABLES = ("ai_conversations", "ai_messages", "ai_usage")
DEVICE_PUSH_TABLES = ("device_push_tokens",)
AI_SUBSCRIPTION_TABLES = (
    "ai_subscriptions", "ai_subscription_token_tombstones", "ai_subscription_account_guards",
    "payment_revenue_events",
)
PAYMENT_LEDGER_COLUMNS = {
    ("payment_revenue_events", "event_key_hash"): ("bytea", "NO", "NO"),
    ("payment_revenue_events", "store"): ("text", "NO", "NO"),
    ("payment_revenue_events", "kind"): ("text", "NO", "NO"),
    ("payment_revenue_events", "source_token_hash"): ("bytea", "NO", "NO"),
    ("payment_revenue_events", "paid_at"): ("timestamptz", "NO", "NO"),
    ("payment_revenue_events", "verified_at"): ("timestamptz", "NO", "NO"),
    ("payment_revenue_events", "voided_at"): ("timestamptz", "YES", "NO"),
}
PAYMENT_LEDGER_CONSTRAINTS = {
    ("payment_revenue_events", "payment_revenue_events_pkey"): ("p", "PRIMARY KEY (event_key_hash)"),
    ("payment_revenue_events", "payment_revenue_events_key_length"):
        ("c", "CHECK (octet_length(event_key_hash) = 32)"),
    ("payment_revenue_events", "payment_revenue_events_token_length"):
        ("c", "CHECK (octet_length(source_token_hash) = 32)"),
    ("payment_revenue_events", "payment_revenue_events_store"):
        ("c", "CHECK (store = ANY (ARRAY['apple'::text, 'google_play'::text]))"),
    ("payment_revenue_events", "payment_revenue_events_kind"):
        ("c", "CHECK (kind = ANY (ARRAY['subscription'::text, 'purchase'::text]))"),
}
PAYMENT_LEDGER_INDEXES = {
    "payment_revenue_events_pkey":
        "CREATE UNIQUE INDEX payment_revenue_events_pkey ON public.payment_revenue_events "
        "USING btree (event_key_hash)",
}
_MEMORY_APP_CHECK = "CHECK (app = ANY (ARRAY['niknolig'::text, 'niknolig-defense'::text]))"
_MEMORY_SUBJECT_CHECK = "CHECK (length(subject) >= 1 AND length(subject) <= 128)"
MEMORY_COLUMNS = {
    ("memory_consents", "app"): ("text", "NO", "NO"),
    ("memory_consents", "subject"): ("text", "NO", "NO"),
    ("memory_consents", "receipt_hash"): ("bytea", "YES", "NO"),
    ("memory_consents", "granted_at"): ("timestamptz", "NO", "NO"),
    ("memory_consents", "expires_at"): ("timestamptz", "NO", "NO"),
    ("memory_consents", "revoked_at"): ("timestamptz", "YES", "NO"),
    ("memory_records", "id"): ("uuid", "NO", "NO"),
    ("memory_records", "app"): ("text", "NO", "NO"),
    ("memory_records", "subject"): ("text", "NO", "NO"),
    ("memory_records", "kind"): ("text", "NO", "NO"),
    ("memory_records", "content_encrypted"): ("bytea", "NO", "NO"),
    ("memory_records", "created_at"): ("float8", "NO", "NO"),
    ("memory_records", "updated_at"): ("float8", "NO", "NO"),
    ("memory_records", "expires_at"): ("float8", "NO", "NO"),
}
MEMORY_CONSTRAINTS = {
    ("memory_consents", "memory_consents_pkey"): ("p", "PRIMARY KEY (app, subject)"),
    ("memory_consents", "memory_consents_app_check"): ("c", _MEMORY_APP_CHECK),
    ("memory_consents", "memory_consents_subject_check"): ("c", _MEMORY_SUBJECT_CHECK),
    ("memory_consents", "memory_consents_receipt_hash_check"):
        ("c", "CHECK (receipt_hash IS NULL OR octet_length(receipt_hash) = 32)"),
    ("memory_consents", "memory_consents_state"):
        ("c", "CHECK ((revoked_at IS NULL) = (receipt_hash IS NOT NULL))"),
    ("memory_consents", "memory_consents_window"): ("c", "CHECK (expires_at > granted_at)"),
    ("memory_records", "memory_records_pkey"): ("p", "PRIMARY KEY (id)"),
    ("memory_records", "memory_records_app_check"): ("c", _MEMORY_APP_CHECK),
    ("memory_records", "memory_records_subject_check"): ("c", _MEMORY_SUBJECT_CHECK),
    ("memory_records", "memory_records_kind_check"):
        ("c", "CHECK (kind = ANY (ARRAY['preference'::text, 'fact'::text]))"),
    ("memory_records", "memory_records_content_encrypted_check"):
        ("c", "CHECK (octet_length(content_encrypted) >= 29 AND octet_length(content_encrypted) <= 4096)"),
    ("memory_records", "memory_records_window"):
        ("c", "CHECK (expires_at > created_at AND updated_at >= created_at)"),
}
MEMORY_INDEXES = {
    "memory_consents_pkey":
        "CREATE UNIQUE INDEX memory_consents_pkey ON public.memory_consents USING btree (app, subject)",
    "memory_records_pkey":
        "CREATE UNIQUE INDEX memory_records_pkey ON public.memory_records USING btree (id)",
    "memory_records_owner_idx":
        "CREATE INDEX memory_records_owner_idx ON public.memory_records USING btree (app, subject)",
    "memory_records_expiry_idx":
        "CREATE INDEX memory_records_expiry_idx ON public.memory_records USING btree (expires_at)",
}
_AI_APP_CHECK = "CHECK (app = ANY (ARRAY['niknolig'::text, 'niknolig-defense'::text]))"
_AI_SUBJECT_CHECK = "CHECK (length(subject) >= 1 AND length(subject) <= 128)"
DEVICE_PUSH_COLUMNS = {
    ("device_push_tokens", "device_id"): ("uuid", "NO", "NO"),
    ("device_push_tokens", "app_area"): ("app_area", "NO", "NO"),
    ("device_push_tokens", "token"): ("text", "NO", "NO"),
    ("device_push_tokens", "created_at"): ("timestamptz", "NO", "NO"),
    ("device_push_tokens", "updated_at"): ("timestamptz", "NO", "NO"),
}
DEVICE_PUSH_CONSTRAINTS = {
    ("device_push_tokens", "device_push_tokens_pkey"): ("p", "PRIMARY KEY (device_id)"),
    ("device_push_tokens", "device_push_tokens_installation_fkey"): (
        "f", "FOREIGN KEY (device_id, app_area) REFERENCES device_installations(id, app_area) ON DELETE CASCADE"),
    ("device_push_tokens", "device_push_tokens_token_format"): (
        "c", "CHECK (length(token) >= 20 AND length(token) <= 2048 AND token ~ '^[A-Za-z0-9_:.-]+$'::text)"),
    ("device_push_tokens", "device_push_tokens_token_unique"): ("u", "UNIQUE (token)"),
}
DEVICE_PUSH_INDEXES = {
    "device_push_tokens_pkey":
        "CREATE UNIQUE INDEX device_push_tokens_pkey ON public.device_push_tokens USING btree (device_id)",
    "device_push_tokens_token_unique":
        "CREATE UNIQUE INDEX device_push_tokens_token_unique ON public.device_push_tokens USING btree (token)",
}
AI_SUBSCRIPTION_COLUMNS = {
    ("ai_subscriptions", "app"): ("text", "NO", "NO"),
    ("ai_subscriptions", "account_id"): ("text", "NO", "NO"),
    ("ai_subscriptions", "purchase_token_hash"): ("bytea", "NO", "NO"),
    ("ai_subscriptions", "purchase_token"): ("text", "NO", "NO"),
    ("ai_subscriptions", "state"): ("text", "NO", "NO"),
    ("ai_subscriptions", "expires_at"): ("timestamptz", "NO", "NO"),
    ("ai_subscriptions", "auto_renewing"): ("bool", "NO", "NO"),
    ("ai_subscriptions", "verified_at"): ("timestamptz", "NO", "NO"),
    ("ai_subscriptions", "created_at"): ("timestamptz", "NO", "NO"),
    ("ai_subscriptions", "verification_retry_at"): ("timestamptz", "YES", "NO"),
    ("ai_subscriptions", "acknowledged"): ("bool", "NO", "NO"),
    ("ai_subscriptions", "acknowledgement_retry_at"): ("timestamptz", "YES", "NO"),
    ("ai_subscription_token_tombstones", "purchase_token_hash"): ("bytea", "NO", "NO"),
    ("ai_subscription_account_guards", "app"): ("text", "NO", "NO"),
    ("ai_subscription_account_guards", "account_hash"): ("bytea", "NO", "NO"),
    ("ai_subscription_account_guards", "deleted_at"): ("timestamptz", "YES", "NO"),
    ("ai_subscription_account_guards", "verification_revision"): ("int8", "NO", "NO"),
}
AI_SUBSCRIPTION_CONSTRAINTS = {
    ("ai_subscriptions", "ai_subscriptions_pkey"): ("p", "PRIMARY KEY (app, account_id)"),
    ("ai_subscriptions", "ai_subscriptions_token_unique"): ("u", "UNIQUE (purchase_token_hash)"),
    ("ai_subscriptions", "ai_subscriptions_token_length"): ("c", "CHECK (octet_length(purchase_token_hash) = 32)"),
    ("ai_subscriptions", "ai_subscriptions_app_check"): (
        "c", "CHECK (app = ANY (ARRAY['niknolig'::text, 'niknolig-defense'::text]))"),
    ("ai_subscriptions", "ai_subscriptions_account_id_check"): (
        "c", "CHECK (length(account_id) >= 1 AND length(account_id) <= 256)"),
    ("ai_subscriptions", "ai_subscriptions_state"): (
        "c", "CHECK (state = ANY (ARRAY['active'::text, 'canceled'::text, 'grace'::text, "
             "'on_hold'::text, 'expired'::text, 'revoked'::text]))"),
    ("ai_subscription_token_tombstones", "ai_subscription_token_tombstones_pkey"):
        ("p", "PRIMARY KEY (purchase_token_hash)"),
    ("ai_subscription_token_tombstones", "ai_subscription_token_tombstones_hash_length"):
        ("c", "CHECK (octet_length(purchase_token_hash) = 32)"),
    ("ai_subscription_account_guards", "ai_subscription_account_guards_pkey"):
        ("p", "PRIMARY KEY (app, account_hash)"),
    ("ai_subscription_account_guards", "ai_subscription_account_guards_app_check"):
        ("c", "CHECK (app = ANY (ARRAY['niknolig'::text, 'niknolig-defense'::text]))"),
    ("ai_subscription_account_guards", "ai_subscription_account_guards_hash_length"):
        ("c", "CHECK (octet_length(account_hash) = 32)"),
    ("ai_subscription_account_guards", "ai_subscription_account_guards_revision"):
        ("c", "CHECK (verification_revision >= 0)"),
}
AI_SUBSCRIPTION_INDEXES = {
    "ai_subscriptions_pkey":
        "CREATE UNIQUE INDEX ai_subscriptions_pkey ON public.ai_subscriptions USING btree (app, account_id)",
    "ai_subscriptions_token_unique":
        "CREATE UNIQUE INDEX ai_subscriptions_token_unique ON public.ai_subscriptions "
        "USING btree (purchase_token_hash)",
    "ai_subscription_token_tombstones_pkey":
        "CREATE UNIQUE INDEX ai_subscription_token_tombstones_pkey ON public.ai_subscription_token_tombstones "
        "USING btree (purchase_token_hash)",
    "ai_subscription_account_guards_pkey":
        "CREATE UNIQUE INDEX ai_subscription_account_guards_pkey ON public.ai_subscription_account_guards "
        "USING btree (app, account_hash)",
}
AI_CHAT_COLUMNS = {
    ("ai_conversations", "id"): ("uuid", "NO", "NO"),
    ("ai_conversations", "app"): ("text", "NO", "NO"),
    ("ai_conversations", "subject"): ("text", "NO", "NO"),
    ("ai_conversations", "title_encrypted"): ("bytea", "NO", "NO"),
    ("ai_conversations", "message_count"): ("int4", "NO", "NO"),
    ("ai_conversations", "created_at"): ("float8", "NO", "NO"),
    ("ai_conversations", "updated_at"): ("float8", "NO", "NO"),
    ("ai_messages", "id"): ("uuid", "NO", "NO"),
    ("ai_messages", "conversation_id"): ("uuid", "NO", "NO"),
    ("ai_messages", "seq"): ("int4", "NO", "NO"),
    ("ai_messages", "role"): ("text", "NO", "NO"),
    ("ai_messages", "client_id"): ("uuid", "YES", "NO"),
    ("ai_messages", "content_encrypted"): ("bytea", "NO", "NO"),
    ("ai_messages", "created_at"): ("float8", "NO", "NO"),
    ("ai_usage", "app"): ("text", "NO", "NO"),
    ("ai_usage", "subject"): ("text", "NO", "NO"),
    ("ai_usage", "day"): ("date", "NO", "NO"),
    ("ai_usage", "calls"): ("int4", "NO", "NO"),
    ("ai_usage", "input_tokens"): ("int8", "NO", "NO"),
    ("ai_usage", "output_tokens"): ("int8", "NO", "NO"),
    ("ai_usage", "cost_micro_eur"): ("int8", "NO", "NO"),
}
AI_CHAT_CONSTRAINTS = {
    ("ai_conversations", "ai_conversations_pkey"): ("p", "PRIMARY KEY (id)"),
    ("ai_conversations", "ai_conversations_app_check"): ("c", _AI_APP_CHECK),
    ("ai_conversations", "ai_conversations_subject_check"): ("c", _AI_SUBJECT_CHECK),
    ("ai_conversations", "ai_conversations_title_encrypted_check"):
        ("c", "CHECK (octet_length(title_encrypted) >= 29 AND octet_length(title_encrypted) <= 1024)"),
    ("ai_conversations", "ai_conversations_message_count_check"):
        ("c", "CHECK (message_count >= 0 AND message_count <= 400)"),
    ("ai_conversations", "ai_conversations_window"): ("c", "CHECK (updated_at >= created_at)"),
    ("ai_messages", "ai_messages_pkey"): ("p", "PRIMARY KEY (id)"),
    ("ai_messages", "ai_messages_conversation_id_fkey"):
        ("f", "FOREIGN KEY (conversation_id) REFERENCES ai_conversations(id) ON DELETE CASCADE"),
    ("ai_messages", "ai_messages_seq_check"): ("c", "CHECK (seq >= 1)"),
    ("ai_messages", "ai_messages_role_check"):
        ("c", "CHECK (role = ANY (ARRAY['user'::text, 'assistant'::text]))"),
    ("ai_messages", "ai_messages_content_encrypted_check"):
        ("c", "CHECK (octet_length(content_encrypted) >= 29 AND octet_length(content_encrypted) <= 32768)"),
    ("ai_messages", "ai_messages_sequence"): ("u", "UNIQUE (conversation_id, seq)"),
    ("ai_messages", "ai_messages_client_id"): ("u", "UNIQUE (conversation_id, client_id)"),
    ("ai_messages", "ai_messages_client_role"): ("c", "CHECK (client_id IS NULL OR role = 'user'::text)"),
    ("ai_usage", "ai_usage_pkey"): ("p", "PRIMARY KEY (app, subject, day)"),
    ("ai_usage", "ai_usage_app_check"): ("c", _AI_APP_CHECK),
    ("ai_usage", "ai_usage_subject_check"): ("c", _AI_SUBJECT_CHECK),
    ("ai_usage", "ai_usage_calls_check"): ("c", "CHECK (calls >= 0)"),
    ("ai_usage", "ai_usage_input_tokens_check"): ("c", "CHECK (input_tokens >= 0)"),
    ("ai_usage", "ai_usage_output_tokens_check"): ("c", "CHECK (output_tokens >= 0)"),
    ("ai_usage", "ai_usage_cost_micro_eur_check"): ("c", "CHECK (cost_micro_eur >= 0)"),
}
AI_CHAT_INDEXES = {
    "ai_conversations_pkey":
        "CREATE UNIQUE INDEX ai_conversations_pkey ON public.ai_conversations USING btree (id)",
    "ai_conversations_owner_idx":
        "CREATE INDEX ai_conversations_owner_idx ON public.ai_conversations USING btree (app, subject, updated_at)",
    "ai_conversations_updated_idx":
        "CREATE INDEX ai_conversations_updated_idx ON public.ai_conversations USING btree (updated_at)",
    "ai_messages_pkey": "CREATE UNIQUE INDEX ai_messages_pkey ON public.ai_messages USING btree (id)",
    "ai_messages_sequence":
        "CREATE UNIQUE INDEX ai_messages_sequence ON public.ai_messages USING btree (conversation_id, seq)",
    "ai_messages_client_id":
        "CREATE UNIQUE INDEX ai_messages_client_id ON public.ai_messages USING btree (conversation_id, client_id)",
    "ai_usage_pkey": "CREATE UNIQUE INDEX ai_usage_pkey ON public.ai_usage USING btree (app, subject, day)",
    "ai_usage_day_idx": "CREATE INDEX ai_usage_day_idx ON public.ai_usage USING btree (day)",
}
HARDSHIP_COLUMNS = {
    ("defense_hardship_access", "account_id"): ("text", "NO", "NO"),
    ("defense_hardship_access", "started_at"): ("timestamptz", "NO", "NO"),
    ("defense_hardship_access", "ends_at"): ("timestamptz", "NO", "NO"),
}
HARDSHIP_CONSTRAINTS = {
    ("defense_hardship_access", "defense_hardship_access_pkey"): ("p", "PRIMARY KEY (account_id)"),
    ("defense_hardship_access", "defense_hardship_access_account_id_check"):
        ("c", "CHECK (length(account_id) >= 1 AND length(account_id) <= 256)"),
    ("defense_hardship_access", "defense_hardship_access_window"):
        ("c", "CHECK (ends_at = (started_at + '48:00:00'::interval))"),
}
HARDSHIP_INDEXES = {
    "defense_hardship_access_pkey":
        "CREATE UNIQUE INDEX defense_hardship_access_pkey ON public.defense_hardship_access "
        "USING btree (account_id)",
}
ENTITLEMENT_COLUMNS = {
    ("defense_entitlements", "account_id"): ("text", "NO", "NO"),
    ("defense_entitlements", "trial_started_at"): ("timestamptz", "YES", "NO"),
    ("defense_entitlements", "trial_ends_at"): ("timestamptz", "YES", "NO"),
    ("defense_entitlements", "purchase_token_hash"): ("bytea", "YES", "NO"),
    ("defense_entitlements", "purchase_token"): ("text", "YES", "NO"),
    ("defense_entitlements", "purchased_at"): ("timestamptz", "YES", "NO"),
    ("defense_entitlements", "purchase_verified_at"): ("timestamptz", "YES", "NO"),
    ("defense_entitlements", "revoked_at"): ("timestamptz", "YES", "NO"),
    ("defense_entitlements", "created_at"): ("timestamptz", "NO", "NO"),
}
ENTITLEMENT_CONSTRAINTS = {
    ("defense_entitlements", "defense_entitlements_pkey"): ("p", "PRIMARY KEY (account_id)"),
    ("defense_entitlements", "defense_entitlements_purchase_token_hash_key"):
        ("u", "UNIQUE (purchase_token_hash)"),
    ("defense_entitlements", "defense_entitlements_account_id_check"):
        ("c", "CHECK (length(account_id) >= 1 AND length(account_id) <= 256)"),
    ("defense_entitlements", "defense_entitlements_trial_window"):
        ("c", "CHECK (trial_started_at IS NULL AND trial_ends_at IS NULL OR trial_started_at IS NOT NULL "
              "AND trial_ends_at = (trial_started_at + '5 days'::interval))"),
    ("defense_entitlements", "defense_entitlements_purchase_pair"):
        ("c", "CHECK ((purchase_token_hash IS NULL) = (purchased_at IS NULL) AND (purchase_verified_at IS NULL) = "
              "(purchased_at IS NULL) AND (purchase_token IS NULL OR purchased_at IS NOT NULL))"),
    ("defense_entitlements", "defense_entitlements_token_length"):
        ("c", "CHECK (purchase_token_hash IS NULL OR octet_length(purchase_token_hash) = 32)"),
    ("defense_entitlements", "defense_entitlements_revocation_requires_purchase"):
        ("c", "CHECK (revoked_at IS NULL OR purchased_at IS NOT NULL)"),
}
ENTITLEMENT_INDEXES = {
    "defense_entitlements_pkey":
        "CREATE UNIQUE INDEX defense_entitlements_pkey ON public.defense_entitlements USING btree (account_id)",
    "defense_entitlements_purchase_token_hash_key":
        "CREATE UNIQUE INDEX defense_entitlements_purchase_token_hash_key ON public.defense_entitlements "
        "USING btree (purchase_token_hash)",
    "defense_entitlements_active_purchase_idx":
        "CREATE INDEX defense_entitlements_active_purchase_idx ON public.defense_entitlements USING btree "
        "(purchase_verified_at) WHERE ((purchased_at IS NOT NULL) AND (revoked_at IS NULL))",
}
ENTITLEMENT_COLUMNS_V3 = {
    key: value for key, value in ENTITLEMENT_COLUMNS.items()
    if key[1] not in {"purchase_token", "purchase_verified_at", "revoked_at"}
}
ENTITLEMENT_CONSTRAINTS_V3 = {
    **{key: value for key, value in ENTITLEMENT_CONSTRAINTS.items()
       if key[1] != "defense_entitlements_revocation_requires_purchase"},
    ("defense_entitlements", "defense_entitlements_purchase_pair"):
        ("c", "CHECK ((purchase_token_hash IS NULL) = (purchased_at IS NULL))"),
}
ENTITLEMENT_CONSTRAINTS_LEGACY = {
    **ENTITLEMENT_CONSTRAINTS,
    ("defense_entitlements", "defense_entitlements_purchase_pair"):
        ("c", "CHECK ((purchase_token_hash IS NULL) = (purchased_at IS NULL) AND (purchase_token IS NULL) = "
              "(purchased_at IS NULL) AND (purchase_verified_at IS NULL) = (purchased_at IS NULL))"),
}
ENTITLEMENT_INDEXES_V3 = {
    key: value for key, value in ENTITLEMENT_INDEXES.items()
    if key != "defense_entitlements_active_purchase_idx"
}
DEVICE_API_ROLE = "backend_device_api"
DEVICE_API_TABLES = (
    "device_installations", "device_links", "device_challenges", "device_sessions",
    "device_pairings", "device_grants", "device_status", "device_events",
    "device_refresh_history",
)
# Audit and token history are never updated by the API login. Only challenges are pruned and audit rows are
# deleted solely by account erasure, because their detail can hold user-written notices.
DEVICE_API_PRIVILEGES = {
    "defense_hardship_access": "SELECT, INSERT",
    "device_events": "SELECT, INSERT, DELETE",
    "device_refresh_history": "SELECT, INSERT",
    "memory_records": "SELECT, INSERT, UPDATE, DELETE",
    "ai_conversations": "SELECT, INSERT, UPDATE, DELETE",
    "ai_messages": "SELECT, INSERT, DELETE",
    "ai_usage": "SELECT, INSERT, UPDATE, DELETE",
    "device_challenges": "SELECT, INSERT, UPDATE, DELETE",
    "device_push_tokens": "SELECT, INSERT, UPDATE, DELETE",
    "ai_subscriptions": "SELECT, INSERT, UPDATE, DELETE",
    "ai_subscription_token_tombstones": "SELECT, INSERT",
    "ai_subscription_account_guards": "SELECT, INSERT, UPDATE",
    "payment_revenue_events": "SELECT, INSERT, UPDATE",
}
DEVICE_API_COLUMNS = {
    ("device_installations", "public_key"): ("bytea", "YES", "NO"),
    ("device_installations", "display_name"): ("text", "YES", "NO"),
    ("device_challenges", "nonce_hash"): ("bytea", "NO", "NO"),
    ("device_challenges", "device_id"): ("uuid", "NO", "NO"),
    ("device_challenges", "expires_at"): ("timestamptz", "NO", "NO"),
    ("device_challenges", "used_at"): ("timestamptz", "YES", "NO"),
    ("device_challenges", "created_at"): ("timestamptz", "NO", "NO"),
    ("device_sessions", "id"): ("uuid", "NO", "NO"),
    ("device_sessions", "device_id"): ("uuid", "NO", "NO"),
    ("device_sessions", "refresh_hash"): ("bytea", "NO", "NO"),
    ("device_sessions", "expires_at"): ("timestamptz", "NO", "NO"),
    ("device_sessions", "created_at"): ("timestamptz", "NO", "NO"),
    ("device_sessions", "rotated_at"): ("timestamptz", "YES", "NO"),
    ("device_sessions", "revoked_at"): ("timestamptz", "YES", "NO"),
    ("device_sessions", "revoke_reason"): ("text", "YES", "NO"),
    ("device_refresh_history", "refresh_hash"): ("bytea", "NO", "NO"),
    ("device_refresh_history", "session_id"): ("uuid", "NO", "NO"),
    ("device_refresh_history", "consumed_at"): ("timestamptz", "NO", "NO"),
    ("device_pairings", "id"): ("uuid", "NO", "NO"),
    ("device_pairings", "initiator_device_id"): ("uuid", "NO", "NO"),
    ("device_pairings", "claimant_device_id"): ("uuid", "YES", "NO"),
    ("device_pairings", "code_hash"): ("bytea", "NO", "NO"),
    ("device_pairings", "state"): ("text", "NO", "NO"),
    ("device_pairings", "initiator_confirmed_at"): ("timestamptz", "YES", "NO"),
    ("device_pairings", "claimant_confirmed_at"): ("timestamptz", "YES", "NO"),
    ("device_pairings", "link_id"): ("uuid", "YES", "NO"),
    ("device_pairings", "expires_at"): ("timestamptz", "NO", "NO"),
    ("device_pairings", "created_at"): ("timestamptz", "NO", "NO"),
    ("device_grants", "id"): ("uuid", "NO", "NO"),
    ("device_grants", "link_id"): ("uuid", "NO", "NO"),
    ("device_grants", "grantor_device_id"): ("uuid", "NO", "NO"),
    ("device_grants", "grantee_device_id"): ("uuid", "NO", "NO"),
    ("device_grants", "scope"): ("text", "NO", "NO"),
    ("device_grants", "expires_at"): ("timestamptz", "NO", "NO"),
    ("device_grants", "created_at"): ("timestamptz", "NO", "NO"),
    ("device_grants", "revoked_at"): ("timestamptz", "YES", "NO"),
    ("device_status", "device_id"): ("uuid", "NO", "NO"),
    ("device_status", "state"): ("text", "NO", "NO"),
    ("device_status", "detail"): ("text", "YES", "NO"),
    ("device_status", "reported_at"): ("timestamptz", "NO", "NO"),
    ("device_events", "id"): ("int8", "NO", "YES"),
    ("device_events", "device_id"): ("uuid", "NO", "NO"),
    ("device_events", "source_device_id"): ("uuid", "YES", "NO"),
    ("device_events", "link_id"): ("uuid", "YES", "NO"),
    ("device_events", "kind"): ("text", "NO", "NO"),
    ("device_events", "detail"): ("text", "YES", "NO"),
    ("device_events", "created_at"): ("timestamptz", "NO", "NO"),
}
DEVICE_API_DEFAULTS = {
    ("device_challenges", "created_at"): "now()",
    ("device_sessions", "created_at"): "now()",
    ("device_refresh_history", "consumed_at"): "now()",
    ("device_pairings", "state"): "'open'::text",
    ("device_pairings", "created_at"): "now()",
    ("device_grants", "created_at"): "now()",
    ("device_status", "reported_at"): "now()",
    ("device_events", "created_at"): "now()",
}
DEVICE_API_CONSTRAINTS = {
    ("device_installations", "device_installations_public_key_length"):
        ("c", "CHECK (public_key IS NULL OR octet_length(public_key) = 32)"),
    ("device_installations", "device_installations_display_name_length"):
        ("c", "CHECK (display_name IS NULL OR length(display_name) >= 1 AND length(display_name) <= 64)"),
    ("device_challenges", "device_challenges_pkey"): ("p", "PRIMARY KEY (nonce_hash)"),
    ("device_challenges", "device_challenges_device_id_fkey"):
        ("f", "FOREIGN KEY (device_id) REFERENCES device_installations(id) ON DELETE RESTRICT"),
    ("device_sessions", "device_sessions_pkey"): ("p", "PRIMARY KEY (id)"),
    ("device_sessions", "device_sessions_device_id_fkey"):
        ("f", "FOREIGN KEY (device_id) REFERENCES device_installations(id) ON DELETE RESTRICT"),
    ("device_sessions", "device_sessions_refresh_hash_key"): ("u", "UNIQUE (refresh_hash)"),
    ("device_sessions", "device_sessions_reason_requires_revocation"):
        ("c", "CHECK ((revoked_at IS NULL) = (revoke_reason IS NULL))"),
    ("device_refresh_history", "device_refresh_history_pkey"):
        ("p", "PRIMARY KEY (refresh_hash)"),
    ("device_refresh_history", "device_refresh_history_session_id_fkey"):
        ("f", "FOREIGN KEY (session_id) REFERENCES device_sessions(id) ON DELETE RESTRICT"),
    ("device_pairings", "device_pairings_pkey"): ("p", "PRIMARY KEY (id)"),
    ("device_pairings", "device_pairings_initiator_device_id_fkey"):
        ("f", "FOREIGN KEY (initiator_device_id) REFERENCES device_installations(id) ON DELETE RESTRICT"),
    ("device_pairings", "device_pairings_claimant_device_id_fkey"):
        ("f", "FOREIGN KEY (claimant_device_id) REFERENCES device_installations(id) ON DELETE RESTRICT"),
    ("device_pairings", "device_pairings_link_id_fkey"):
        ("f", "FOREIGN KEY (link_id) REFERENCES device_links(id) ON DELETE RESTRICT"),
    ("device_pairings", "device_pairings_state_check"):
        ("c", "CHECK (state = ANY (ARRAY['open'::text, 'claimed'::text, 'confirmed'::text, 'cancelled'::text, 'expired'::text]))"),
    ("device_pairings", "device_pairings_distinct_devices"):
        ("c", "CHECK (claimant_device_id IS NULL OR claimant_device_id <> initiator_device_id)"),
    ("device_grants", "device_grants_pkey"): ("p", "PRIMARY KEY (id)"),
    ("device_grants", "device_grants_link_id_fkey"):
        ("f", "FOREIGN KEY (link_id) REFERENCES device_links(id) ON DELETE RESTRICT"),
    ("device_grants", "device_grants_grantor_device_id_fkey"):
        ("f", "FOREIGN KEY (grantor_device_id) REFERENCES device_installations(id) ON DELETE RESTRICT"),
    ("device_grants", "device_grants_grantee_device_id_fkey"):
        ("f", "FOREIGN KEY (grantee_device_id) REFERENCES device_installations(id) ON DELETE RESTRICT"),
    ("device_grants", "device_grants_scope_check"):
        ("c", "CHECK (scope = ANY (ARRAY['status:read'::text, 'events:read'::text, 'alerts:send'::text]))"),
    ("device_grants", "device_grants_distinct_devices"):
        ("c", "CHECK (grantor_device_id <> grantee_device_id)"),
    ("device_grants", "device_grants_expiry_after_creation"):
        ("c", "CHECK (expires_at > created_at)"),
    ("device_status", "device_status_pkey"): ("p", "PRIMARY KEY (device_id)"),
    ("device_status", "device_status_device_id_fkey"):
        ("f", "FOREIGN KEY (device_id) REFERENCES device_installations(id) ON DELETE RESTRICT"),
    ("device_status", "device_status_state_check"):
        ("c", "CHECK (state = ANY (ARRAY['ok'::text, 'warning'::text, 'alert'::text, 'unknown'::text]))"),
    ("device_status", "device_status_detail_check"):
        ("c", "CHECK (detail IS NULL OR length(detail) <= 200)"),
    ("device_events", "device_events_pkey"): ("p", "PRIMARY KEY (id)"),
    ("device_events", "device_events_device_id_fkey"):
        ("f", "FOREIGN KEY (device_id) REFERENCES device_installations(id) ON DELETE RESTRICT"),
    ("device_events", "device_events_source_device_id_fkey"):
        ("f", "FOREIGN KEY (source_device_id) REFERENCES device_installations(id) ON DELETE RESTRICT"),
    ("device_events", "device_events_link_id_fkey"):
        ("f", "FOREIGN KEY (link_id) REFERENCES device_links(id) ON DELETE RESTRICT"),
    ("device_events", "device_events_kind_check"):
        ("c", "CHECK (kind ~ '^[a-z_]{1,48}$'::text)"),
    ("device_events", "device_events_detail_check"):
        ("c", "CHECK (detail IS NULL OR length(detail) <= 200)"),
}
DEVICE_API_INDEXES = {
    "device_links_open_pair_unique":
        "CREATE UNIQUE INDEX device_links_open_pair_unique ON public.device_links USING btree "
        "(LEAST(first_device_id, second_device_id), GREATEST(first_device_id, second_device_id)) "
        "WHERE (state = ANY (ARRAY['pending'::device_link_state, 'active'::device_link_state]))",
    "device_challenges_expiry_idx":
        "CREATE INDEX device_challenges_expiry_idx ON public.device_challenges USING btree (expires_at)",
    "device_sessions_device_idx":
        "CREATE INDEX device_sessions_device_idx ON public.device_sessions USING btree (device_id)",
    "device_refresh_history_session_idx":
        "CREATE INDEX device_refresh_history_session_idx ON public.device_refresh_history USING btree (session_id)",
    "device_pairings_live_code_unique":
        "CREATE UNIQUE INDEX device_pairings_live_code_unique ON public.device_pairings USING btree "
        "(code_hash) WHERE (state = ANY (ARRAY['open'::text, 'claimed'::text]))",
    "device_pairings_initiator_idx":
        "CREATE INDEX device_pairings_initiator_idx ON public.device_pairings USING btree (initiator_device_id)",
    "device_grants_link_idx":
        "CREATE INDEX device_grants_link_idx ON public.device_grants USING btree (link_id)",
    "device_events_device_idx":
        "CREATE INDEX device_events_device_idx ON public.device_events USING btree (device_id, id DESC)",
}
LOCK_ID = 723046110

# PostgreSQL's canonical deparser output, not constraint names alone. Relation
# identity, type, validation and deferrability are checked separately below.
LEDGER_CONSTRAINTS = {
    ("backend_schema_migrations", "backend_schema_migrations_pkey"):
        ("p", "PRIMARY KEY (version)"),
    ("backend_schema_migrations", "backend_schema_migrations_checksum_check"):
        ("c", "CHECK (checksum ~ '^[0-9a-f]{64}$'::text)"),
}
CONTRACT_CONSTRAINTS = {
    ("device_installations", "device_installations_pkey"): ("p", "PRIMARY KEY (id)"),
    ("device_installations", "device_installations_area_installation_unique"):
        ("u", "UNIQUE (app_area, installation_reference)"),
    ("device_installations", "device_installations_id_area_unique"):
        ("u", "UNIQUE (id, app_area)"),
    ("device_installations", "device_installations_principal_not_empty"):
        ("c", "CHECK (length(btrim(principal_reference)) > 0)"),
    ("device_installations", "device_installations_fingerprint_format"):
        ("c", "CHECK (public_key_fingerprint IS NULL OR public_key_fingerprint ~ '^[0-9a-f]{64}$'::text)"),
    ("device_installations", "device_installations_verified_requires_key"):
        ("c", "CHECK (identity_state <> 'verified'::device_identity_state OR public_key_fingerprint IS NOT NULL)"),
    ("device_installations", "device_installations_verified_timestamp"):
        ("c", "CHECK ((identity_state <> 'verified'::device_identity_state OR verified_at IS NOT NULL) AND (identity_state <> 'pending'::device_identity_state OR verified_at IS NULL))"),
    ("device_installations", "device_installations_revoked_timestamp"):
        ("c", "CHECK ((identity_state = 'revoked'::device_identity_state) = (revoked_at IS NOT NULL))"),
    ("device_links", "device_links_pkey"): ("p", "PRIMARY KEY (id)"),
    ("device_links", "device_links_distinct_devices"):
        ("c", "CHECK (first_device_id <> second_device_id)"),
    ("device_links", "device_links_distinct_app_areas"):
        ("c", "CHECK (first_app_area <> second_app_area)"),
    ("device_links", "device_links_first_device_area"):
        ("f", "FOREIGN KEY (first_device_id, first_app_area) REFERENCES device_installations(id, app_area) ON DELETE RESTRICT"),
    ("device_links", "device_links_second_device_area"):
        ("f", "FOREIGN KEY (second_device_id, second_app_area) REFERENCES device_installations(id, app_area) ON DELETE RESTRICT"),
    ("device_links", "device_links_expiry_after_creation"):
        ("c", "CHECK (expires_at > created_at)"),
    ("device_links", "device_links_activation_timestamp"):
        ("c", "CHECK (state <> 'active'::device_link_state OR activated_at IS NOT NULL)"),
    ("device_links", "device_links_revocation_timestamp"):
        ("c", "CHECK (state <> 'revoked'::device_link_state OR revoked_at IS NOT NULL)"),
}
CONTRACT_INDEXES = {
    "device_installations_area_fingerprint_unique":
        ("device_installations", True, ["app_area", "public_key_fingerprint"],
         "(public_key_fingerprint IS NOT NULL)"),
    "device_links_first_device_idx": ("device_links", False, ["first_device_id"], None),
    "device_links_second_device_idx": ("device_links", False, ["second_device_id"], None),
}
INDEX_SEMANTICS = """
    AND NOT i.indnullsnotdistinct
    AND NOT EXISTS (
        SELECT 1 FROM unnest(
            i.indkey::smallint[], i.indcollation::oid[],
            i.indclass::oid[], i.indoption::smallint[]
        ) AS key(attnum, coll_oid, opclass_oid, options)
        JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = key.attnum
        JOIN pg_opclass op ON op.oid = key.opclass_oid
        WHERE key.coll_oid <> a.attcollation OR NOT op.opcdefault OR key.options <> 0
    )
"""


def migration_text(version):
    return (MIGRATIONS / f"{version}.sql").read_text(encoding="utf-8")


def checksum(version):
    return hashlib.sha256(migration_text(version).encode("utf-8")).hexdigest()


def _records(connection):
    return connection.execute(
        "SELECT version, checksum FROM public.backend_schema_migrations ORDER BY version"
    ).fetchall()


def _check_records(records):
    baseline = [(BASELINE, checksum(BASELINE))]
    contract = baseline + [(CONTRACT, checksum(CONTRACT))]
    device = contract + [(DEVICE_API, checksum(DEVICE_API))]
    revocation = (ENTITLEMENTS_REVOCATION, checksum(ENTITLEMENTS_REVOCATION))
    entitlements = device + [(ENTITLEMENTS, checksum(ENTITLEMENTS))]
    legacy = device + [(ENTITLEMENTS, LEGACY_ENTITLEMENTS_CHECKSUM)]
    hardship = (HARDSHIP_ACCESS, checksum(HARDSHIP_ACCESS))
    memory = (MEMORY_ENGINE, checksum(MEMORY_ENGINE))
    chat = (AI_CHAT, checksum(AI_CHAT))
    push = (DEVICE_PUSH, checksum(DEVICE_PUSH))
    subscriptions = (AI_SUBSCRIPTIONS, checksum(AI_SUBSCRIPTIONS))
    subscription_privacy = (AI_SUBSCRIPTION_PRIVACY, checksum(AI_SUBSCRIPTION_PRIVACY))
    subscription_account_guards = (AI_SUBSCRIPTION_ACCOUNT_GUARDS, checksum(AI_SUBSCRIPTION_ACCOUNT_GUARDS))
    ledger = (PAYMENT_REVENUE_LEDGER, checksum(PAYMENT_REVENUE_LEDGER))
    defense_revenue = (DEFENSE_REVENUE_REVERIFICATION, checksum(DEFENSE_REVENUE_REVERIFICATION))
    tail = [revocation, hardship, memory, chat, push, subscriptions, subscription_privacy,
            subscription_account_guards, ledger, defense_revenue]
    accepted = [baseline, contract, device]
    for head in (entitlements, legacy):
        accepted.extend(head + tail[:count] for count in range(len(tail) + 1))
    if records not in accepted:
        raise RuntimeError("Unknown, incomplete or changed migration history")


def _entitlement_version(records):
    """3: final 003; 4: 003+004; 5: 003-005; 'legacy': first-release 003 that already holds the 004 columns."""
    if len(records) == 4 and records[3][1] == LEGACY_ENTITLEMENTS_CHECKSUM:
        return "legacy"
    return {4: 3, 5: 4, 6: 5, 7: 5, 8: 5, 9: 5, 10: 5, 11: 5, 12: 5, 13: 5, 14: 5}.get(len(records), 0)


def _constraint_checks(expected, message):
    rows = yield (
        "SELECT r.relname, c.conname, c.contype, pg_get_constraintdef(c.oid, true) "
        "FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = r.relnamespace "
        "LEFT JOIN pg_index i ON i.indexrelid = c.conindid "
        "WHERE n.nspname = 'public' AND c.convalidated "
        "AND NOT c.condeferrable AND NOT c.condeferred "
        "AND (c.contype <> 'c' OR NOT c.connoinherit) "
        "AND r.relkind = 'r' AND "
        "(c.contype NOT IN ('p', 'u') OR "
        "(i.indrelid = r.oid AND i.indisunique AND i.indisvalid AND i.indisready "
        "AND i.indimmediate AND i.indpred IS NULL AND i.indexprs IS NULL "
        + INDEX_SEMANTICS + "))"
    )
    actual = {(table, name): (kind, definition) for table, name, kind, definition in rows}
    if any(actual.get(key) != value for key, value in expected.items()):
        raise RuntimeError(message)


def _contract_checks(applied, device_api_applied=False, entitlements_version=0, memory_applied=False,
                     ai_chat_applied=False, device_push_applied=False,
                     ai_subscriptions_applied=False, ai_subscriptions_updated=False,
                     ai_subscription_guards_applied=False, payment_ledger_applied=False):
    rows = yield (
        "SELECT name, to_regclass('public.' || name) IS NOT NULL FROM "
        "(VALUES ('device_installations'), ('device_links')) AS objects(name)"
    )
    if [exists for _, exists in rows] != [applied, applied]:
        raise RuntimeError("Product schema does not match migration history")
    enums = yield (
        "SELECT t.typname, array_agg(e.enumlabel ORDER BY e.enumsortorder) "
        "FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
        "JOIN pg_enum e ON e.enumtypid = t.oid WHERE n.nspname = 'public' "
        "AND t.typname IN ('app_area', 'device_identity_state', 'device_link_state') "
        "GROUP BY t.typname ORDER BY t.typname"
    )
    expected_enums = [
        ("app_area", ["niknolig", "niknolig-defense"]),
        ("device_identity_state", ["pending", "verified", "revoked"]),
        ("device_link_state", ["pending", "active", "revoked", "expired"]),
    ]
    if enums != (expected_enums if applied else []):
        raise RuntimeError("Product enum invariants do not match migration history")
    if not applied:
        return
    yield from _constraint_checks(CONTRACT_CONSTRAINTS, "Required contract constraints have drifted")
    indexes = yield (
        "SELECT idx.relname, tab.relname, i.indisunique, "
        "ARRAY(SELECT pg_get_indexdef(i.indexrelid, k, true) "
        "FROM generate_series(1, i.indnkeyatts) k ORDER BY k), "
        "pg_get_expr(i.indpred, i.indrelid) "
        "FROM pg_index i JOIN pg_class idx ON idx.oid = i.indexrelid "
        "JOIN pg_class tab ON tab.oid = i.indrelid "
        "JOIN pg_namespace n ON n.oid = idx.relnamespace "
        "JOIN pg_namespace tn ON tn.oid = tab.relnamespace "
        "JOIN pg_am am ON am.oid = idx.relam "
        "WHERE n.nspname = 'public' AND tn.nspname = 'public' "
        "AND tab.relkind = 'r' AND am.amname = 'btree' "
        "AND i.indisvalid AND i.indisready AND i.indimmediate "
        "AND i.indnatts = i.indnkeyatts AND i.indexprs IS NULL"
        + INDEX_SEMANTICS
    )
    actual = {name: (table, unique, columns, predicate)
              for name, table, unique, columns, predicate in indexes}
    if any(actual.get(name) != value for name, value in CONTRACT_INDEXES.items()):
        raise RuntimeError("Required contract indexes have drifted")
    if device_api_applied:
        yield from _device_api_schema_checks()
    if entitlements_version:
        yield from _entitlement_schema_checks(entitlements_version)
    yield from _memory_schema_checks(required=memory_applied)
    yield from _ai_chat_schema_checks(required=ai_chat_applied)
    yield from _device_push_schema_checks(required=device_push_applied)
    yield from _ai_subscription_schema_checks(
        required=ai_subscriptions_applied, legacy=ai_subscriptions_applied and not ai_subscriptions_updated,
        guarded=ai_subscription_guards_applied)
    yield from _payment_ledger_schema_checks(required=payment_ledger_applied)


def _entitlement_schema_checks(version=None):
    # The runtime login cannot read the ledger, so without a version it accepts the two
    # final shapes (004, or the first-release 003 that already holds the 004 columns).
    variants = {
        "legacy": (ENTITLEMENT_COLUMNS, ENTITLEMENT_CONSTRAINTS_LEGACY, ENTITLEMENT_INDEXES),
        4: (ENTITLEMENT_COLUMNS, ENTITLEMENT_CONSTRAINTS, ENTITLEMENT_INDEXES),
        5: (ENTITLEMENT_COLUMNS, ENTITLEMENT_CONSTRAINTS, ENTITLEMENT_INDEXES),
        3: (ENTITLEMENT_COLUMNS_V3, ENTITLEMENT_CONSTRAINTS_V3, ENTITLEMENT_INDEXES_V3),
    }
    accepted = [variants[version]] if version is not None else [variants[4], variants["legacy"]]
    exists = yield "SELECT to_regclass('public.defense_entitlements') IS NOT NULL"
    if exists != [(True,)]:
        raise RuntimeError("Required entitlement tables have drifted")
    columns = yield (
        "SELECT c.relname, a.attname, t.typname, "
        "CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END, "
        "CASE WHEN a.attidentity = 'a' THEN 'YES' ELSE 'NO' END "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid JOIN pg_type t ON t.oid = a.atttypid "
        "WHERE n.nspname = 'public' AND c.relname = 'defense_entitlements' "
        "AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped"
    )
    actual_columns = {(table, column): (udt, nullable, identity)
                      for table, column, udt, nullable, identity in columns}
    accepted = [v for v in accepted if actual_columns == v[0]]
    if not accepted:
        raise RuntimeError("Required entitlement columns have drifted")
    constraints = yield (
        "SELECT r.relname, c.conname, c.contype, pg_get_constraintdef(c.oid, true) "
        "FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = r.relnamespace "
        "WHERE n.nspname = 'public' AND r.relname = 'defense_entitlements' "
        "AND c.convalidated AND NOT c.condeferrable AND NOT c.condeferred"
    )
    actual_constraints = {(t, n): (k, d) for t, n, k, d in constraints}
    accepted = [v for v in accepted if actual_constraints == v[1]]
    if not accepted:
        raise RuntimeError("Required entitlement constraints have drifted")
    indexes = yield (
        "SELECT idx.relname, pg_get_indexdef(i.indexrelid), i.indisvalid, i.indisready, "
        "i.indimmediate, am.amname FROM pg_index i JOIN pg_class idx ON idx.oid = i.indexrelid "
        "JOIN pg_class tab ON tab.oid = i.indrelid JOIN pg_namespace n ON n.oid = tab.relnamespace "
        "JOIN pg_am am ON am.oid = idx.relam "
        "WHERE n.nspname = 'public' AND tab.relname = 'defense_entitlements'"
    )
    actual_indexes = {name: definition for name, definition, valid, ready, immediate, method in indexes
                      if valid and ready and immediate and method == "btree"}
    if not any(actual_indexes == v[2] for v in accepted):
        raise RuntimeError("Required entitlement indexes have drifted")
    # Without a ledger version (runtime login) the hardship table is optional until 005 is applied.
    yield from _hardship_schema_checks(required=version == 5)


def _hardship_schema_checks(required):
    exists = yield "SELECT to_regclass('public.defense_hardship_access') IS NOT NULL"
    if exists != [(True,)]:
        if required:
            raise RuntimeError("Required hardship access table has drifted")
        return
    columns = yield (
        "SELECT c.relname, a.attname, t.typname, CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END, "
        "CASE WHEN a.attidentity = 'a' THEN 'YES' ELSE 'NO' END "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid JOIN pg_type t ON t.oid = a.atttypid "
        "WHERE n.nspname = 'public' AND c.relname = 'defense_hardship_access' "
        "AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped"
    )
    if {(t, c): (u, n, i) for t, c, u, n, i in columns} != HARDSHIP_COLUMNS:
        raise RuntimeError("Required hardship access columns have drifted")
    constraints = yield (
        "SELECT r.relname, c.conname, c.contype, pg_get_constraintdef(c.oid, true) "
        "FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = r.relnamespace "
        "WHERE n.nspname = 'public' AND r.relname = 'defense_hardship_access' "
        "AND c.convalidated AND NOT c.condeferrable AND NOT c.condeferred"
    )
    if {(t, n): (k, d) for t, n, k, d in constraints} != HARDSHIP_CONSTRAINTS:
        raise RuntimeError("Required hardship access constraints have drifted")
    indexes = yield (
        "SELECT idx.relname, pg_get_indexdef(i.indexrelid) FROM pg_index i "
        "JOIN pg_class idx ON idx.oid = i.indexrelid JOIN pg_class tab ON tab.oid = i.indrelid "
        "JOIN pg_namespace n ON n.oid = tab.relnamespace WHERE n.nspname = 'public' "
        "AND tab.relname = 'defense_hardship_access' AND i.indisvalid AND i.indisready AND i.indimmediate"
    )
    if dict(indexes) != HARDSHIP_INDEXES:
        raise RuntimeError("Required hardship access indexes have drifted")


def _device_api_schema_checks():
    tables = yield (
        "SELECT name, to_regclass('public.' || name) IS NOT NULL FROM "
        "(VALUES " + ", ".join(f"('{table}')" for table in DEVICE_API_TABLES) + ") AS objects(name)"
    )
    if any(not exists for _, exists in tables):
        raise RuntimeError("Required device API tables have drifted")
    columns = yield (
        "SELECT c.relname, a.attname, t.typname, "
        "CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END, "
        "CASE WHEN a.attidentity = 'a' THEN 'YES' ELSE 'NO' END, "
        "pg_get_expr(d.adbin, d.adrelid) "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid JOIN pg_type t ON t.oid = a.atttypid "
        "LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum "
        "WHERE n.nspname = 'public' AND c.relname IN ("
        + ", ".join(f"'{table}'" for table in DEVICE_API_TABLES) + ") "
        "AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped"
    )
    actual_columns = {(table, column): (udt, nullable, identity)
                      for table, column, udt, nullable, identity, _ in columns}
    if any(actual_columns.get(key) != value for key, value in DEVICE_API_COLUMNS.items()):
        raise RuntimeError("Required device API columns have drifted")
    actual_defaults = {(table, column): default for table, column, _, _, _, default in columns}
    if any(actual_defaults.get(key) != value for key, value in DEVICE_API_DEFAULTS.items()):
        raise RuntimeError("Required device API column defaults have drifted")
    constraints = yield (
        "SELECT r.relname, c.conname, c.contype, pg_get_constraintdef(c.oid, true) "
        "FROM pg_constraint c "
        "JOIN pg_class r ON r.oid = c.conrelid JOIN pg_namespace n ON n.oid = r.relnamespace "
        "WHERE n.nspname = 'public' AND r.relkind = 'r' AND c.convalidated "
        "AND NOT c.condeferrable AND NOT c.condeferred AND c.conname IN ("
        + ", ".join(f"'{name}'" for _, name in DEVICE_API_CONSTRAINTS) + ")"
    )
    actual_constraints = {(table, name): (kind, definition)
                          for table, name, kind, definition in constraints}
    if any(actual_constraints.get(key) != expected
           for key, expected in DEVICE_API_CONSTRAINTS.items()):
        raise RuntimeError("Required device API constraints have drifted")
    indexes = yield (
        "SELECT idx.relname, pg_get_indexdef(i.indexrelid), i.indisvalid, "
        "i.indisready, i.indimmediate, am.amname "
        "FROM pg_index i JOIN pg_class idx ON idx.oid = i.indexrelid "
        "JOIN pg_namespace n ON n.oid = idx.relnamespace JOIN pg_am am ON am.oid = idx.relam "
        "WHERE n.nspname = 'public' AND idx.relname IN ("
        + ", ".join(f"'{name}'" for name in DEVICE_API_INDEXES) + ")"
    )
    actual_indexes = {
        name: definition
        for name, definition, valid, ready, immediate, method in indexes
        if valid and ready and immediate and method == "btree"
    }
    if any(actual_indexes.get(name) != expected
           for name, expected in DEVICE_API_INDEXES.items()):
        raise RuntimeError("Required device API indexes have drifted")


def _memory_schema_checks(required):
    rows = yield (
        "SELECT to_regclass('public.memory_consents') IS NOT NULL, "
        "to_regclass('public.memory_records') IS NOT NULL"
    )
    if rows != [(True, True)]:
        if required or rows != [(False, False)]:
            raise RuntimeError("Required memory tables have drifted")
        return
    columns = yield (
        "SELECT c.relname, a.attname, t.typname, CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END, "
        "CASE WHEN a.attidentity = 'a' THEN 'YES' ELSE 'NO' END "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid JOIN pg_type t ON t.oid = a.atttypid "
        "WHERE n.nspname = 'public' AND c.relname IN ('memory_consents', 'memory_records') "
        "AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped"
    )
    if {(t, c): (u, n, i) for t, c, u, n, i in columns} != MEMORY_COLUMNS:
        raise RuntimeError("Required memory columns have drifted")
    constraints = yield (
        "SELECT r.relname, c.conname, c.contype, pg_get_constraintdef(c.oid, true) "
        "FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = r.relnamespace "
        "WHERE n.nspname = 'public' AND r.relname IN ('memory_consents', 'memory_records') "
        "AND c.convalidated AND NOT c.condeferrable AND NOT c.condeferred"
    )
    if {(t, n): (k, d) for t, n, k, d in constraints} != MEMORY_CONSTRAINTS:
        raise RuntimeError("Required memory constraints have drifted")
    indexes = yield (
        "SELECT idx.relname, pg_get_indexdef(i.indexrelid) FROM pg_index i "
        "JOIN pg_class idx ON idx.oid = i.indexrelid JOIN pg_class tab ON tab.oid = i.indrelid "
        "JOIN pg_namespace n ON n.oid = tab.relnamespace WHERE n.nspname = 'public' "
        "AND tab.relname IN ('memory_consents', 'memory_records') "
        "AND i.indisvalid AND i.indisready AND i.indimmediate"
    )
    if dict(indexes) != MEMORY_INDEXES:
        raise RuntimeError("Required memory indexes have drifted")


def _ai_chat_schema_checks(required):
    names = ", ".join(f"'{table}'" for table in AI_CHAT_TABLES)
    rows = yield (
        "SELECT " + ", ".join(f"to_regclass('public.{table}') IS NOT NULL" for table in AI_CHAT_TABLES)
    )
    absent = [(False,) * len(AI_CHAT_TABLES)]
    if rows != [(True,) * len(AI_CHAT_TABLES)]:
        if required or rows != absent:
            raise RuntimeError("Required AI chat tables have drifted")
        return
    columns = yield (
        "SELECT c.relname, a.attname, t.typname, CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END, "
        "CASE WHEN a.attidentity = 'a' THEN 'YES' ELSE 'NO' END "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid JOIN pg_type t ON t.oid = a.atttypid "
        f"WHERE n.nspname = 'public' AND c.relname IN ({names}) "
        "AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped"
    )
    if {(t, c): (u, n, i) for t, c, u, n, i in columns} != AI_CHAT_COLUMNS:
        raise RuntimeError("Required AI chat columns have drifted")
    constraints = yield (
        "SELECT r.relname, c.conname, c.contype, pg_get_constraintdef(c.oid, true) "
        "FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = r.relnamespace "
        f"WHERE n.nspname = 'public' AND r.relname IN ({names}) "
        "AND c.convalidated AND NOT c.condeferrable AND NOT c.condeferred"
    )
    if {(t, n): (k, d) for t, n, k, d in constraints} != AI_CHAT_CONSTRAINTS:
        raise RuntimeError("Required AI chat constraints have drifted")
    indexes = yield (
        "SELECT idx.relname, pg_get_indexdef(i.indexrelid) FROM pg_index i "
        "JOIN pg_class idx ON idx.oid = i.indexrelid JOIN pg_class tab ON tab.oid = i.indrelid "
        f"JOIN pg_namespace n ON n.oid = tab.relnamespace WHERE n.nspname = 'public' "
        f"AND tab.relname IN ({names}) "
        "AND i.indisvalid AND i.indisready AND i.indimmediate"
    )
    if dict(indexes) != AI_CHAT_INDEXES:
        raise RuntimeError("Required AI chat indexes have drifted")


def _device_push_schema_checks(required):
    rows = yield "SELECT to_regclass('public.device_push_tokens') IS NOT NULL"
    if rows != [(True,)]:
        if required or rows != [(False,)]:
            raise RuntimeError("Required device push tables have drifted")
        return
    columns = yield (
        "SELECT c.relname, a.attname, t.typname, CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END, "
        "CASE WHEN a.attidentity = 'a' THEN 'YES' ELSE 'NO' END "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid JOIN pg_type t ON t.oid = a.atttypid "
        "WHERE n.nspname = 'public' AND c.relname = 'device_push_tokens' "
        "AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped"
    )
    if {(t, c): (u, n, i) for t, c, u, n, i in columns} != DEVICE_PUSH_COLUMNS:
        raise RuntimeError("Required device push columns have drifted")
    constraints = yield (
        "SELECT r.relname, c.conname, c.contype, pg_get_constraintdef(c.oid, true) "
        "FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = r.relnamespace "
        "WHERE n.nspname = 'public' AND r.relname = 'device_push_tokens' "
        "AND c.convalidated AND NOT c.condeferrable AND NOT c.condeferred"
    )
    if {(t, n): (k, d) for t, n, k, d in constraints} != DEVICE_PUSH_CONSTRAINTS:
        raise RuntimeError("Required device push constraints have drifted")
    indexes = yield (
        "SELECT idx.relname, pg_get_indexdef(i.indexrelid) FROM pg_index i "
        "JOIN pg_class idx ON idx.oid = i.indexrelid JOIN pg_class tab ON tab.oid = i.indrelid "
        "JOIN pg_namespace n ON n.oid = tab.relnamespace WHERE n.nspname = 'public' "
        "AND tab.relname = 'device_push_tokens' "
        "AND i.indisvalid AND i.indisready AND i.indimmediate"
    )
    if dict(indexes) != DEVICE_PUSH_INDEXES:
        raise RuntimeError("Required device push indexes have drifted")


def _payment_ledger_schema_checks(required):
    rows = yield "SELECT to_regclass('public.payment_revenue_events') IS NOT NULL"
    if rows != [(bool(required),)]:
        raise RuntimeError("Payment revenue ledger does not match migration history")
    if not required:
        return
    columns = yield (
        "SELECT c.relname, a.attname, t.typname, CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END, "
        "CASE WHEN a.attidentity = 'a' THEN 'YES' ELSE 'NO' END "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid JOIN pg_type t ON t.oid = a.atttypid "
        "WHERE n.nspname = 'public' AND c.relname = 'payment_revenue_events' "
        "AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped"
    )
    if {(t, c): (u, n, i) for t, c, u, n, i in columns} != PAYMENT_LEDGER_COLUMNS:
        raise RuntimeError("Required payment revenue ledger columns have drifted")
    constraints = yield (
        "SELECT r.relname, c.conname, c.contype, pg_get_constraintdef(c.oid, true) "
        "FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = r.relnamespace "
        "WHERE n.nspname = 'public' AND r.relname = 'payment_revenue_events' "
        "AND c.convalidated AND NOT c.condeferrable AND NOT c.condeferred"
    )
    if {(t, n): (k, d) for t, n, k, d in constraints} != PAYMENT_LEDGER_CONSTRAINTS:
        raise RuntimeError("Required payment revenue ledger constraints have drifted")
    indexes = yield (
        "SELECT idx.relname, pg_get_indexdef(i.indexrelid) FROM pg_index i "
        "JOIN pg_class idx ON idx.oid = i.indexrelid JOIN pg_class tab ON tab.oid = i.indrelid "
        "JOIN pg_namespace n ON n.oid = tab.relnamespace WHERE n.nspname = 'public' "
        "AND tab.relname = 'payment_revenue_events' "
        "AND i.indisvalid AND i.indisready AND i.indimmediate"
    )
    if dict(indexes) != PAYMENT_LEDGER_INDEXES:
        raise RuntimeError("Required payment revenue ledger indexes have drifted")


def _ai_subscription_schema_checks(required, legacy=False, guarded=False):
    rows = yield (
        "SELECT name, to_regclass('public.' || name) IS NOT NULL FROM "
        "(VALUES ('ai_subscriptions'), ('ai_subscription_token_tombstones'), "
        "('ai_subscription_account_guards')) AS objects(name)"
    )
    expected_tables = {
        "ai_subscriptions": bool(required),
        "ai_subscription_token_tombstones": bool(required and not legacy),
        "ai_subscription_account_guards": bool(required and guarded),
    }
    if required:
        if dict(rows) != expected_tables:
            raise RuntimeError("Required AI subscription tables have drifted")
    elif dict(rows) != expected_tables:
        raise RuntimeError("Unexpected AI subscription tables have drifted")
    if not required:
        return
    expected_columns = AI_SUBSCRIPTION_COLUMNS
    expected_constraints = AI_SUBSCRIPTION_CONSTRAINTS
    expected_indexes = AI_SUBSCRIPTION_INDEXES
    if not guarded:
        expected_columns = {key: value for key, value in expected_columns.items()
                            if key[0] != "ai_subscription_account_guards"}
        expected_constraints = {key: value for key, value in expected_constraints.items()
                                if key[0] != "ai_subscription_account_guards"}
        expected_indexes = {key: value for key, value in expected_indexes.items()
                            if not key.startswith("ai_subscription_account_guards_")}
    if legacy:
        expected_columns = {
            key: value for key, value in AI_SUBSCRIPTION_COLUMNS.items()
            if key[0] == "ai_subscriptions" and key[1] in {
                "app", "account_id", "purchase_token_hash", "purchase_token", "state",
                "expires_at", "auto_renewing", "verified_at", "created_at"}
        }
        expected_constraints = {
            key: value for key, value in AI_SUBSCRIPTION_CONSTRAINTS.items()
            if key[0] == "ai_subscriptions"
        }
        expected_indexes = {
            key: value for key, value in AI_SUBSCRIPTION_INDEXES.items()
            if key.startswith("ai_subscriptions_")
        }
    table_names = ["ai_subscriptions"]
    if not legacy:
        table_names.append("ai_subscription_token_tombstones")
    if guarded:
        table_names.append("ai_subscription_account_guards")
    tables = ", ".join(f"'{name}'" for name in table_names)
    columns = yield (
        "SELECT c.relname, a.attname, t.typname, CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END, "
        "CASE WHEN a.attidentity = 'a' THEN 'YES' ELSE 'NO' END "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "JOIN pg_attribute a ON a.attrelid = c.oid JOIN pg_type t ON t.oid = a.atttypid "
        f"WHERE n.nspname = 'public' AND c.relname IN ({tables}) "
        "AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped"
    )
    if {(t, c): (u, n, i) for t, c, u, n, i in columns} != expected_columns:
        raise RuntimeError("Required AI subscription columns have drifted")
    constraints = yield (
        "SELECT r.relname, c.conname, c.contype, pg_get_constraintdef(c.oid, true) "
        "FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = r.relnamespace "
        f"WHERE n.nspname = 'public' AND r.relname IN ({tables}) "
        "AND c.convalidated AND NOT c.condeferrable AND NOT c.condeferred"
    )
    if {(t, n): (k, d) for t, n, k, d in constraints} != expected_constraints:
        raise RuntimeError("Required AI subscription constraints have drifted")
    indexes = yield (
        "SELECT idx.relname, pg_get_indexdef(i.indexrelid) FROM pg_index i "
        "JOIN pg_class idx ON idx.oid = i.indexrelid JOIN pg_class tab ON tab.oid = i.indrelid "
        "JOIN pg_namespace n ON n.oid = tab.relnamespace WHERE n.nspname = 'public' "
        f"AND tab.relname IN ({tables}) "
        "AND i.indisvalid AND i.indisready AND i.indimmediate"
    )
    if dict(indexes) != expected_indexes:
        raise RuntimeError("Required AI subscription indexes have drifted")


def _readiness_checks():
    if (yield "SELECT 1") != [(1,)]:
        raise RuntimeError("Database probe failed")
    records = yield "SELECT version, checksum FROM public.backend_schema_migrations ORDER BY version"
    _check_records(records)
    yield from _constraint_checks(LEDGER_CONSTRAINTS, "Migration ledger invariants have drifted")
    entitlements_version = _entitlement_version(records)
    yield from _contract_checks(len(records) >= 2, len(records) >= 3, entitlements_version,
                                len(records) >= 7, len(records) >= 8, len(records) >= 9,
                                len(records) >= 10, len(records) >= 11, len(records) >= 12,
                                len(records) >= 13)


def _run_checks(connection, checks):
    rows = None
    while True:
        try:
            query = checks.send(rows)
        except StopIteration:
            return
        rows = connection.execute(query).fetchall()


def _check_contract_invariants(connection, records):
    _run_checks(connection, _contract_checks(
        len(records) >= 2, len(records) >= 3, _entitlement_version(records),
        len(records) >= 7, len(records) >= 8, len(records) >= 9,
        len(records) >= 10, len(records) >= 11, len(records) >= 12,
                                len(records) >= 13))


def check_ready(connection):
    _run_checks(connection, _readiness_checks())


async def check_ready_async(connection):
    await _run_checks_async(connection, _readiness_checks())


async def _run_checks_async(connection, checks):
    rows = None
    while True:
        try:
            query = checks.send(rows)
        except StopIteration:
            return
        cursor = await connection.execute(query)
        rows = await cursor.fetchall()


def _health_role_checks():
    rows = yield """
        SELECT EXISTS (
            SELECT 1 FROM pg_roles r WHERE r.rolname = 'backend_health' AND (
                r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication
                OR r.rolbypassrls
                OR EXISTS (SELECT 1 FROM pg_auth_members m
                           WHERE m.member = r.oid OR m.roleid = r.oid)
                OR EXISTS (SELECT 1 FROM pg_db_role_setting s WHERE s.setrole = r.oid)
                OR EXISTS (
                    SELECT 1 FROM pg_shdepend d
                    WHERE d.refclassid = 'pg_authid'::regclass AND d.refobjid = r.oid
                    AND NOT (
                        d.deptype = 'a' AND d.objsubid = 0 AND (
                            (d.classid = 'pg_database'::regclass
                             AND d.objid = (SELECT oid FROM pg_database
                                           WHERE datname = current_database()))
                            OR (d.dbid = (SELECT oid FROM pg_database
                                          WHERE datname = current_database()) AND (
                                (d.classid = 'pg_class'::regclass
                                 AND d.objid = 'public.backend_schema_migrations'::regclass)
                                OR (d.classid = 'pg_namespace'::regclass
                                    AND d.objid = 'public'::regnamespace)
                            ))
                        )
                    )
                )
            )
        ) OR EXISTS (
            SELECT 1 FROM (
                SELECT 'SELECT' AS allowed, relacl AS acl FROM pg_class
                WHERE oid = 'public.backend_schema_migrations'::regclass
                UNION ALL
                SELECT 'USAGE', nspacl FROM pg_namespace WHERE nspname = 'public'
                UNION ALL
                SELECT 'CONNECT', datacl FROM pg_database WHERE datname = current_database()
            ) objects CROSS JOIN LATERAL aclexplode(objects.acl) a
            JOIN pg_roles r ON r.oid = a.grantee
            WHERE r.rolname = 'backend_health'
              AND (a.privilege_type <> objects.allowed OR a.is_grantable)
        )
    """
    if rows != [(False,)]:
        raise RuntimeError("Existing health role has unexpected privileges, ownership or memberships")
    # PUBLIC grants are inherited even by NOINHERIT roles.
    rows = yield """
        SELECT has_schema_privilege('backend_health', 'public', 'CREATE')
        OR EXISTS (
            SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
            AND (
                has_table_privilege('backend_health', c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                OR has_any_column_privilege('backend_health', c.oid, 'INSERT,UPDATE,REFERENCES')
                OR (c.oid <> 'public.backend_schema_migrations'::regclass
                    AND has_any_column_privilege('backend_health', c.oid, 'SELECT'))
            )
        )
    """
    if rows != [(False,)]:
        raise RuntimeError("Health role has unexpected effective schema or table privileges")


def _check_health_role(connection):
    _run_checks(connection, _health_role_checks())


async def check_health_ready_async(connection):
    cursor = await connection.execute("SELECT current_user, session_user")
    if await cursor.fetchall() != [("backend_health", "backend_health")]:
        raise RuntimeError("Health runtime requires the dedicated health login")
    await _run_checks_async(connection, _health_role_checks())
    await check_ready_async(connection)


def _configure_health_role(connection, secret_path):
    if not secret_path:
        return
    password = database.read_secret(secret_path)
    # libpq has already resolved keyword overrides, URL, environment and passfile.
    admin_password = connection.info.password
    if not admin_password:
        raise ValueError("Effective migration database password is unavailable")
    if password == admin_password:
        raise ValueError("Health and migration database credentials must differ")
    role = sql.Identifier("backend_health")
    if not connection.execute(
        "SELECT 1 FROM pg_roles WHERE rolname = 'backend_health'"
    ).fetchone():
        connection.execute(sql.SQL("CREATE ROLE {}").format(role))
    _check_health_role(connection)
    connection.execute(
        sql.SQL("ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                "NOREPLICATION NOBYPASSRLS NOINHERIT PASSWORD {}").format(
                    role, sql.Literal(password)
                )
    )
    name = connection.execute("SELECT current_database()").fetchone()[0]
    connection.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
        sql.Identifier(name), role
    ))
    connection.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
    connection.execute(sql.SQL(
        "GRANT SELECT ON public.backend_schema_migrations TO {}"
    ).format(role))


def _apply_script(connection, version):
    # Keep the original SQL unchanged but let the outer transaction own atomicity.
    before, separator, body = migration_text(version).partition("BEGIN;")
    body, end, after = body.rpartition("COMMIT;")
    if not separator or not end or after.strip():
        raise RuntimeError("Migration transaction envelope changed")
    connection.execute(body)
    connection.execute(
        "INSERT INTO public.backend_schema_migrations(version, checksum) VALUES (%s, %s)",
        (version, checksum(version)),
    )


def _device_api_role_checks():
    rows = yield (
        "SELECT EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = 'backend_device_api' AND ("
        "r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls "
        "OR EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = r.oid OR m.roleid = r.oid) "
        "OR EXISTS (SELECT 1 FROM pg_db_role_setting s WHERE s.setrole = r.oid) "
        "OR EXISTS (SELECT 1 FROM pg_shdepend d WHERE d.refclassid = 'pg_authid'::regclass "
        "AND d.refobjid = r.oid AND d.deptype = 'o')))"
    )
    if rows != [(False,)]:
        raise RuntimeError("Existing device API role has unexpected ownership, memberships or attributes")


def _device_api_effective_privilege_checks(*, require_complete=True):
    # Includes privileges inherited from PUBLIC.
    rows = yield (
        "SELECT c.relname, c.relkind, "
        "has_table_privilege('backend_device_api', c.oid, 'SELECT') AS can_select, "
        "has_table_privilege('backend_device_api', c.oid, 'INSERT') AS can_insert, "
        "has_table_privilege('backend_device_api', c.oid, 'UPDATE') AS can_update, "
        "has_table_privilege('backend_device_api', c.oid, 'DELETE') AS can_delete, "
        "has_table_privilege('backend_device_api', c.oid, 'TRUNCATE,REFERENCES,TRIGGER') AS can_admin, "
        "((has_any_column_privilege('backend_device_api', c.oid, 'SELECT') "
        "AND NOT has_table_privilege('backend_device_api', c.oid, 'SELECT')) "
        "OR (has_any_column_privilege('backend_device_api', c.oid, 'INSERT') "
        "AND NOT has_table_privilege('backend_device_api', c.oid, 'INSERT')) "
        "OR (has_any_column_privilege('backend_device_api', c.oid, 'UPDATE') "
        "AND NOT has_table_privilege('backend_device_api', c.oid, 'UPDATE')) "
        "OR (has_any_column_privilege('backend_device_api', c.oid, 'REFERENCES') "
        "AND NOT has_table_privilege('backend_device_api', c.oid, 'REFERENCES'))) AS extra_column_privilege "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')"
    )
    expected = {
        table: {"select", "insert", "update", "delete"} & {
            word.strip().lower() for word in DEVICE_API_PRIVILEGES.get(table, "SELECT, INSERT, UPDATE").split(",")
        }
        for table in DEVICE_API_TABLES + ENTITLEMENT_TABLES + MEMORY_TABLES + AI_CHAT_TABLES + DEVICE_PUSH_TABLES + AI_SUBSCRIPTION_TABLES
    }
    for (name, kind, can_select, can_insert, can_update, can_delete,
         can_admin, extra_column_privilege) in rows:
        actual = {label for label, flag in (
            ("select", can_select), ("insert", can_insert),
            ("update", can_update), ("delete", can_delete)) if flag}
        expected_privileges = expected.get(name, set())
        if (can_admin or extra_column_privilege or kind != "r"
                or not actual <= expected_privileges
                or (require_complete and actual != expected_privileges)):
            raise RuntimeError("Device API role has unexpected effective table privileges")
    rows = yield "SELECT has_schema_privilege('backend_device_api', 'public', 'CREATE')"
    if rows != [(False,)]:
        raise RuntimeError("Device API role may create objects")


def check_device_api_ready(connection):
    identity = connection.execute("SELECT current_user, session_user").fetchone()
    if identity != (DEVICE_API_ROLE, DEVICE_API_ROLE):
        raise RuntimeError("Device API runtime requires the dedicated device API login")
    _run_checks(connection, _device_api_role_checks())
    _run_checks(connection, _device_api_effective_privilege_checks())
    _run_checks(connection, _device_api_schema_checks())


def check_entitlements_ready(connection):
    """Runtime probe for the entitlement API: dedicated login, role privileges, schema 003."""
    check_device_api_ready(connection)
    _run_checks(connection, _entitlement_schema_checks())


def check_memory_ready(connection):
    """Runtime probe for the memory API: dedicated login, role privileges, schema 006."""
    check_device_api_ready(connection)
    _run_checks(connection, _memory_schema_checks(required=True))


def check_ai_chat_ready(connection):
    """Runtime probe for the chat API: dedicated login, role privileges, schema 007."""
    check_device_api_ready(connection)
    _run_checks(connection, _memory_schema_checks(required=True))
    _run_checks(connection, _ai_chat_schema_checks(required=True))


def check_ai_subscriptions_ready(connection):
    """Runtime probe for the AI subscription API: dedicated login, role privileges, schema 011."""
    check_device_api_ready(connection)
    _run_checks(connection, _ai_subscription_schema_checks(required=True, guarded=True))


def _configure_device_api_role(connection, secret_path):
    """Least-privilege login for the device API; refuses pre-existing privileged roles."""
    if not secret_path:
        return
    password = database.read_secret(secret_path)
    if password == connection.info.password:
        raise ValueError("Device API and migration database credentials must differ")
    role = sql.Identifier(DEVICE_API_ROLE)
    if not connection.execute(
        "SELECT 1 FROM pg_roles WHERE rolname = %s", (DEVICE_API_ROLE,)
    ).fetchone():
        connection.execute(sql.SQL("CREATE ROLE {}").format(role))
    _run_checks(connection, _device_api_role_checks())
    _run_checks(connection, _device_api_effective_privilege_checks(require_complete=False))
    connection.execute(
        sql.SQL("ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                "NOREPLICATION NOBYPASSRLS NOINHERIT PASSWORD {}").format(
                    role, sql.Literal(password)))
    name = connection.execute("SELECT current_database()").fetchone()[0]
    connection.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
        sql.Identifier(name), role))
    connection.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
    present = {row[0] for row in connection.execute(
        "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace "
        "AND relname = ANY(%s)", (list(ENTITLEMENT_TABLES + MEMORY_TABLES + AI_CHAT_TABLES + DEVICE_PUSH_TABLES + AI_SUBSCRIPTION_TABLES),)).fetchall()}
    for table in DEVICE_API_TABLES + tuple(
            t for t in ENTITLEMENT_TABLES + MEMORY_TABLES + AI_CHAT_TABLES + DEVICE_PUSH_TABLES + AI_SUBSCRIPTION_TABLES if t in present):
        connection.execute(sql.SQL("REVOKE ALL ON public.{} FROM {}").format(
            sql.Identifier(table), role))
        privileges = DEVICE_API_PRIVILEGES.get(table, "SELECT, INSERT, UPDATE")
        connection.execute(sql.SQL("GRANT " + privileges + " ON public.{} TO {}").format(
            sql.Identifier(table), role))
    _run_checks(connection, _device_api_effective_privilege_checks())


def migrate(connection, *, approve_contract=False, health_secret_path=None,
            approve_device_api=False, device_api_secret_path=None,
            approve_entitlements=False, approve_memory=False, approve_ai_chat=False,
            approve_device_push=False, approve_ai_subscriptions=False):
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
        connection.execute(migration_text(BASELINE))
        records = _records(connection)
        if not records:
            _check_contract_invariants(connection, ())
            connection.execute(
                "INSERT INTO public.backend_schema_migrations(version, checksum) VALUES (%s, %s)",
                (BASELINE, checksum(BASELINE)),
            )
            records = _records(connection)
        _check_records(records)
        _check_contract_invariants(connection, records)
        if approve_contract and len(records) == 1:
            _apply_script(connection, CONTRACT)
            records = _records(connection)
        if approve_device_api:
            if len(records) < 2:
                raise RuntimeError("Device API schema requires the approved contract schema")
            if len(records) == 2:
                _apply_script(connection, DEVICE_API)
                records = _records(connection)
        if approve_entitlements:
            if len(records) < 3:
                raise RuntimeError("Entitlement schema requires the approved device API schema")
            if len(records) == 3:
                _apply_script(connection, ENTITLEMENTS)
                records = _records(connection)
            if len(records) == 4:
                if _entitlement_version(records) == "legacy":
                    # Columns, index and revocation check already exist; align the pair check only.
                    connection.execute(LEGACY_ENTITLEMENTS_BRIDGE)
                    connection.execute(
                        "INSERT INTO public.backend_schema_migrations(version, checksum) VALUES (%s, %s)",
                        (ENTITLEMENTS_REVOCATION, checksum(ENTITLEMENTS_REVOCATION)),
                    )
                else:
                    _apply_script(connection, ENTITLEMENTS_REVOCATION)
                records = _records(connection)
            if len(records) == 5:
                _apply_script(connection, HARDSHIP_ACCESS)
                records = _records(connection)
        if approve_memory:
            if len(records) < 6:
                raise RuntimeError("Memory schema requires the entitlement schema (003-005)")
            if len(records) == 6:
                _apply_script(connection, MEMORY_ENGINE)
                records = _records(connection)
        if approve_ai_chat:
            if len(records) < 7:
                raise RuntimeError("AI chat schema requires the memory schema (006)")
            if len(records) == 7:
                _apply_script(connection, AI_CHAT)
                records = _records(connection)
        if approve_device_push:
            if len(records) < 8:
                raise RuntimeError("Device push schema requires the AI chat schema (007)")
            if len(records) == 8:
                _apply_script(connection, DEVICE_PUSH)
                records = _records(connection)
        if approve_ai_subscriptions:
            if len(records) < 9:
                raise RuntimeError("AI subscription schema requires the device push schema (008)")
            if len(records) == 9:
                _apply_script(connection, AI_SUBSCRIPTIONS)
                records = _records(connection)
            if len(records) == 10:
                _apply_script(connection, AI_SUBSCRIPTION_PRIVACY)
                records = _records(connection)
            if len(records) == 11:
                _apply_script(connection, AI_SUBSCRIPTION_ACCOUNT_GUARDS)
                records = _records(connection)
            if len(records) == 12:
                _apply_script(connection, PAYMENT_REVENUE_LEDGER)
                records = _records(connection)
            if len(records) == 13:
                _apply_script(connection, DEFENSE_REVENUE_REVERIFICATION)
                records = _records(connection)
        check_ready(connection)
        _configure_health_role(connection, health_secret_path)
        if len(records) >= 3:
            _configure_device_api_role(connection, device_api_secret_path)


def _nonempty_file(path):
    return path if path and os.path.getsize(path) > 0 else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--approve-contract-schema", action="store_true",
        help="Apply 001 only AFTER actual architecture/security/data-model approval; not a P0 approval",
    )
    parser.add_argument(
        "--approve-device-api-schema", action="store_true",
        help="Apply 002 (device pairing/session API) after 001; requires release approval",
    )
    parser.add_argument(
        "--approve-entitlements-schema", action="store_true",
        help="Apply 003-005 (Defense trial/purchase entitlements, revocation, hardship access) after 002",
    )
    parser.add_argument(
        "--approve-memory-schema", action="store_true",
        help="Apply 006 (consent-gated, encrypted Elektro-Engel memory) after 005; requires release approval",
    )
    parser.add_argument(
        "--approve-ai-chat-schema", action="store_true",
        help="Apply 007 (encrypted AI chat history and durable usage accounting) after 006; requires release approval",
    )
    parser.add_argument(
        "--approve-device-push-schema", action="store_true",
        help="Apply 008 (Firebase Cloud Messaging push tokens per device installation) after 007; requires release approval",
    )
    parser.add_argument(
        "--approve-ai-subscriptions-schema", action="store_true",
        help="Apply 009-012 (optional extended-AI subscriptions and the verified payment revenue ledger) after 008; requires release approval",
    )
    args = parser.parse_args()
    try:
        with database.connect() as connection:
            migrate(
                connection,
                approve_contract=args.approve_contract_schema
                or os.environ.get("APPROVE_CONTRACT_SCHEMA") == "1",
                health_secret_path=os.environ.get("HEALTH_DB_PASSWORD_FILE"),
                approve_device_api=args.approve_device_api_schema
                or os.environ.get("APPROVE_DEVICE_API_SCHEMA") == "1",
                approve_entitlements=args.approve_entitlements_schema
                or os.environ.get("APPROVE_ENTITLEMENTS_SCHEMA") == "1",
                approve_memory=args.approve_memory_schema
                or os.environ.get("APPROVE_MEMORY_SCHEMA") == "1",
                approve_ai_chat=args.approve_ai_chat_schema
                or os.environ.get("APPROVE_AI_CHAT_SCHEMA") == "1",
                approve_device_push=args.approve_device_push_schema
                or os.environ.get("APPROVE_DEVICE_PUSH_SCHEMA") == "1",
                approve_ai_subscriptions=args.approve_ai_subscriptions_schema
                or os.environ.get("APPROVE_AI_SUBSCRIPTIONS_SCHEMA") == "1",
                device_api_secret_path=_nonempty_file(os.environ.get("DEVICE_API_DB_PASSWORD_FILE")),
            )
    except Exception:
        raise SystemExit("Migration failed; database unavailable, unapproved drift, or invalid history.") from None
    print("Health runtime migration complete. No product or SecurityChain-P0 approval is implied.")


if __name__ == "__main__":
    main()
