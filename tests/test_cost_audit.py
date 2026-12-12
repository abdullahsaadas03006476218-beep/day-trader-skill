import unittest
from unittest.mock import patch
from railway_app.cost_audit import audit_trade_costs


BASE = dict(
    symbol="BTCUSD", side="BUY", entry=60000, stop=59900,
    lots=0.001, contract_size=1,
    spread_cost_usd=0.01, commission_cost_usd=0.01,
    slippage_reserve_usd=0.02, financing_reserve_usd=0.0,
)


class CostAuditTests(unittest.TestCase):
    def test_costs_are_included_and_below_cap_but_never_approved(self):
        result = audit_trade_costs(**BASE)
        self.assertEqual(result["price_risk_usd"], 0.1)
        self.assertEqual(result["total_cost_reserve_usd"], 0.04)
        self.assertEqual(result["estimated_planned_loss_usd"], 0.14)
        self.assertEqual(result["risk_math_status"], "WITHIN_CAP")
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertFalse(result["broker_quote_verified"])
        self.assertFalse(result["contract_spec_verified"])
        self.assertFalse(result["orders_placed"])

    def test_costs_can_push_trade_over_hard_cap(self):
        args = dict(BASE, spread_cost_usd=0.20, commission_cost_usd=0.20,
                    slippage_reserve_usd=0.11)
        result = audit_trade_costs(**args)
        self.assertEqual(result["risk_math_status"], "EXCEEDS_CAP")
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertGreater(result["estimated_planned_loss_usd"], 0.50)

    def test_sell_stop_direction(self):
        result = audit_trade_costs(**dict(BASE, side="SELL", stop=60100))
        self.assertEqual(result["decision"], "NO TRADE")

    def test_invalid_or_nonfinite_inputs_rejected(self):
        for value in (0, -1, float("nan"), float("inf")):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    audit_trade_costs(**dict(BASE, lots=value))

    def test_invalid_stop_direction_rejected(self):
        with self.assertRaisesRegex(ValueError, "BUY stop"):
            audit_trade_costs(**dict(BASE, stop=60001))

    def test_only_supported_symbols(self):
        with self.assertRaisesRegex(ValueError, "BTCUSD or XAUUSD"):
            audit_trade_costs(**dict(BASE, symbol="EURUSD"))

    def test_cap_never_exceeds_half_dollar(self):
        with patch("railway_app.cost_audit.configured_risk_cap_usd", return_value=0.50):
            result = audit_trade_costs(**BASE)
        self.assertLessEqual(result["max_planned_loss_usd"], 0.50)


if __name__ == "__main__":
    unittest.main()
