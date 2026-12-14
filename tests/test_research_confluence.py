import unittest
from datetime import datetime, timedelta, timezone

from railway_app.research_confluence import assess_research_confluence


class ResearchConfluenceTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        self.candles = self.make_candles(up=True)
        last = self.candles[-1]["close"]
        self.forecast = {
            "status": "FORECAST_ONLY", "last_observed_close": last,
            "forecast_close": last * 1.002,
            "forecast_high_envelope": last * 1.001,
            "forecast_low_envelope": last * 0.9995,
        }

    def make_candles(self, up=True):
        candles = []
        start = self.now - timedelta(minutes=5 * 80)
        for i in range(80):
            close = 100.0 + i * 0.1 if up else 110.0 - i * 0.1
            candles.append({
                "time": (start + timedelta(minutes=5 * i)).isoformat(),
                "open": close - 0.02 if up else close + 0.02,
                "high": close + 0.05, "low": close - 0.05,
                "close": close, "volume": 10,
            })
        return candles

    def test_aligned_bullish_market_produces_buy_candidate_with_levels(self):
        result = assess_research_confluence(self.candles, self.forecast, now=self.now)
        self.assertEqual(result["grade"], "HIGH_CONFLUENCE_RESEARCH")
        self.assertEqual(result["candidate_projection"], "UPWARD_PROJECTION")
        self.assertEqual(result["decision"], "BUY")
        self.assertEqual(result["signal_status"], "BUY_CANDIDATE")
        plan = result["trade_plan"]
        self.assertLess(plan["stop_loss_reference"], plan["entry_reference"])
        self.assertLess(plan["entry_reference"], plan["take_profit_1"])
        self.assertLess(plan["take_profit_1"], plan["take_profit_2"])
        self.assertLess(plan["take_profit_2"], plan["take_profit_3"])
        self.assertEqual(plan["risk_reward_targets"], [1.0, 2.0, 3.0])
        self.assertEqual(result["score_type"], "EVIDENCE_POINTS_NOT_PROBABILITY")
        self.assertEqual(result["price_basis"], "PUBLIC_REFERENCE_ONLY_NOT_BROKER_EXECUTABLE")
        self.assertFalse(result["orders_placed"])
        self.assertEqual(result["trade_execution"], "disabled")

    def test_aligned_bearish_market_produces_sell_candidate_with_levels(self):
        candles = self.make_candles(up=False)
        last = candles[-1]["close"]
        forecast = {
            "status": "FORECAST_ONLY", "last_observed_close": last,
            "forecast_close": last * 0.998,
            "forecast_high_envelope": last * 1.0005,
            "forecast_low_envelope": last * 0.999,
        }
        result = assess_research_confluence(candles, forecast, now=self.now)
        self.assertEqual(result["decision"], "SELL")
        plan = result["trade_plan"]
        self.assertGreater(plan["stop_loss_reference"], plan["entry_reference"])
        self.assertGreater(plan["entry_reference"], plan["take_profit_1"])
        self.assertGreater(plan["take_profit_1"], plan["take_profit_2"])
        self.assertGreater(plan["take_profit_2"], plan["take_profit_3"])

    def test_model_disagreement_produces_no_valid_setup(self):
        forecast = dict(self.forecast, forecast_close=self.forecast["last_observed_close"] * 0.998)
        result = assess_research_confluence(self.candles, forecast, now=self.now)
        self.assertNotEqual(result["grade"], "HIGH_CONFLUENCE_RESEARCH")
        self.assertIsNone(result["trade_plan"])
        self.assertEqual(result["decision"], "NO_VALID_SETUP")

    def test_mismatched_model_input_is_rejected(self):
        forecast = dict(self.forecast, last_observed_close=999)
        result = assess_research_confluence(self.candles, forecast, now=self.now)
        self.assertEqual(result["status"], "FORECAST_INPUT_MISMATCH")
        self.assertEqual(result["decision"], "NO_VALID_SETUP")

    def test_stale_or_open_final_bar_is_rejected(self):
        candles = list(self.candles)
        candles[-1] = dict(candles[-1], time=self.now.isoformat())
        result = assess_research_confluence(candles, self.forecast, now=self.now)
        self.assertEqual(result["status"], "INVALID_INPUT")
        self.assertEqual(result["decision"], "NO_VALID_SETUP")

    def test_missing_history_fails_closed(self):
        result = assess_research_confluence(self.candles[:40], self.forecast, now=self.now)
        self.assertEqual(result["status"], "INSUFFICIENT_HISTORY")
        self.assertEqual(result["decision"], "NO_VALID_SETUP")

    def test_missing_or_invalid_envelope_fails_closed(self):
        forecast = dict(self.forecast, forecast_high_envelope=-1)
        result = assess_research_confluence(self.candles, forecast, now=self.now)
        self.assertEqual(result["status"], "INVALID_FORECAST_ENVELOPE")
        self.assertEqual(result["decision"], "NO_VALID_SETUP")


if __name__ == "__main__":
    unittest.main()
