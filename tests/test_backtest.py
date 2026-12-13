import unittest
from datetime import datetime, timedelta, timezone

from railway_app.backtest import run_backtest


class BacktestTests(unittest.TestCase):
    def candles(self, count=240):
        rows = []
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for i in range(count):
            # Alternating trends create both directional and neutral conditions.
            phase = (i // 35) % 2
            drift = 0.8 if phase == 0 else -0.8
            close = 100 + (i % 35) * drift
            rows.append({"time": (start + timedelta(minutes=15*i)).isoformat(),
                         "open": close, "high": close + 1,
                         "low": close - 1, "close": close})
        return rows

    def params(self):
        return dict(symbol="BTCUSD", interval="15m", lots=0.01, contract_size=1,
                    spread_cost_usd=0.001, commission_cost_usd=0.001,
                    slippage_reserve_usd=0.001, financing_reserve_usd=0.0)

    def test_returns_separate_train_and_holdout_metrics(self):
        result = run_backtest(self.candles(), **self.params())
        self.assertIn("train", result)
        self.assertIn("out_of_sample", result)
        self.assertEqual(result["split"]["method"], "chronological_no_shuffle")
        self.assertFalse(result["execution"]["orders_placed"])
        self.assertEqual(result["research_status"], "RESEARCH_ONLY")
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertFalse(result["broker_quote_verified"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertLessEqual(result["assumptions"]["max_planned_loss_usd"], 0.50)

    def test_simulated_positions_do_not_overlap(self):
        result = run_backtest(self.candles(), **self.params())
        for segment in ("train", "out_of_sample"):
            trades = result["trades"][segment]
            for previous, following in zip(trades, trades[1:]):
                self.assertLessEqual(previous["exit_time"], following["entry_time"])

    def test_hard_cap_clamps_user_value(self):
        result = run_backtest(self.candles(), **dict(self.params(), max_loss_usd=50))
        self.assertEqual(result["assumptions"]["max_planned_loss_usd"], 0.50)

    def test_costs_must_be_explicit(self):
        params = self.params()
        del params["spread_cost_usd"]
        with self.assertRaises(TypeError):
            run_backtest(self.candles(), **params)

    def test_unsorted_candles_rejected(self):
        rows = self.candles()
        rows[10], rows[11] = rows[11], rows[10]
        with self.assertRaisesRegex(ValueError, "chronological"):
            run_backtest(rows, **self.params())

    def test_eurusd_supported_and_jpy_pairs_require_conversion(self):
        result = run_backtest(self.candles(), **dict(self.params(), symbol="EURUSD"))
        self.assertEqual(result["symbol"], "EURUSD")
        for symbol in ("USDJPY", "GBPJPY", "ETHUSD"):
            with self.assertRaisesRegex(ValueError, "historical USDJPY conversion"):
                run_backtest(self.candles(), **dict(self.params(), symbol=symbol))

    def test_invalid_ohlc_rejected(self):
        rows = self.candles()
        rows[5]["high"] = 1
        with self.assertRaisesRegex(ValueError, "Invalid OHLC"):
            run_backtest(rows, **self.params())


if __name__ == "__main__":
    unittest.main()
