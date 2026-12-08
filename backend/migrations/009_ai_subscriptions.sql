-- Optional extended-AI subscription (4.99 EUR per month, Google Play) for both apps
-- (additive; 000-008 are unchanged).
-- Applied only with --approve-ai-subscriptions-schema (APPROVE_AI_SUBSCRIPTIONS_SCHEMA=1) and only after 008.
BEGIN;

-- One row per (app, account). The purchase token is unique across all rows, so one Google Play
-- subscription can never unlock a second account. Only the hash is used for lookups; the raw token is
-- kept solely to re-verify the subscription with Google Play (renewal, cancellation, refund, expiry).
CREATE TABLE ai_subscriptions (
    app TEXT NOT NULL CHECK (app IN ('niknolig', 'niknolig-defense')),
    account_id TEXT NOT NULL CHECK (length(account_id) BETWEEN 1 AND 256),
    purchase_token_hash BYTEA NOT NULL,
    purchase_token TEXT NOT NULL,
    state TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    auto_renewing BOOLEAN NOT NULL,
    verified_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ai_subscriptions_pkey PRIMARY KEY (app, account_id),
    CONSTRAINT ai_subscriptions_token_unique UNIQUE (purchase_token_hash),
    CONSTRAINT ai_subscriptions_token_length CHECK (octet_length(purchase_token_hash) = 32),
    CONSTRAINT ai_subscriptions_state CHECK (state IN ('active', 'canceled', 'grace', 'on_hold', 'expired', 'revoked'))
);

COMMIT;
