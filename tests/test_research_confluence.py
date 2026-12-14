import unittest
from datetime import datetime, timedelta, timezone

from railway_app.research_confluence import assess_research_confluence


class ResearchConfluenceTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        self.candles = []
        start = self.now - timedelta(minutes=5 * 80)
        for i in range(80):
            close = 100.0 + i * 0.1
            self.candles.append({
                "time": (start + timedelta(minutes=5 * i)).isoformat(),
                "open": close - 0.02, "high": close + 0.05,
                "low": close - 0.05, "close": close, "volume": 10,
            })
        last = self.candles[-1]["close"]
        self.forecast = {
            "status": "FORECAST_ONLY", "last_observed_close": last,
            "forecast_close": last * 1.002,
            "forecast_high_envelope": last * 1.003,
            "forecast_low_envelope": last * 0.999,
        }

    def test_aligned_trend_and_kronos_produce_high_research_confluence_but_wait(self):
        result = assess_research_confluence(self.candles, self.forecast, now=self.now)
        self.assertEqual(result["grade"], "HIGH_CONFLUENCE_RESEARCH")
        self.assertEqual(result["candidate_projection"], "UPWARD_PROJECTION")
        self.assertEqual(result["decision"], "WAIT")
        self.assertGreaterEqual(result["research_confluence_score"], 85)
        self.assertEqual(result["score_type"], "EVIDENCE_POINTS_NOT_PROBABILITY")
        self.assertFalse(result["forecast_used_for_signal"])
        self.assertFalse(result["orders_placed"])

    def test_model_disagreement_downgrades_and_waits(self):
        forecast = dict(self.forecast, forecast_close=self.forecast["last_observed_close"] * 0.998)
        result = assess_research_confluence(self.candles, forecast, now=self.now)
        self.assertNotEqual(result["grade"], "HIGH_CONFLUENCE_RESEARCH")
        self.assertIsNone(result["candidate_projection"])
        self.assertEqual(result["decision"], "WAIT")

    def test_mismatched_model_input_is_rejected(self):
        forecast = dict(self.forecast, last_observed_close=999)
        result = assess_research_confluence(self.candles, forecast, now=self.now)
        self.assertEqual(result["status"], "FORECAST_INPUT_MISMATCH")
        self.assertEqual(result["decision"], "WAIT")

    def test_stale_or_open_final_bar_is_rejected(self):
        candles = list(self.candles)
        candles[-1] = dict(candles[-1], time=self.now.isoformat())
        result = assess_research_confluence(candles, self.forecast, now=self.now)
        self.assertEqual(result["status"], "INVALID_INPUT")
        self.assertEqual(result["decision"], "WAIT")

    def test_missing_history_fails_closed(self):
        result = assess_research_confluence(self.candles[:40], self.forecast, now=self.now)
        self.assertEqual(result["status"], "INSUFFICIENT_HISTORY")
        self.assertEqual(result["decision"], "WAIT")

    def test_missing_or_invalid_envelope_fails_closed(self):
        forecast = dict(self.forecast, forecast_high_envelope=-1)
        result = assess_research_confluence(self.candles, forecast, now=self.now)
        self.assertEqual(result["status"], "INVALID_FORECAST_ENVELOPE")
        self.assertEqual(result["decision"], "WAIT")


if __name__ == "__main__":
    unittest.main()
