"""Operator-approved AI budget: monthly ceiling derived from verified revenue and operating costs.

The ceiling is enforced inside the usage ledger transaction (chat_store.UsageLedger.reserve), so it
holds across concurrent requests and API processes. All amounts are whole micro-USD.

    ceiling = min(approved cap, base allowance + max(0, revenue - operating cost) * share / 100)

Revenue is counted only from server-verified state: unexpired paid subscriptions and non-revoked
Defense purchases of the current UTC month, each at an operator-configured net amount (after store
fees and tax). Refunds, cancellations and expiry therefore lower the ceiling immediately.
Without the dynamic policy the static, explicitly approved monthly cap applies.
"""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_MONTHLY_BUDGET = 10_000_000  # safe default; anything higher needs AI_BUDGET_APPROVED_MICRO_USD
SUBSCRIPTION_STATES = ("active", "canceled", "grace")
SUBSCRIPTION_VERIFICATION_MAX_AGE_SECONDS = 3600
PURCHASE_VERIFICATION_MAX_AGE_SECONDS = 6 * 3600


@dataclass(frozen=True)
class BudgetPolicy:
    approved_cap: int
    base_allowance: int = 0
    revenue_share_percent: int = 0
    operating_cost: int = 0
    net_subscription: int = 0
    net_purchase: int = 0

    def __post_init__(self):
        ints = (self.approved_cap, self.base_allowance, self.operating_cost,
                self.net_subscription, self.net_purchase, self.revenue_share_percent)
        if any(type(v) is not int or v < 0 for v in ints) or self.approved_cap < 1:
            raise ValueError("invalid budget policy")
        if self.revenue_share_percent > 100:
            raise ValueError("invalid budget policy")

    def ceiling(self, subscriptions: int, purchases: int) -> int:
        revenue = subscriptions * self.net_subscription + purchases * self.net_purchase
        funded = max(0, revenue - self.operating_cost) * self.revenue_share_percent // 100
        return min(self.approved_cap, self.base_allowance + funded)

    def monthly_ceiling(self, connection, month_start) -> int:
        """Reads verified revenue drivers on `connection` (inside the ledger transaction)."""
        subscriptions = purchases = 0
        if connection.execute("SELECT to_regclass('public.ai_subscriptions')").fetchone()[0] is not None:
            subscriptions = connection.execute(
                "SELECT count(*) FROM ai_subscriptions WHERE state = ANY(%s) AND expires_at > now() "
                "AND verified_at >= now() - make_interval(secs => %s)",
                (list(SUBSCRIPTION_STATES), SUBSCRIPTION_VERIFICATION_MAX_AGE_SECONDS)).fetchone()[0]
        if connection.execute("SELECT to_regclass('public.defense_entitlements')").fetchone()[0] is not None:
            purchases = connection.execute(
                "SELECT count(*) FROM defense_entitlements WHERE purchased_at IS NOT NULL "
                "AND revoked_at IS NULL AND purchase_verified_at >= "
                "now() - make_interval(secs => %s) "
                "AND (purchased_at AT TIME ZONE 'UTC')::date >= %s",
                (PURCHASE_VERIFICATION_MAX_AGE_SECONDS, month_start)).fetchone()[0]
        return self.ceiling(subscriptions, purchases)


def _int(env, name, default=0):
    raw = env.get(name)
    if raw is None or not str(raw).strip():
        return default
    return int(str(raw).strip())


def approved_monthly_cap(env) -> int:
    """Static monthly cap: up to 10 USD by default, higher only with a matching explicit approval."""
    cap = _int(env, "CHAT_GLOBAL_MONTHLY_COST_MICRO_USD", DEFAULT_MONTHLY_BUDGET)
    if cap < 1:
        raise ValueError("invalid monthly budget")
    if cap > DEFAULT_MONTHLY_BUDGET and _int(env, "AI_BUDGET_APPROVED_MICRO_USD", 0) != cap:
        raise ValueError("monthly budget above the default requires AI_BUDGET_APPROVED_MICRO_USD")
    return cap


def policy_from_environment(env):
    """None unless AI_DYNAMIC_BUDGET=1; raises ValueError for invalid or unapproved configuration."""
    if env.get("AI_DYNAMIC_BUDGET") != "1":
        approved_monthly_cap(env)
        return None
    return BudgetPolicy(
        approved_cap=approved_monthly_cap(env),
        base_allowance=_int(env, "AI_BUDGET_BASE_ALLOWANCE_MICRO_USD"),
        revenue_share_percent=_int(env, "AI_BUDGET_REVENUE_SHARE_PERCENT"),
        operating_cost=_int(env, "AI_OPERATING_COST_MICRO_USD"),
        net_subscription=_int(env, "AI_NET_SUBSCRIPTION_MICRO_USD"),
        net_purchase=_int(env, "AI_NET_PURCHASE_MICRO_USD"))
