import unittest
from railway_app.data_quality import assess_public_feed_quality


class PublicFeedQualityTests(unittest.TestCase):
    def btc_payload(self, count=3, dispersion=0.1):
        names = ["Binance spot BTCUSDT", "Coinbase BTC-USD", "Kraken XBTUSD"]
        return {
            "symbol": "BTCUSD",
            "sources": [
                {"source": name, "status": "ok", "data": {"bid": 100, "ask": 101}}
                for name in names[:count]
            ],
            "cross_exchange_check": {"max_spread_percent": dispersion},
        }

    def test_two_or_more_sources_within_threshold_pass_reference_only(self):
        result = assess_public_feed_quality("BTCUSD", self.btc_payload(count=2))
        self.assertEqual(result["quality"], "REFERENCE_OK")
        self.assertTrue(result["usable_for_reference_context"])
        self.assertEqual(result["trade_decision"], "NO TRADE")
        self.assertFalse(result["broker_quote_verified"])

    def test_single_source_degrades(self):
        result = assess_public_feed_quality("BTCUSD", self.btc_payload(count=1))
        self.assertEqual(result["quality"], "DEGRADED")
        self.assertFalse(result["usable_for_reference_context"])

    def test_excessive_dispersion_degrades(self):
        result = assess_public_feed_quality("BTCUSD", self.btc_payload(dispersion=0.3))
        self.assertEqual(result["quality"], "DEGRADED")

    def test_missing_dispersion_degrades(self):
        payload = self.btc_payload()
        payload["cross_exchange_check"] = None
        self.assertEqual(assess_public_feed_quality("BTCUSD", payload)["quality"], "DEGRADED")

    def test_gold_stays_limited_and_no_trade(self):
        result = assess_public_feed_quality(
            "XAUUSD", {"symbol": "XAUUSD", "available_reference": "Yahoo Finance"}
        )
        self.assertEqual(result["quality"], "LIMITED_REFERENCE")
        self.assertEqual(result["trade_decision"], "NO TRADE")

    def test_mismatched_payload_fails_closed(self):
        result = assess_public_feed_quality("BTCUSD", {"symbol": "XAUUSD"})
        self.assertEqual(result["quality"], "UNAVAILABLE")
        self.assertEqual(result["trade_decision"], "NO TRADE")

    def test_unsupported_symbol_rejected(self):
        with self.assertRaisesRegex(ValueError, "BTCUSD or XAUUSD"):
            assess_public_feed_quality("EURUSD", {})


if __name__ == "__main__":
    unittest.main()
