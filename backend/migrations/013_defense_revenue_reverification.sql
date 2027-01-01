-- Earlier versions recorded purchases and subscriptions without proving revenue eligibility.
-- Reverification can restore eligible rows; events without a token remain excluded.
BEGIN;

UPDATE payment_revenue_events SET voided_at = now()
WHERE kind = 'purchase' AND voided_at IS NULL;

UPDATE payment_revenue_events SET verified_at = '1970-01-01 00:00:00+00'::timestamptz
WHERE kind = 'subscription';

UPDATE defense_entitlements SET purchase_verified_at = '1970-01-01 00:00:00+00'::timestamptz
WHERE purchased_at IS NOT NULL AND revoked_at IS NULL AND purchase_token IS NOT NULL;

UPDATE ai_subscriptions SET verified_at = '1970-01-01 00:00:00+00'::timestamptz,
    verification_retry_at = NULL
WHERE state IN ('active', 'canceled', 'grace', 'on_hold');

COMMIT;
