import unittest
from railway_app.execution_costs import build_execution_cost_profile


def candles(count=3, bid=100.0, ask=100.2):
    rows = []
    for index in range(count):
        rows.append({
            "time": f"2026-01-01T0{index}:00:00+00:00",
            "bid": {field: bid for field in ("open", "high", "low", "close")},
            "ask": {field: ask for field in ("open", "high", "low", "close")},
        })
    return rows


class ExecutionCostProfileTests(unittest.TestCase):
    def test_spread_profile_and_hypothetical_slippage_scenarios(self):
        result = build_execution_cost_profile(
            symbol="EURUSD", bid_ask_candles=candles(),
            contract_size=100000, lots=0.01)
        self.assertEqual(result["observations"], 6)
        self.assertAlmostEqual(result["spread_quote_units"]["median"], 0.2)
        self.assertAlmostEqual(result["spread_cost_usd_at_volume"]["median"], 200.0)
        self.assertEqual(
            [x["adverse_slippage_per_fill_as_p95_spread_multiple"]
             for x in result["slippage_stress_scenarios"]],
            [0.25, 0.5, 1.0])
        self.assertTrue(all(x["not_a_bound_or_guarantee"]
                            for x in result["slippage_stress_scenarios"]))
        self.assertFalse(result["slippage_verified"])
        self.assertFalse(result["slippage_bounded"])
        self.assertFalse(result["swap_verified"])
        self.assertFalse(result["risk_budget_verified"])
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertFalse(result["orders_placed"])

    def test_jpy_spread_is_converted_using_timestamp_matched_conservative_bid(self):
        rows = candles()
        quotes = [{"time": row["time"], "bid": 150.0, "bid_low": 149.0}
                  for row in rows]
        result = build_execution_cost_profile(
            symbol="USDJPY", bid_ask_candles=rows,
            contract_size=100000, lots=0.01, conversion_quotes=quotes)
        self.assertAlmostEqual(result["spread_cost_usd_at_volume"]["median"],
                               (0.2 * 100000 * 0.01) / 149.0, places=5)

    def test_jpy_profile_rejects_missing_conversion_quote(self):
        with self.assertRaisesRegex(ValueError, "timestamp-matched"):
            build_execution_cost_profile(
                symbol="GBPJPY", bid_ask_candles=candles(),
                contract_size=100000, lots=0.01, conversion_quotes=[])

    def test_rejects_crossed_quotes(self):
        rows = candles()
        rows[0]["ask"]["open"] = 99.0
        with self.assertRaisesRegex(ValueError, "non-crossed"):
            build_execution_cost_profile(
                symbol="BTCUSD", bid_ask_candles=rows,
                contract_size=1, lots=0.01)


if __name__ == "__main__":
    unittest.main()
