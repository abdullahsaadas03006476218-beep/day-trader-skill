import unittest
from unittest.mock import patch
from railway_app.walk_forward import run_walk_forward


class WalkForwardTests(unittest.TestCase):
    def candles(self, count=240):
        return [{"time": "2026-01-%02dT%02d:00:00+00:00" % (1 + i // 24, i % 24),
                 "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0}
                for i in range(count)]

    def fake_backtest(self, *args, **kwargs):
        self.assertGreaterEqual(kwargs["train_fraction"], 0.5)
        self.assertTrue(kwargs["research_only_ignore_risk_limit"])
        return {
            "out_of_sample": {"trades": 2, "wins": 1, "losses": 1, "net_pnl_usd": -0.1},
            "signal_diagnostics": {"out_of_sample": {
                "minimum_volume_feasibility": {"status": "MIN_VOLUME_EXCEEDS_RISK_BUDGET"}
            }},
        }

    def test_four_expanding_non_overlapping_folds_are_reported(self):
        with patch("railway_app.walk_forward.run_backtest", side_effect=self.fake_backtest) as run:
            result = run_walk_forward(
                self.candles(), symbol="EURUSD", interval="1h", lots=0.01,
                contract_size=100000, min_lots=0.01, folds=4,
                max_loss_usd=0.50,
            )
        self.assertEqual(len(result["folds"]), 4)
        self.assertEqual(run.call_count, 4)
        for call, fold in zip(run.call_args_list, result["folds"]):
            self.assertEqual(
                int((len(call.args[0]) - 1) * call.kwargs["train_fraction"]),
                fold["training_candles"],
            )
        self.assertLess(result["folds"][0]["training_candles"],
                        result["folds"][1]["training_candles"])
        self.assertEqual(result["aggregate_out_of_sample"]["trades"], 8)
        self.assertEqual(result["aggregate_out_of_sample"]["net_pnl_usd"], -0.4)
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertFalse(result["risk_filter_applied_to_hypothetical_entries"])
        self.assertTrue(result["live_risk_gate_unchanged"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])

    def test_aggregate_oos_reports_combined_profit_factor_and_expectancy(self):
        with patch("railway_app.walk_forward.run_backtest", side_effect=self.fake_backtest):
            result = run_walk_forward(
                self.candles(), symbol="EURUSD", interval="1h", lots=0.01,
                contract_size=100000, min_lots=0.01, folds=4,
                max_loss_usd=0.50,
            )
        aggregate = result["aggregate_out_of_sample"]
        self.assertEqual(aggregate["gross_profit_usd"], 0.0)
        self.assertEqual(aggregate["gross_loss_usd"], 0.0)
        self.assertIsNone(aggregate["profit_factor"])
        self.assertAlmostEqual(aggregate["expectancy_usd_per_trade"], -0.05)
        self.assertEqual(aggregate["trades"], 8)

    def test_rejects_insufficient_history(self):
        with self.assertRaises(ValueError):
            run_walk_forward(self.candles(120), symbol="EURUSD", interval="1h",
                             lots=0.01, contract_size=100000)

    def test_rejects_invalid_fold_count(self):
        with self.assertRaises(ValueError):
            run_walk_forward(self.candles(), symbol="EURUSD", interval="1h",
                             lots=0.01, contract_size=100000, folds=1)


if __name__ == "__main__":
    unittest.main()
