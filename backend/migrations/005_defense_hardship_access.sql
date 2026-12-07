-- Defense hardship access (additive; 000-004 are unchanged).
-- Applied together with 003/004 by --approve-entitlements-schema, and only after 004.
BEGIN;

-- One separate, single-use 48-hour access window per authenticated Defense account.
-- The API login may only insert; a window can never be extended or restarted.
CREATE TABLE defense_hardship_access (
    account_id TEXT PRIMARY KEY CHECK (length(account_id) BETWEEN 1 AND 256),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ends_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT defense_hardship_access_window
        CHECK (ends_at = started_at + interval '48 hours')
);

COMMIT;
