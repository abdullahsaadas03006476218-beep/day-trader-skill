"""Tests for hierarchical multi-timeframe signal qualification."""
import unittest
from datetime import datetime, timezone, timedelta
from railway_app.signal_quality import grade_signal_quality


class HierarchicalSignalTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        stamp = self.now.isoformat()
        self.frames = {}
        for key in ("4h", "1h", "15m", "5m"):
            self.frames[key] = {
                "bias": "bullish", "as_of": stamp, "close": 105.0,
                "ema20": 104.0, "ema50": 103.0, "rsi14": 60.0, "atr14": 1.0,
            }

    def test_neutral_4h_is_allowed_when_lower_frames_confirm(self):
        self.frames["4h"]["bias"] = "neutral"
        result = grade_signal_quality(
            {"timeframes": self.frames}, now=self.now,
            broker_quote_verified=False, contract_spec_verified=False,
        )
        self.assertEqual(result["quality_status"], "BROKER_VERIFICATION_REQUIRED")
        self.assertEqual(result["candidate_direction"], "BULLISH")
        self.assertEqual(result["candidate_signal"], "WAIT")

    def test_opposing_4h_blocks_candidate(self):
        self.frames["4h"]["bias"] = "bearish"
        result = grade_signal_quality({"timeframes": self.frames}, now=self.now)
        self.assertEqual(result["quality_status"], "TIMEFRAME_CONFLICT")
        self.assertEqual(result["candidate_signal"], "WAIT")

    def test_15m_setup_conflict_blocks_candidate(self):
        self.frames["15m"]["bias"] = "neutral"
        result = grade_signal_quality({"timeframes": self.frames}, now=self.now)
        self.assertEqual(result["quality_status"], "SETUP_NOT_CONFIRMED")

    def test_5m_entry_conflict_blocks_candidate(self):
        self.frames["5m"]["bias"] = "neutral"
        result = grade_signal_quality({"timeframes": self.frames}, now=self.now)
        self.assertEqual(result["quality_status"], "ENTRY_NOT_CONFIRMED")


if __name__ == "__main__":
    unittest.main()
