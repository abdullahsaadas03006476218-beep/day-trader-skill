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
                "time": (now - timedelta(seconds=seconds * (200-index))).isoformat(),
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

    def test_crypto_missing_interval_fails_that_timeframe_closed(self):
        def gapped_loader(symbol, interval):
            candles, provider = self.loader(symbol, interval)
            if interval == "15m":
                candles = candles[:80] + candles[81:]
            return candles, provider
        with patch("railway_app.mtf_analysis.broker_readiness_gate",
                   return_value={"status": "NO TRADE"}):
            result = multi_timeframe_analysis(
                "BTCUSD", candle_loader=gapped_loader,
                now=datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
            )
        self.assertNotIn("15m", result["timeframes"])
        self.assertIn("15m", result["timeframe_errors"])
        self.assertIn("missing or irregular", result["timeframe_errors"]["15m"])
        self.assertEqual(result["setup"], "none")

    def test_non_crypto_session_gaps_are_not_mistaken_for_missing_crypto_bars(self):
        def session_gap_loader(symbol, interval):
            candles, provider = self.loader(symbol, interval)
            if interval == "15m":
                # Simulate a market-session closure: the feed omits 12 hours
                # of bars but remains chronological and current at its tail.
                candles = candles[:81] + candles[129:]
            return candles, provider
        with patch("railway_app.mtf_analysis.broker_readiness_gate",
                   return_value={"status": "NO TRADE"}):
            result = multi_timeframe_analysis(
                "EURUSD", candle_loader=session_gap_loader,
                now=datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
            )
        self.assertIn("15m", result["timeframes"])
        self.assertNotIn("15m", result["timeframe_errors"])

    def test_eth_uses_native_quality_gated_public_four_timeframe_loader(self):
        calls = []
        def loader(symbol, interval):
            calls.append((symbol, interval))
            return self.loader(symbol, interval)
        loader.returns_closed_candles = True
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
        self.assertEqual(result["timeframes"]["5m"]["closed_candles"], 200)
        self.assertEqual(result["timeframes"]["5m"]["as_of"], datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc).isoformat())

    
    def test_gold_usdt_and_gbpusd_are_supported_by_public_mtf_loader(self):
        for symbol in ("XAUUSDT", "GBPUSD"):
            calls = []
            def loader(requested_symbol, interval):
                calls.append((requested_symbol, interval))
                seconds = {"1h": 3600, "15m": 900, "5m": 300}[interval]
                now = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
                candles = []
                for index in range(400):
                    close = 2000.0 + index * 0.1
                    candles.append({
                        "time": (now - timedelta(seconds=seconds * (400-index))).isoformat(),
                        "open": close - 0.05, "high": close + 0.1,
                        "low": close - 0.1, "close": close,
                    })
                return candles, "public reference fixture"
            with patch("railway_app.mtf_analysis.broker_readiness_gate",
                       return_value={"status": "NO TRADE"}):
                result = multi_timeframe_analysis(
                    symbol, candle_loader=loader,
                    now=datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
                )
            self.assertFalse(result["timeframe_errors"], (symbol, result["timeframe_errors"]))
            self.assertEqual(set(result["timeframes"]), {"4h", "1h", "15m", "5m"})
            self.assertEqual(result["candle_source"], "PUBLIC_REFERENCE")
            self.assertEqual(result["decision"], "NO TRADE")
            self.assertIn((symbol, "1h"), calls)
            self.assertEqual(result["execution"], "read_only_analysis_no_orders")


    def test_completed_final_candle_is_retained_without_dropping_it(self):
        from railway_app.mtf_analysis import _timeframe_snapshot
        now = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
        candles = []
        for index in range(60):
            close = 1.10 + index * 0.0001
            candles.append({
                "time": (now - timedelta(minutes=5 * (60-index))).isoformat(),
                "open": close - 0.00005, "high": close + 0.0001,
                "low": close - 0.0001, "close": close,
            })
        result = _timeframe_snapshot(candles, 300, now)
        self.assertEqual(result["closed_candles"], 60)
        self.assertEqual(result["as_of"], now.isoformat())
        self.assertEqual(result["close"], round(candles[-1]["close"], 5))

    def test_unfinished_final_candle_is_filtered_by_its_timestamp(self):
        from railway_app.mtf_analysis import _timeframe_snapshot
        now = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
        candles = []
        for index in range(60):
            close = 1.10 + index * 0.0001
            candles.append({
                "time": (now - timedelta(minutes=5 * (60-index))).isoformat(),
                "open": close - 0.00005, "high": close + 0.0001,
                "low": close - 0.0001, "close": close,
            })
        forming = dict(candles[-1])
        forming["time"] = now.isoformat()
        forming["close"] += 0.01
        candles.append(forming)
        result = _timeframe_snapshot(candles, 300, now)
        self.assertEqual(result["closed_candles"], 60)
        self.assertEqual(result["close"], round(candles[-2]["close"], 5))

    def test_stale_completed_candles_still_fail_closed(self):
        from railway_app.mtf_analysis import _timeframe_snapshot
        now = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
        candles = []
        for index in range(60):
            close = 1.10 + index * 0.0001
            candles.append({
                "time": (now - timedelta(minutes=5 * (62-index))).isoformat(),
                "open": close - 0.00005, "high": close + 0.0001,
                "low": close - 0.0001, "close": close,
            })
        with self.assertRaisesRegex(ValueError, "Latest closed candle is stale"):
            _timeframe_snapshot(candles, 300, now)


if __name__ == "__main__":
    unittest.main()
