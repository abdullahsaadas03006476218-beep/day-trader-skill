import unittest
import os
from unittest.mock import patch

from railway_app.risk_gate import assess_planned_risk


BASE = dict(
    symbol="BTCUSD", side="BUY", entry=100.0, stop=99.0, lots=0.001,
    contract_size=1.0, spread_cost_usd=0.01, commission_cost_usd=0.01,
    slippage_reserve_usd=0.01, financing_reserve_usd=0.0,
    broker_quote_verified=True, contract_spec_verified=True,
)


class BrokerAwareRiskGateTests(unittest.TestCase):
    def test_within_cap_passes_only_for_manual_review(self):
        result = assess_planned_risk(**BASE)
        self.assertEqual(result["status"], "PASS FOR MANUAL REVIEW")
        self.assertEqual(result["planned_loss_usd"], 0.031)
        self.assertTrue(result["manual_only"])
        self.assertFalse(result["orders_placed"])

    def test_costs_count_toward_hard_cap(self):
        args = dict(BASE, spread_cost_usd=0.20, commission_cost_usd=0.20,
                    slippage_reserve_usd=0.11)
        result = assess_planned_risk(**args)
        self.assertEqual(result["status"], "NO TRADE")
        self.assertGreater(result["planned_loss_usd"], 0.50)

    def test_missing_broker_quote_fails_closed(self):
        result = assess_planned_risk(**dict(BASE, broker_quote_verified=False))
        self.assertEqual(result["status"], "NO TRADE")
        self.assertIn("broker bid/ask", result["reason"])

    def test_unverified_contract_fails_closed(self):
        result = assess_planned_risk(**dict(BASE, contract_spec_verified=False))
        self.assertEqual(result["status"], "NO TRADE")
        self.assertIn("contract specification", result["reason"])

    def test_wrong_side_stop_is_rejected(self):
        result = assess_planned_risk(**dict(BASE, stop=101.0))
        self.assertEqual(result["status"], "NO TRADE")

    def test_zero_or_nan_inputs_are_rejected(self):
        for value in (0, float("nan"), float("inf")):
            result = assess_planned_risk(**dict(BASE, lots=value))
            self.assertEqual(result["status"], "NO TRADE")

    def test_sell_direction_and_costs_are_supported(self):
        result = assess_planned_risk(**dict(BASE, side="SELL", entry=100.0, stop=101.0))
        self.assertEqual(result["status"], "PASS FOR MANUAL REVIEW")

    def test_configured_cap_cannot_exceed_hard_ceiling(self):
        from railway_app.risk_gate import configured_risk_cap_usd
        with patch.dict(os.environ, {"TRADER_MAX_LOSS_PER_TRADE_USD": "25"}):
            self.assertEqual(configured_risk_cap_usd(), 0.50)

    def test_configured_cap_can_be_tighter(self):
        from railway_app.risk_gate import configured_risk_cap_usd
        with patch.dict(os.environ, {"TRADER_MAX_LOSS_PER_TRADE_USD": "0.20"}):
            self.assertEqual(configured_risk_cap_usd(), 0.20)

    def test_invalid_configured_cap_fails_closed(self):
        result = assess_planned_risk(**BASE)
        with patch.dict(os.environ, {"TRADER_MAX_LOSS_PER_TRADE_USD": "NaN"}):
            result = assess_planned_risk(**BASE)
        self.assertEqual(result["status"], "NO TRADE")

    def test_market_analysis_readiness_blocks_without_broker_verification(self):
        from railway_app.risk_gate import broker_readiness_gate
        result = broker_readiness_gate("XAUUSD")
        self.assertEqual(result["status"], "NO TRADE")
        self.assertFalse(result["broker_quote_verified"])
        self.assertFalse(result["contract_spec_verified"])
        self.assertFalse(result["orders_placed"])

    def test_unknown_side_is_rejected(self):
        result = assess_planned_risk(**dict(BASE, side="HOLD"))
        self.assertEqual(result["status"], "NO TRADE")


if __name__ == "__main__":
    unittest.main()
