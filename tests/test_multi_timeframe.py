import unittest
from datetime import datetime, timedelta, timezone

from railway_app.mtf_analysis import multi_timeframe_analysis, _timeframe_snapshot


class MultiTimeframeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)

    def candles(self, interval_seconds, direction="up"):
        rows = []
        start = self.now - timedelta(seconds=interval_seconds * 100)
        for i in range(100):
            base = 100 + i * 0.5 if direction == "up" else 150 - i * 0.5
            stamp = start + timedelta(seconds=interval_seconds * i)
            rows.append({"time": stamp.isoformat(), "open": base,
                         "high": base + 0.2, "low": base - 0.2,
                         "close": base + (0.1 if direction == "up" else -0.1),
                         "volume": 10})
        return rows

    def loader(self, symbol, interval):
        seconds = {"4h": 14400, "1h": 3600, "15m": 900, "5m": 300}[interval]
        return self.candles(seconds), "mock public reference"

    def test_all_aligned_still_never_authorizes_trade_without_broker_data(self):
        result = multi_timeframe_analysis("BTCUSD", self.loader, self.now)
        self.assertTrue(result["alignment"]["complete"])
        self.assertTrue(result["alignment"]["all_four_aligned"])
        self.assertEqual(result["setup"], "watch_only")
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertFalse(result["risk_gate"]["broker_quote_verified"])
        self.assertFalse(result["risk_policy"]["orders_placed"])
        self.assertEqual(result["risk_policy"]["max_planned_loss_usd"], 0.50)

    def test_missing_timeframe_fails_closed(self):
        def missing(symbol, interval):
            if interval == "5m":
                raise RuntimeError("feed down")
            return self.loader(symbol, interval)
        result = multi_timeframe_analysis("XAUUSD", missing, self.now)
        self.assertFalse(result["alignment"]["complete"])
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertIn("5m", result["timeframe_errors"])

    def test_unknown_symbol_rejected(self):
        with self.assertRaises(ValueError):
            multi_timeframe_analysis("ETHUSD", self.loader, self.now)

    def test_stale_candle_rejected(self):
        rows = self.candles(300)
        rows[-2]["time"] = (self.now - timedelta(hours=2)).isoformat()
        with self.assertRaisesRegex(ValueError, "stale"):
            _timeframe_snapshot(rows, 300, self.now)


if __name__ == "__main__":
    unittest.main()
