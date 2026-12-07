-- NIKNOLIG Defense entitlements (additive; 000-002 are unchanged).
-- Applied only with --approve-entitlements-schema and only after 002.
BEGIN;

-- One row per authenticated Defense account. The five-day trial can be started
-- exactly once; the one-time purchase is bound to one Play purchase token. The raw
-- token is kept only so purchases can be re-verified (refund/revocation); the
-- hash enforces one account per token. revoked_at removes purchase access.
CREATE TABLE defense_entitlements (
    account_id TEXT PRIMARY KEY CHECK (length(account_id) BETWEEN 1 AND 256),
    trial_started_at TIMESTAMPTZ,
    trial_ends_at TIMESTAMPTZ,
    purchase_token_hash BYTEA UNIQUE,
    purchase_token TEXT,
    purchased_at TIMESTAMPTZ,
    purchase_verified_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT defense_entitlements_trial_window
        CHECK ((trial_started_at IS NULL AND trial_ends_at IS NULL)
            OR (trial_started_at IS NOT NULL
                AND trial_ends_at = trial_started_at + interval '5 days')),
    CONSTRAINT defense_entitlements_purchase_pair
        CHECK ((purchase_token_hash IS NULL) = (purchased_at IS NULL)
            AND (purchase_token IS NULL) = (purchased_at IS NULL)
            AND (purchase_verified_at IS NULL) = (purchased_at IS NULL)),
    CONSTRAINT defense_entitlements_token_length
        CHECK (purchase_token_hash IS NULL OR octet_length(purchase_token_hash) = 32),
    CONSTRAINT defense_entitlements_revocation_requires_purchase
        CHECK (revoked_at IS NULL OR purchased_at IS NOT NULL)
);

-- Cheap lookup for reconciliation of purchases that are currently active.
CREATE INDEX defense_entitlements_active_purchase_idx
    ON defense_entitlements (purchase_verified_at)
    WHERE purchased_at IS NOT NULL AND revoked_at IS NULL;

COMMIT;
