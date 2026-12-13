import unittest
from unittest.mock import patch

from railway_app.free_market_intelligence import (
    crypto_consensus, ecb_fx_reference, free_source_coverage, read_free_reference,
)


class FreeMarketIntelligenceTests(unittest.TestCase):
    def test_coverage_is_free_and_honest_about_gaps(self):
        report = free_source_coverage()
        self.assertIn("USD 0", report["budget"])
        self.assertFalse(report["forex"]["live_intraday"])
        self.assertEqual(report["historical_crypto"]["minimum_common_closed_bars"], 60)
        self.assertIn("Coinbase Exchange spot", report["historical_crypto"]["venues"])
        self.assertEqual(report["equities_etfs_futures_options_commodities"]["status"],
                         "no_verified_universal_free_live_feed")
        self.assertEqual(report["trade_execution"], "disabled")

    @patch("railway_app.free_market_intelligence._crypto_observation")
    def test_crypto_requires_two_independent_agreeing_sources(self, quote):
        quote.side_effect = [
            {"venue": "binance", "bid": 99.9, "ask": 100.1, "mid": 100.0, "exchange_timestamp": None},
            {"venue": "coinbase", "bid": 100.0, "ask": 100.2, "mid": 100.1, "exchange_timestamp": "2026-01-01T00:00:00Z"},
            {"venue": "kraken", "bid": 99.8, "ask": 100.2, "mid": 100.0, "exchange_timestamp": None},
        ]
        result = crypto_consensus("BTCUSD")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["source_count"], 3)
        self.assertEqual(result["decision"], "REFERENCE_ONLY")
        self.assertFalse(result["orders_placed"])

    @patch("railway_app.free_market_intelligence._crypto_observation")
    def test_crypto_single_source_fails_closed(self, quote):
        quote.side_effect = [
            {"venue": "binance", "bid": 99.9, "ask": 100.1, "mid": 100.0, "exchange_timestamp": None},
            RuntimeError("offline"), RuntimeError("offline"),
        ]
        result = crypto_consensus("BTCUSD")
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["data_quality"], "FAIL")

    @patch("railway_app.free_market_intelligence._get_text")
    def test_ecb_fx_is_reference_only_and_never_a_signal(self, fetch):
        fetch.side_effect = [
            "KEY,OBS_VALUE,TIME_PERIOD\nD.USD.EUR.SP00.A,1.10,2026-12-11\n",
            "KEY,OBS_VALUE,TIME_PERIOD\nD.JPY.EUR.SP00.A,180,2026-12-11\n",
        ]
        result = ecb_fx_reference("USDJPY")
        self.assertEqual(result["decision"], "WAIT")
        self.assertAlmostEqual(result["reference_rate"], 180 / 1.10, places=5)
        self.assertEqual(result["data_quality"], "PASS")

    def test_unknown_free_source_is_wait(self):
        result = read_free_reference("AAPL", "equities")
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["data_quality"], "FAIL")


if __name__ == "__main__":
    unittest.main()
