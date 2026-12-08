-- Retry Play operations without repeating them on every request and retain only token hashes on deletion.
BEGIN;

ALTER TABLE ai_subscriptions
    ADD COLUMN verification_retry_at TIMESTAMPTZ,
    ADD COLUMN acknowledged BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN acknowledgement_retry_at TIMESTAMPTZ;

CREATE TABLE ai_subscription_token_tombstones (
    purchase_token_hash BYTEA PRIMARY KEY,
    CONSTRAINT ai_subscription_token_tombstones_hash_length
        CHECK (octet_length(purchase_token_hash) = 32)
);

INSERT INTO ai_subscription_token_tombstones (purchase_token_hash)
SELECT purchase_token_hash FROM ai_subscriptions
ON CONFLICT DO NOTHING;

COMMIT;
