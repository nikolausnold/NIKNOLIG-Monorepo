-- Store-verified payment ledger for the revenue-based AI budget (additive; 000-011 are unchanged).
-- Applied with --approve-ai-subscriptions-schema (APPROVE_AI_SUBSCRIPTIONS_SCHEMA=1) and only after 011.
BEGIN;

-- One row per verified store payment (one-time purchase or subscription renewal). The event key is the
-- primary key, so the same payment is counted at most once no matter how often it is re-verified, restored
-- or redeemed. Rows hold no account identifier and survive account deletion, so the monthly budget cannot be
-- reset or inflated by deleting and recreating accounts. Refunds set voided_at.
CREATE TABLE payment_revenue_events (
    event_key_hash BYTEA NOT NULL,
    store TEXT NOT NULL,
    kind TEXT NOT NULL,
    source_token_hash BYTEA NOT NULL,
    paid_at TIMESTAMPTZ NOT NULL,
    verified_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    voided_at TIMESTAMPTZ,
    CONSTRAINT payment_revenue_events_pkey PRIMARY KEY (event_key_hash),
    CONSTRAINT payment_revenue_events_key_length CHECK (octet_length(event_key_hash) = 32),
    CONSTRAINT payment_revenue_events_token_length CHECK (octet_length(source_token_hash) = 32),
    CONSTRAINT payment_revenue_events_store CHECK (store IN ('apple', 'google_play')),
    CONSTRAINT payment_revenue_events_kind CHECK (kind IN ('subscription', 'purchase'))
);

-- Existing Defense purchases keep counting under the same key scheme (the purchase token hash).
INSERT INTO payment_revenue_events (event_key_hash, store, kind, source_token_hash, paid_at, verified_at, voided_at)
SELECT purchase_token_hash,
       CASE WHEN left(purchase_token, 6) = 'apple:' THEN 'apple' ELSE 'google_play' END,
       'purchase', purchase_token_hash, purchased_at, purchase_verified_at, revoked_at
FROM defense_entitlements
WHERE purchased_at IS NOT NULL AND purchase_token_hash IS NOT NULL
ON CONFLICT DO NOTHING;

COMMIT;
