import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
from railway_app.cost_audit import audit_trade_costs


BASE = dict(symbol="BTCUSD", side="BUY", entry=60000, stop=59900,
            lots=0.001, contract_size=1, spread_cost_usd=0.01,
            commission_cost_usd=0.01, slippage_reserve_usd=0.02,
            financing_reserve_usd=0.0)


def verified_conditions(symbol="BTCUSD", **overrides):
    values = {"instrument": symbol, "contract_size": "1", "volume_min": "0.001",
              "volume_max": "200", "volume_step": "0.001"}
    values.update(overrides.pop("values", {}))
    values.update(overrides)
    return {"source": "Exness account instrument-conditions REST endpoint",
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "values": values, "contract_spec_verified": True}


def verified_tick(**overrides):
    tick = {
        "symbol": "USDJPY",
        "source": "Exness account ticks WebSocket",
        "bid": 150.0,
        "ask": 150.01,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "fresh": True,
        "broker_quote_verified": True,
    }
    tick.update(overrides)
    return tick


class CostAuditTests(unittest.TestCase):
    def test_verified_contract_conditions_are_reported(self):
        r = audit_trade_costs(**BASE, instrument_conditions=verified_conditions())
        self.assertTrue(r["contract_spec_verified"])
        self.assertEqual(r["broker_contract_audit"]["volume_step"], 0.001)
        self.assertEqual(r["decision"], "NO TRADE")

    def test_contract_size_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "does not match"):
            audit_trade_costs(**BASE, instrument_conditions=verified_conditions(contract_size="100"))

    def test_volume_step_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "volume step"):
            audit_trade_costs(**dict(BASE, lots=0.0015), instrument_conditions=verified_conditions())

    def test_costs_included_but_never_approved(self):
        r = audit_trade_costs(**BASE)
        self.assertEqual(r["price_risk_usd"], 0.1)
        self.assertEqual(r["total_cost_reserve_usd"], 0.04)
        self.assertEqual(r["estimated_planned_loss_usd"], 0.14)
        self.assertEqual(r["risk_math_status"], "WITHIN_CAP")
        self.assertEqual(r["cost_audit_status"], "ESTIMATE_ONLY")
        self.assertFalse(r["risk_budget_verified"])
        self.assertFalse(r["cost_inputs_verified"])
        self.assertFalse(r["swap_unit_verified"])
        self.assertFalse(r["slippage_bounded"])
        self.assertEqual(r["decision"], "NO TRADE")
        self.assertFalse(r["broker_quote_verified"])
        self.assertFalse(r["orders_placed"])

    def test_costs_can_exceed_cap(self):
        r = audit_trade_costs(**dict(BASE, spread_cost_usd=0.2,
            commission_cost_usd=0.2, slippage_reserve_usd=0.11))
        self.assertEqual(r["risk_math_status"], "EXCEEDS_CAP")
        self.assertEqual(r["cost_audit_status"], "ESTIMATE_ONLY")
        self.assertFalse(r["risk_budget_verified"])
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

    def test_all_five_symbols_supported_and_jpy_requires_quote(self):
        for symbol in ("BTCUSD", "XAUUSD", "EURUSD"):
            r = audit_trade_costs(**dict(BASE, symbol=symbol))
            self.assertEqual(r["decision"], "NO TRADE")
        for symbol in ("USDJPY", "GBPJPY"):
            with self.assertRaisesRegex(ValueError, "server-retrieved Exness USDJPY"):
                audit_trade_costs(**dict(BASE, symbol=symbol))

    def test_jpy_pairs_use_server_verified_bid(self):
        args = dict(BASE, symbol="USDJPY", contract_size=100000,
                    entry=150.0, stop=149.999, lots=0.01,
                    conversion_quote=verified_tick())
        r = audit_trade_costs(**args)
        self.assertAlmostEqual(r["price_risk_usd"], 0.006667, places=6)
        self.assertEqual(r["conversion"]["rate_used"], 150.0)
        self.assertEqual(r["conversion"]["side"], "bid_for_negative_liability")
        self.assertEqual(r["conversion"]["source"], "Exness account ticks WebSocket")
        self.assertEqual(r["decision"], "NO TRADE")

    def test_caller_cannot_pass_a_boolean_as_quote_verification(self):
        with self.assertRaises(ValueError):
            audit_trade_costs(**dict(BASE, symbol="GBPJPY",
                conversion_quote=True))

    def test_unverified_quote_rejected(self):
        with self.assertRaisesRegex(ValueError, "not verified and fresh"):
            audit_trade_costs(**dict(BASE, symbol="GBPJPY",
                conversion_quote=verified_tick(broker_quote_verified=False)))

    def test_stale_quote_rejected(self):
        old = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
        with self.assertRaisesRegex(ValueError, "stale"):
            audit_trade_costs(**dict(BASE, symbol="GBPJPY",
                conversion_quote=verified_tick(timestamp=old)))

    def test_invalid_conversion_quote_rejected(self):
        with self.assertRaisesRegex(ValueError, "ask must be"):
            audit_trade_costs(**dict(BASE, symbol="GBPJPY",
                conversion_quote=verified_tick(usd_jpy_bid=150.1, usd_jpy_ask=150.0,
                                               bid=150.1, ask=150.0)))

    def test_cap_never_exceeds_half_dollar(self):
        with patch("railway_app.cost_audit.configured_risk_cap_usd", return_value=0.5):
            self.assertLessEqual(audit_trade_costs(**BASE)["max_planned_loss_usd"], 0.5)


if __name__ == "__main__":
    unittest.main()
