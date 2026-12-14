import unittest
from unittest.mock import patch

from railway_app.forex_intelligence import analyze_forex_opportunity


class ForexIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.frames = {}
        for key in ("4h", "1h", "15m", "5m"):
            self.frames[key] = {"bias": "bullish", "close": 1.105,
                "ema20": 1.102, "ema50": 1.099, "rsi14": 58,
                "atr14": 0.001, "as_of": "2026-12-14T10:00:00+00:00"}
        self.payload = {"timeframes": self.frames, "timeframe_errors": {},
                        "providers": {"5m": "Yahoo"}, "as_of": "2026-12-14T10:05:00+00:00"}

    def test_aligned_frames_return_watch_not_confirmed_entry(self):
        with patch("railway_app.forex_intelligence.multi_timeframe_analysis",
                   return_value=self.payload):
            result = analyze_forex_opportunity("EURUSD")
        self.assertEqual(result["decision"], "BUY_WATCH")
        self.assertFalse(result["confirmed_entry"])
        self.assertEqual(result["entry_reference"], 1.105)
        self.assertEqual(result["stop_loss_reference"], 1.1035)
        self.assertEqual(result["take_profit_2_reference"], 1.10725)
        self.assertFalse(result["orders_placed"])
        self.assertEqual(result["trade_execution"], "disabled")

    def test_opposing_higher_timeframe_forces_wait(self):
        self.frames["4h"]["bias"] = "bearish"
        with patch("railway_app.forex_intelligence.multi_timeframe_analysis",
                   return_value=self.payload):
            result = analyze_forex_opportunity("GBPUSD")
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["status"], "HIGHER_TIMEFRAME_CONFLICT")

    def test_missing_timeframe_forces_wait(self):
        del self.payload["timeframes"]["5m"]
        with patch("railway_app.forex_intelligence.multi_timeframe_analysis",
                   return_value=self.payload):
            result = analyze_forex_opportunity("USDJPY")
        self.assertEqual(result["status"], "INCOMPLETE_TIMEFRAMES")
        self.assertEqual(result["decision"], "WAIT")

    def test_unsupported_symbol_rejected(self):
        with self.assertRaises(ValueError):
            analyze_forex_opportunity("BTCUSD")


if __name__ == "__main__":
    unittest.main()
