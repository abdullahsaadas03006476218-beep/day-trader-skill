import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from railway_app.exness_mtf import build_exness_candle_loader
from railway_app.exness_market_data import ExnessMarketDataError
from railway_app.mtf_analysis import multi_timeframe_analysis


class ExnessMultiTimeframeLoaderTests(unittest.TestCase):
    def make_rows(self, count=65, interval_seconds=60):
        rows = []
        now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
        for index in range(count):
            stamp = now - timedelta(seconds=interval_seconds * (count - 1 - index))
            rows.append({
                "time": stamp.isoformat(),
                "bid": {"open": 99.0, "high": 101.0, "low": 98.0, "close": 100.0},
                "ask": {"open": 99.2, "high": 101.2, "low": 98.2, "close": 100.2},
                "volume": 1,
            })
        return rows

    def test_loader_requests_native_exness_timeframe_and_midpoints(self):
        client = object()
        rows = self.make_rows()
        with patch("railway_app.exness_mtf.read_historical_candles",
                   return_value={"candles": rows}) as read:
            loader = build_exness_candle_loader(
                client, now_factory=lambda: datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
            )
            candles, provider = loader("XAUUSD", "4h")
        self.assertEqual(read.call_args.args[0], client)
        self.assertEqual(read.call_args.args[2], "H4")
        self.assertEqual(read.call_args.kwargs["price_type"], "both")
        self.assertEqual(len(candles), 65)
        self.assertEqual(candles[0]["close"], 100.1)
        self.assertTrue(provider.startswith("Exness account-scoped"))

    def test_loader_rejects_missing_history_without_public_fallback(self):
        client = object()
        with patch("railway_app.exness_mtf.read_historical_candles",
                   return_value={"candles": []}):
            loader = build_exness_candle_loader(client)
            with self.assertRaises(ExnessMarketDataError):
                loader("BTCUSD", "5m")

    def test_custom_exness_loader_uses_native_h4_for_gold(self):
        calls = []
        rows = [{
            "time": row["time"], "open": 99.1, "high": 101.1,
            "low": 98.1, "close": 100.1, "volume": 1,
        def loader(symbol, interval):
            calls.append(interval)
            seconds = {"4h": 14400, "1h": 3600, "15m": 900, "5m": 300}[interval]
            rows = [{
                "time": row["time"], "open": 99.1, "high": 101.1,
                "low": 98.1, "close": 100.1, "volume": 1,
            } for row in self.make_rows(65, interval_seconds=seconds)]
            return rows, "Exness account-scoped historical bid/ask midpoint candles"
        loader.exness_account_scoped = True
        with patch("railway_app.mtf_analysis.broker_readiness_gate",
                   return_value={"status": "NO TRADE"}):
            result = multi_timeframe_analysis("XAUUSD", candle_loader=loader,
                now=datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc))
        self.assertEqual(calls, ["4h", "1h", "15m", "5m"])
        self.assertEqual(result["candle_source"], "EXNESS_ACCOUNT_SCOPED", str(result["timeframe_errors"]))


if __name__ == "__main__":
    unittest.main()
