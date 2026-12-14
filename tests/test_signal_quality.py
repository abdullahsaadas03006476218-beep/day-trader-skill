import unittest
from datetime import datetime, timedelta, timezone

from railway_app.signal_quality import grade_signal_quality


class SignalQualityTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
        stamp = (self.now - timedelta(minutes=5)).isoformat()
        self.frames = {}
        for key in ("4h", "1h", "15m", "5m"):
            self.frames[key] = {"bias": "bullish", "as_of": stamp, "close": 110,
                                "ema20": 108, "ema50": 105, "rsi14": 60, "atr14": 1.5}
        self.payload = {"timeframes": self.frames}

    def test_aligned_fresh_setup_is_candidate_but_still_waits_without_broker_proof(self):
        result = grade_signal_quality(self.payload, self.now)
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["quality_status"], "BROKER_VERIFICATION_REQUIRED")
        self.assertEqual(result["evidence_score"], 70)
        self.assertFalse(result["score_is_probability"])
        self.assertFalse(result["orders_placed"])
        self.assertEqual(result["candidate_signal"], "BUY")
        self.assertEqual(result["reference_levels"]["entry_reference"], 110.0)
        self.assertEqual(result["reference_levels"]["stop_loss_reference"], 107.75)
        self.assertEqual(result["reference_levels"]["take_profit_reference"], 113.375)
        self.assertEqual(result["reference_levels"]["status"], "RESEARCH_ONLY_NOT_EXECUTABLE")

    def test_conflicting_timeframe_fails_closed(self):
        self.frames["5m"]["bias"] = "bearish"
        result = grade_signal_quality(self.payload, self.now)
        self.assertEqual(result["quality_status"], "TIMEFRAME_CONFLICT")
        self.assertEqual(result["signal"], "WAIT")

    def test_stale_candle_fails_closed(self):
        self.frames["5m"]["as_of"] = (self.now - timedelta(hours=1)).isoformat()
        result = grade_signal_quality(self.payload, self.now)
        self.assertEqual(result["quality_status"], "QUALITY_FILTER_FAILED")
        self.assertTrue(any("stale" in reason for reason in result["reasons"]))
        self.assertEqual(result["candidate_signal"], "WAIT")
        self.assertIsNone(result["reference_levels"])


    def test_5m_candle_older_than_two_intervals_fails_closed(self):
        self.frames["5m"]["as_of"] = (self.now - timedelta(minutes=10, seconds=1)).isoformat()
        result = grade_signal_quality(self.payload, self.now)
        self.assertEqual(result["quality_status"], "QUALITY_FILTER_FAILED")
        self.assertTrue(any("stale" in reason for reason in result["reasons"]))
        self.assertEqual(result["signal"], "WAIT")

    def test_5m_candle_at_two_interval_boundary_is_fresh(self):
        self.frames["5m"]["as_of"] = (self.now - timedelta(minutes=10)).isoformat()
        result = grade_signal_quality(self.payload, self.now)
        self.assertEqual(result["quality_status"], "BROKER_VERIFICATION_REQUIRED")
        self.assertEqual(result["signal"], "WAIT")

    def test_timezone_naive_candle_timestamp_fails_closed(self):
        self.frames["5m"]["as_of"] = "2026-12-13T11:55:00"
        result = grade_signal_quality(self.payload, self.now)
        self.assertEqual(result["quality_status"], "QUALITY_FILTER_FAILED")
        self.assertTrue(any("timestamp" in reason for reason in result["reasons"]))
        self.assertEqual(result["candidate_signal"], "WAIT")

    def test_future_dated_candle_fails_closed(self):
        self.frames["5m"]["as_of"] = (self.now + timedelta(minutes=5)).isoformat()
        result = grade_signal_quality(self.payload, self.now)
        self.assertEqual(result["quality_status"], "QUALITY_FILTER_FAILED")
        self.assertTrue(any("future-dated" in reason for reason in result["reasons"]))
        self.assertEqual(result["candidate_signal"], "WAIT")

    def test_bearish_structure_supported(self):
        stamp = (self.now - timedelta(minutes=5)).isoformat()
        for key in self.frames:
            self.frames[key].update({"bias": "bearish", "as_of": stamp, "close": 90,
                                     "ema20": 92, "ema50": 95, "rsi14": 40})
        result = grade_signal_quality(self.payload, self.now)
        self.assertEqual(result["candidate_direction"], "BEARISH")
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["candidate_signal"], "SELL")
        self.assertEqual(result["reference_levels"]["entry_reference"], 90.0)
        self.assertEqual(result["reference_levels"]["stop_loss_reference"], 92.25)
        self.assertEqual(result["reference_levels"]["take_profit_reference"], 86.625)

    def test_score_never_claims_probability(self):
        result = grade_signal_quality(self.payload, self.now,
                                      broker_quote_verified=True,
                                      contract_spec_verified=True)
        self.assertFalse(result["score_is_probability"])
        self.assertEqual(result["signal"], "WAIT")


if __name__ == "__main__":
    unittest.main()
