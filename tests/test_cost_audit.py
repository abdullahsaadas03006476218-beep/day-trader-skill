import unittest
from unittest.mock import patch
from railway_app.cost_audit import audit_trade_costs


BASE = dict(symbol="BTCUSD", side="BUY", entry=60000, stop=59900,
            lots=0.001, contract_size=1, spread_cost_usd=0.01,
            commission_cost_usd=0.01, slippage_reserve_usd=0.02,
            financing_reserve_usd=0.0)


class CostAuditTests(unittest.TestCase):
    def test_costs_included_but_never_approved(self):
        r = audit_trade_costs(**BASE)
        self.assertEqual(r["price_risk_usd"], 0.1)
        self.assertEqual(r["total_cost_reserve_usd"], 0.04)
        self.assertEqual(r["estimated_planned_loss_usd"], 0.14)
        self.assertEqual(r["risk_math_status"], "WITHIN_CAP")
        self.assertEqual(r["decision"], "NO TRADE")
        self.assertFalse(r["broker_quote_verified"])
        self.assertFalse(r["orders_placed"])

    def test_costs_can_exceed_cap(self):
        r = audit_trade_costs(**dict(BASE, spread_cost_usd=0.2,
            commission_cost_usd=0.2, slippage_reserve_usd=0.11))
        self.assertEqual(r["risk_math_status"], "EXCEEDS_CAP")
        self.assertGreater(r["estimated_planned_loss_usd"], 0.5)

    def test_sell_stop_direction(self):
        self.assertEqual(audit_trade_costs(**dict(BASE, side="SELL", stop=60100))["decision"], "NO TRADE")

    def test_invalid_inputs(self):
        for value in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                audit_trade_costs(**dict(BASE, lots=value))

    def test_invalid_stop_direction(self):
        with self.assertRaisesRegex(ValueError, "BUY stop"):
            audit_trade_costs(**dict(BASE, stop=60001))

    def test_all_five_symbols_supported(self):
        for symbol in ("BTCUSD", "XAUUSD", "EURUSD"):
            r = audit_trade_costs(**dict(BASE, symbol=symbol))
            self.assertEqual(r["decision"], "NO TRADE")
        for symbol in ("USDJPY", "GBPJPY"):
            with self.assertRaisesRegex(ValueError, "verified Exness USDJPY"):
                audit_trade_costs(**dict(BASE, symbol=symbol))

    def test_jpy_pairs_require_verified_conversion_and_use_bid(self):
        args = dict(BASE, symbol="USDJPY", contract_size=100000,
                    entry=150.0, stop=150.001, lots=0.01,
                    usd_jpy_bid=150.0, usd_jpy_ask=150.01,
                    conversion_quote_verified=True)
        r = audit_trade_costs(**args)
        self.assertAlmostEqual(r["price_risk_usd"], 0.006667, places=6)
        self.assertEqual(r["conversion"]["rate_used"], 150.0)
        self.assertEqual(r["conversion"]["side"], "bid_for_negative_liability")
        self.assertEqual(r["decision"], "NO TRADE")

    def test_invalid_conversion_quote_rejected(self):
        with self.assertRaisesRegex(ValueError, "ask must be"):
            audit_trade_costs(**dict(BASE, symbol="GBPJPY",
                usd_jpy_bid=150.1, usd_jpy_ask=150.0,
                conversion_quote_verified=True))

    def test_cap_never_exceeds_half_dollar(self):
        with patch("railway_app.cost_audit.configured_risk_cap_usd", return_value=0.5):
            self.assertLessEqual(audit_trade_costs(**BASE)["max_planned_loss_usd"], 0.5)


if __name__ == "__main__":
    unittest.main()
