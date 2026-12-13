import unittest
from railway_app.fixed_signal_sensitivity import build_fixed_signal_cost_sensitivity


def market_rows(count=180):
    mid, two_sided = [], []
    for i in range(count):
        close = 100.0 + i * 0.2
        candle = {
            "time": f"2026-01-{1 + i // 24:02d}T{i % 24:02d}:00:00+00:00",
            "open": close - 0.05, "high": close + 0.2,
            "low": close - 0.2, "close": close,
        }
        mid.append(candle)
        two_sided.append({
            "time": candle["time"],
            "bid": {k: candle[k] - 0.01 for k in ("open", "high", "low", "close")},
            "ask": {k: candle[k] + 0.01 for k in ("open", "high", "low", "close")},
        })
    return mid, two_sided


class FixedSignalSensitivityTests(unittest.TestCase):
    def scenarios(self):
        return [
            {"adverse_slippage_per_fill_as_p95_spread_multiple": m,
             "hypothetical_round_trip_slippage_reserve_usd": reserve}
            for m, reserve in ((0.25, 0.01), (0.5, 0.02), (1.0, 0.04))
        ]

    def test_candidate_set_is_fixed_across_all_stop_and_slippage_combinations(self):
        mid, quotes = market_rows()
        result = build_fixed_signal_cost_sensitivity(
            candles=mid, bid_ask_candles=quotes, symbol="EURUSD",
            lots=0.01, contract_size=100000, risk_cap_usd=0.50,
            slippage_scenarios=self.scenarios())
        self.assertGreater(result["candidate_signal_count"], 0)
        self.assertTrue(result["candidate_set_is_identical_across_all_scenarios"])
        self.assertEqual(len(result["summary"]), 2 * 5 * 3)
        for row in result["summary"]:
            if row["candidate_signals"]:
                self.assertEqual(row["risk_cap_required_for_at_least_one_signal_usd"],
                                 row["minimum_planned_loss_usd"])
                self.assertEqual(row["risk_cap_required_for_all_signals_usd"],
                                 row["maximum_planned_loss_usd"])
            else:
                self.assertIsNone(row["risk_cap_required_for_at_least_one_signal_usd"])
                self.assertIsNone(row["risk_cap_required_for_all_signals_usd"])
            self.assertEqual(row["risk_cap_usd"], 0.50)
        counts = {row["candidate_signals"] for row in result["summary"]}
        self.assertEqual(len(counts), 2)
        self.assertTrue(all(row["candidate_signals"] ==
                            result["candidate_signal_counts_by_partition"][row["partition"]]
                            for row in result["summary"]))
        diagnostics = result["rejection_diagnostics"]
        self.assertEqual(diagnostics["scenario_count"], 30)
        self.assertEqual(len(diagnostics["scenarios"]), 30)
        for scenario in diagnostics["scenarios"]:
            self.assertLessEqual(len(scenario["closest_candidates"]), 5)
            if scenario["candidate_signals"]:
                closest = scenario["closest_candidate"]
                self.assertEqual(closest["planned_loss_usd"],
                                 min(x["planned_loss_usd"] for x in scenario["closest_candidates"]))
                self.assertEqual(closest["risk_cap_gap_usd"],
                                 max(0.0, round(closest["planned_loss_usd"] - 0.50, 6)))
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertFalse(result["orders_placed"])
        self.assertTrue(all("stop_scenarios" in item for item in result["candidate_signals"]))

    def test_jpy_risk_uses_timestamp_matched_conservative_bid_low(self):
        mid, quotes = market_rows()
        fx = [{"time": row["time"], "bid": 150.0, "bid_low": 149.0}
              for row in mid]
        result = build_fixed_signal_cost_sensitivity(
            candles=mid, bid_ask_candles=quotes, symbol="USDJPY",
            lots=0.01, contract_size=100000, risk_cap_usd=0.50,
            slippage_scenarios=self.scenarios(), conversion_quotes=fx)
        candidate = result["candidate_signals"][0]
        self.assertEqual(candidate["conservative_usdjpy_bid_low"], 149.0)

    def test_missing_jpy_conversion_fails_closed(self):
        mid, quotes = market_rows()
        with self.assertRaisesRegex(ValueError, "timestamp-matched"):
            build_fixed_signal_cost_sensitivity(
                candles=mid, bid_ask_candles=quotes, symbol="GBPJPY",
                lots=0.01, contract_size=100000, risk_cap_usd=0.50,
                slippage_scenarios=self.scenarios(), conversion_quotes=[])


if __name__ == "__main__":
    unittest.main()
