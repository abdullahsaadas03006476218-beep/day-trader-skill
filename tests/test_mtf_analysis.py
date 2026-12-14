import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from railway_app.mtf_analysis import multi_timeframe_analysis


class PublicCryptoMtfTests(unittest.TestCase):
    def loader(self, symbol, interval):
        seconds = {"4h": 14400, "1h": 3600, "15m": 900, "5m": 300}[interval]
        now = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
        candles = []
        for index in range(200):
            close = 100.0 + index * 0.1
            candles.append({
                "time": (now - timedelta(seconds=seconds * (199-index))).isoformat(),
                "open": close - 0.05, "high": close + 0.1,
                "low": close - 0.1, "close": close,
            })
        return candles, "cross-venue public spot composite"

    def test_future_dated_closed_candle_fails_timeframe_quality(self):
        def future_loader(symbol, interval):
            candles, provider = self.loader(symbol, interval)
            if interval == "5m":
                for candle in candles:
                    candle["time"] = (
                        datetime.fromisoformat(candle["time"]) + timedelta(minutes=10)
                    ).isoformat()
            return candles, provider
        with patch("railway_app.mtf_analysis.broker_readiness_gate",
                   return_value={"status": "NO TRADE"}):
            result = multi_timeframe_analysis(
                "ETHUSD", candle_loader=future_loader,
                now=datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
            )
        self.assertNotIn("5m", result["timeframes"])
        self.assertIn("5m", result["timeframe_errors"])
        self.assertIn("future-dated", result["timeframe_errors"]["5m"])

    def test_eth_uses_native_quality_gated_public_four_timeframe_loader(self):
        calls = []
        def loader(symbol, interval):
            calls.append((symbol, interval))
            return self.loader(symbol, interval)
        with patch("railway_app.mtf_analysis.broker_readiness_gate",
                   return_value={"status": "NO TRADE"}):
            result = multi_timeframe_analysis(
                "ETHUSD", candle_loader=loader,
                now=datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
            )
        self.assertEqual(calls, [
            ("ETHUSD", "4h"), ("ETHUSD", "1h"),
            ("ETHUSD", "15m"), ("ETHUSD", "5m")
        ])
        self.assertEqual(set(result["timeframes"]), {"4h", "1h", "15m", "5m"})
        self.assertFalse(result["timeframe_errors"])
        self.assertEqual(result["candle_source"], "PUBLIC_REFERENCE")


if __name__ == "__main__":
    unittest.main()
