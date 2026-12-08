-- Coordinate purchase verification with account deletion without retaining raw account IDs.
BEGIN;

CREATE TABLE ai_subscription_account_guards (
    app TEXT NOT NULL,
    account_hash BYTEA NOT NULL,
    deleted_at TIMESTAMPTZ,
    verification_revision BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT ai_subscription_account_guards_pkey PRIMARY KEY (app, account_hash),
    CONSTRAINT ai_subscription_account_guards_app_check
        CHECK (app IN ('niknolig', 'niknolig-defense')),
    CONSTRAINT ai_subscription_account_guards_hash_length
        CHECK (octet_length(account_hash) = 32),
    CONSTRAINT ai_subscription_account_guards_revision
        CHECK (verification_revision >= 0)
);

COMMIT;
