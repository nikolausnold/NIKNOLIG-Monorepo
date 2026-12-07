-- Forward migration for 003 (which stays immutable): Play re-verification and revocation.
-- Applied only with --approve-entitlements-schema and only after 003.
BEGIN;

ALTER TABLE defense_entitlements
    ADD COLUMN purchase_token TEXT,
    ADD COLUMN purchase_verified_at TIMESTAMPTZ,
    ADD COLUMN revoked_at TIMESTAMPTZ;

-- Existing purchases were verified by Google Play when they were recorded and keep
-- their access. Their raw tokens were never stored (003 kept only a hash), so they
-- cannot be re-verified until the owner's app restores the purchase, which backfills
-- the token; until then they are treated as verified at purchase time.
UPDATE defense_entitlements
   SET purchase_verified_at = purchased_at
 WHERE purchased_at IS NOT NULL;

ALTER TABLE defense_entitlements DROP CONSTRAINT defense_entitlements_purchase_pair;
ALTER TABLE defense_entitlements
    ADD CONSTRAINT defense_entitlements_purchase_pair
        CHECK ((purchase_token_hash IS NULL) = (purchased_at IS NULL)
            AND (purchase_verified_at IS NULL) = (purchased_at IS NULL)
            AND (purchase_token IS NULL OR purchased_at IS NOT NULL)),
    ADD CONSTRAINT defense_entitlements_revocation_requires_purchase
        CHECK (revoked_at IS NULL OR purchased_at IS NOT NULL);

CREATE INDEX defense_entitlements_active_purchase_idx
    ON defense_entitlements (purchase_verified_at)
    WHERE purchased_at IS NOT NULL AND revoked_at IS NULL;

COMMIT;
