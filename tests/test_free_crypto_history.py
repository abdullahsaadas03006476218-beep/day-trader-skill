import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from railway_app.free_crypto_history import fetch_crypto_history


class FreeCryptoHistoryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        self.times = [int(self.now.timestamp()) - 300 * (70 - i) for i in range(70)]

    def payload(self, venue):
        rows = []
        for stamp in self.times:
            close = 100.0
            if venue == "binance":
                rows.append([stamp * 1000, "99", "101", "98", str(close), "10"])
            elif venue == "coinbase":
                rows.append([stamp, "98", "101", "99", str(close + 0.02), "5"])
            else:
                rows.append([stamp, "99", "101", "98", str(close - 0.01), "3", "100", 5])
        return rows

    def fake_get(self, url):
        if "api.binance.com" in url:
            return self.payload("binance")
        if "api.exchange.coinbase.com" in url:
            return list(reversed(self.payload("coinbase")))
        if "api.kraken.com" in url:
            return {"error": [], "result": {"XXBTZUSD": self.payload("kraken"), "last": 123}}
        raise AssertionError(url)

    @patch("railway_app.free_crypto_history._get_json")
    def test_requires_two_venues_and_returns_reference_only_bars(self, fetch):
        fetch.side_effect = self.fake_get
        result = fetch_crypto_history("BTCUSD", "5m", 70, self.now)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["decision"], "REFERENCE_ONLY")
        self.assertEqual(result["data_quality"], "PASS")
        self.assertGreaterEqual(result["source_count"], 2)
        self.assertGreaterEqual(result["common_closed_bars"], 60)
        self.assertEqual(result["candles"][-1]["source_count"], 3)
        self.assertFalse(result["orders_placed"])
        self.assertEqual(result["exness_access"], "not_used")
        self.assertEqual(result["sources"][0]["provider_symbol"], "BTCUSDT")
        self.assertTrue(any("USDT/USD basis" in item for item in result["limitations"]))

    @patch("railway_app.free_crypto_history._get_json")
    def test_missing_common_interval_fails_closed(self, fetch):
        missing = self.times[30]
        def fake(url):
            payload = self.fake_get(url)
            if "api.binance.com" in url or "api.kraken.com" in url:
                if "api.binance.com" in url:
                    return [row for row in payload if int(row[0]) // 1000 != missing]
                payload["result"]["XXBTZUSD"] = [
                    row for row in payload["result"]["XXBTZUSD"] if int(float(row[0])) != missing
                ]
            elif "api.exchange.coinbase.com" in url:
                return [row for row in payload if int(row[0]) != missing]
            return payload
        fetch.side_effect = fake
        result = fetch_crypto_history("BTCUSD", "5m", 70, self.now)
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["data_quality"], "FAIL")
        self.assertTrue(result["continuity_pass"])
        self.assertEqual(result["missing_interval_count"], 1)
        self.assertEqual(result["discarded_before_latest_contiguous_run"], 30)
        self.assertEqual(result["common_closed_bars"], 39)

    @patch("railway_app.free_crypto_history._get_json")
    def test_older_gap_discards_prefix_and_keeps_recent_contiguous_window(self, fetch):
        self.times = [
            int(self.now.timestamp()) - 300 * (150 - index)
            for index in range(150)
        ]
        missing = self.times[30]
        def fake(url):
            payload = self.fake_get(url)
            if "api.binance.com" in url:
                return [row for row in payload if int(row[0]) // 1000 != missing]
            if "api.exchange.coinbase.com" in url:
                return [row for row in payload if int(row[0]) != missing]
            if "api.kraken.com" in url:
                payload["result"]["XXBTZUSD"] = [
                    row for row in payload["result"]["XXBTZUSD"] if int(float(row[0])) != missing
                ]
                return payload
            raise AssertionError(url)
        fetch.side_effect = fake
        result = fetch_crypto_history("BTCUSD", "5m", 150 if 150 <= 300 else 200, self.now)
        self.assertEqual(result["decision"], "REFERENCE_ONLY")
        self.assertEqual(result["data_quality"], "PASS")
        self.assertTrue(result["continuity_pass"])
        self.assertEqual(result["missing_interval_count"], 1)
        self.assertEqual(result["discarded_before_latest_contiguous_run"], 30)
        self.assertEqual(result["common_closed_bars"], 119)
        self.assertEqual(len(result["candles"]), 119)

    @patch("railway_app.free_crypto_history._get_json")
    def test_single_venue_fails_closed(self, fetch):
        def fake(url):
            if "api.binance.com" in url:
                return self.payload("binance")
            raise RuntimeError("unavailable")
        fetch.side_effect = fake
        result = fetch_crypto_history("BTCUSD", "5m", 70, self.now)
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["data_quality"], "FAIL")
        self.assertEqual(result["source_count"], 1)

    @patch("railway_app.free_crypto_history._get_json")
    def test_empty_venue_response_does_not_count_as_available_source(self, fetch):
        def fake(url):
            if "api.binance.com" in url:
                return self.payload("binance")
            return []
        fetch.side_effect = fake
        result = fetch_crypto_history("BTCUSD", "5m", 70, self.now)
        self.assertEqual(result["source_count"], 1)
        self.assertEqual(result["decision"], "WAIT")
        self.assertTrue(any(item["status"] == "no_data" for item in result["source_errors"]))

    @patch("railway_app.free_crypto_history._get_json")
    def test_high_cross_venue_dispersion_fails_closed(self, fetch):
        def fake(url):
            if "api.binance.com" in url:
                return self.payload("binance")
            if "api.exchange.coinbase.com" in url:
                return [[stamp, "98", "106", "99", "105", "5"] for stamp in reversed(self.times)]
            if "api.kraken.com" in url:
                return {"error": [], "result": {"XXBTZUSD": self.payload("kraken"), "last": 123}}
            raise AssertionError(url)
        fetch.side_effect = fake
        result = fetch_crypto_history("BTCUSD", "5m", 70, self.now)
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["data_quality"], "FAIL")
        self.assertGreater(result["max_close_dispersion_pct"], 0.50)

    @patch("railway_app.free_crypto_history._get_json")
    def test_daily_coinbase_granularity_uses_seconds(self, fetch):
        from railway_app.free_crypto_history import _fetch_coinbase
        fetch.return_value = []
        _fetch_coinbase("BTCUSD", 86400, 86400, 60, self.now)
        self.assertIn("granularity=86400", fetch.call_args.args[0])

    def _hourly_fake(self, gap_index=None):
        hourly_times = [
            int(self.now.timestamp()) - 3600 * (300 - index)
            for index in range(300)
        ]
        if gap_index is not None:
            hourly_times.pop(gap_index)
        def fake(url):
            if "api.binance.com" in url:
                return [[stamp * 1000, "99", "101", "98", "100", "10"]
                        for stamp in hourly_times]
            if "api.exchange.coinbase.com" in url:
                return [[stamp, "98", "101", "99", "100.02", "5"]
                        for stamp in reversed(hourly_times)]
            if "api.kraken.com" in url:
                rows = [[stamp, "99", "101", "98", "99.99", "3", "100", 5]
                        for stamp in hourly_times]
                return {"error": [], "result": {"XXBTZUSD": rows, "last": 123}}
            raise AssertionError(url)
        return fake

    def _four_hour_fake(self, gap_index=None):
        stamps = [
            int(self.now.timestamp()) - 14400 * (70 - index)
            for index in range(70)
        ]
        if gap_index is not None:
            stamps.pop(gap_index)
        def fake(url):
            if "api.binance.com" in url:
                return [[stamp * 1000, "99", "101", "98", "100", "10"]
                        for stamp in stamps]
            if "api.kraken.com" in url:
                rows = [[stamp, "99", "101", "98", "99.99", "3", "100", 5]
                        for stamp in stamps]
                return {"error": [], "result": {"XXBTZUSD": rows, "last": 123}}
            raise AssertionError("4h must use native Binance and Kraken bars: " + url)
        return fake

    @patch("railway_app.free_crypto_history._get_json")
    def test_four_hour_history_uses_native_independent_venue_bars(self, fetch):
        fetch.side_effect = self._four_hour_fake()
        result = fetch_crypto_history("BTCUSD", "4h", 70, self.now)
        self.assertEqual(result["data_quality"], "PASS")
        self.assertEqual(result["interval"], "4h")
        self.assertGreaterEqual(result["common_closed_bars"], 60)
        self.assertTrue(result["continuity_pass"])
        self.assertEqual(result["candles"][-1]["source_count"], 2)
        self.assertEqual({source["venue"] for source in result["sources"]},
                         {"binance", "kraken"})
        self.assertFalse(result["orders_placed"])


    @patch("railway_app.free_crypto_history._get_json")
    def test_four_hour_history_falls_back_to_valid_hourly_cross_venue_composites(self, fetch):
        hourly = self._hourly_fake()

        def fake(url):
            if "api.binance.com" in url and "interval=4h" in url:
                return [[stamp * 1000, "99", "101", "98", "100", "10"]
                        for stamp in [
                            int(self.now.timestamp()) - 14400 * (70 - index)
                            for index in range(70)
                        ]]
            if "api.kraken.com" in url and "interval=240" in url:
                raise RuntimeError("native Kraken 4h temporarily unavailable")
            return hourly(url)

        fetch.side_effect = fake
        result = fetch_crypto_history("BTCUSD", "4h", 70, self.now)
        self.assertEqual(result["data_quality"], "PASS")
        self.assertEqual(result["decision"], "REFERENCE_ONLY")
        self.assertEqual(result["fallback_method"],
                         "four_consecutive_closed_cross_venue_1h_bars")
        self.assertEqual(result["native_4h_fallback"]["source_count"], 1)
        self.assertEqual(result["candles"][-1]["source_count"], 3)
        self.assertTrue(result["continuity_pass"])
        self.assertFalse(result["orders_placed"])
        self.assertEqual(result["exness_access"], "not_used")

    @patch("railway_app.free_crypto_history._get_json")
    def test_four_hour_history_fails_closed_on_native_venue_gap(self, fetch):
        fetch.side_effect = self._four_hour_fake(gap_index=30)
        result = fetch_crypto_history("BTCUSD", "4h", 70, self.now)
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["data_quality"], "FAIL")
        self.assertTrue(result["continuity_pass"])
        self.assertEqual(result["missing_interval_count"], 1)
        self.assertEqual(result["common_closed_bars"], 39)

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            fetch_crypto_history("XAUUSD", "5m", 70, self.now)
        with self.assertRaises(ValueError):
            fetch_crypto_history("BTCUSD", "2m", 70, self.now)
        with self.assertRaises(ValueError):
            fetch_crypto_history("BTCUSD", "5m", 20, self.now)
        with self.assertRaises(ValueError):
            fetch_crypto_history("BTCUSD", "5m", 70, datetime(2026, 12, 14))

    @patch("railway_app.free_crypto_history._get_json")
    def test_okx_adapter_accepts_only_confirmed_aligned_spot_candles(self, fetch):
        from railway_app.free_crypto_history import _fetch_okx
        fetch.return_value = {
            "code": "0",
            "data": [
                [str(self.times[-1] * 1000), "99", "101", "98", "100", "10", "1000", "1000", "1"],
                [str((self.times[-1] - 300) * 1000), "99", "101", "98", "100", "10", "1000", "1000", "0"],
            ],
        }
        result = _fetch_okx("BTCUSD", "5m", 70)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[self.times[-1]]["close"], 100.0)
        self.assertIn("instId=BTC-USDT", fetch.call_args.args[0])
        self.assertIn("bar=5m", fetch.call_args.args[0])

    @patch("railway_app.free_crypto_history._get_json")
    def test_okx_daily_bars_use_utc_boundary(self, fetch):
        from railway_app.free_crypto_history import _fetch_okx
        stamp = (self.times[-1] // 86400) * 86400
        fetch.return_value = {
            "code": "0",
            "data": [[str(stamp * 1000), "99", "101", "98", "100", "10", "1000", "1000", "1"]],
        }
        result = _fetch_okx("BTCUSD", "1d", 70)
        self.assertIn("bar=1Dutc", fetch.call_args.args[0])
        self.assertEqual(list(result), [stamp])


if __name__ == "__main__":
    unittest.main()
