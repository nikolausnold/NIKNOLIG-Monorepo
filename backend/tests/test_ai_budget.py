import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ai_budget as budget


class PolicyTests(unittest.TestCase):
    def policy(self, **overrides):
        values = dict(approved_cap=50_000_000, base_allowance=2_000_000, revenue_share_percent=50,
                      operating_cost=3_000_000, net_subscription=3_500_000, net_purchase=3_500_000)
        values.update(overrides)
        return budget.BudgetPolicy(**values)

    def test_ceiling_follows_verified_revenue_after_operating_costs(self):
        policy = self.policy()
        self.assertEqual(2_000_000, policy.ceiling(0, 0))
        self.assertEqual(2_000_000, self.policy(net_subscription=3_000_000).ceiling(1, 0))  # no surplus, no funding
        self.assertEqual(2_000_000 + (10 * 3_500_000 - 3_000_000) // 2, policy.ceiling(4, 6))

    def test_refunds_and_expiry_lower_the_ceiling(self):
        policy = self.policy()
        self.assertGreater(policy.ceiling(10, 0), policy.ceiling(2, 0))

    def test_ceiling_never_exceeds_the_approved_cap(self):
        self.assertEqual(5_000_000, self.policy(approved_cap=5_000_000).ceiling(1000, 1000))

    def test_invalid_policies_are_rejected(self):
        for bad in ({"approved_cap": 0}, {"revenue_share_percent": 101}, {"operating_cost": -1},
                    {"base_allowance": 1.5}):
            with self.assertRaises(ValueError):
                self.policy(**bad)


class EnvironmentTests(unittest.TestCase):
    def test_dynamic_budget_is_opt_in(self):
        self.assertIsNone(budget.policy_from_environment({}))
        policy = budget.policy_from_environment({
            "AI_DYNAMIC_BUDGET": "1", "AI_BUDGET_REVENUE_SHARE_PERCENT": "40",
            "AI_NET_SUBSCRIPTION_MICRO_USD": "3000000"})
        self.assertEqual((10_000_000, 40, 0), (policy.approved_cap, policy.revenue_share_percent, policy.base_allowance))

    def test_cap_above_default_is_rejected_without_matching_approval(self):
        env = {"AI_DYNAMIC_BUDGET": "1", "CHAT_GLOBAL_MONTHLY_COST_MICRO_USD": "30000000"}
        with self.assertRaises(ValueError):
            budget.policy_from_environment(env)
        env["AI_BUDGET_APPROVED_MICRO_USD"] = "30000000"
        self.assertEqual(30_000_000, budget.policy_from_environment(env).approved_cap)


if __name__ == "__main__":
    unittest.main()
