import json
import unittest
from unittest.mock import patch
from io import BytesIO

from railway_app import analysis


class PublicBtcReferenceTests(unittest.TestCase):
    def test_btc_symbol_uses_public_spot_feed_and_parses_klines(self):
        rows = []
        for i in range(60):
            price = 50000 + i * 10
            rows.append([1700000000000 + i * 300000, str(price), str(price + 5),
                         str(price - 5), str(price + 2), "1.25", 0, "0", 0, 0, 0, "0"])
        response = BytesIO(json.dumps(rows).encode())
        with patch.object(analysis.urllib.request, "urlopen", return_value=response) as mocked:
            candles, provider = analysis.fetch_candles("BTCUSD", "5m")
        self.assertEqual(len(candles), 60)
        self.assertEqual(candles[-1]["close"], 50592.0)
        self.assertIn("BTCUSDT", provider)
        self.assertIn("api.binance.com/api/v3/klines", mocked.call_args.args[0].full_url)

    def test_btc_analysis_is_reference_only_and_never_emits_order(self):
        rows = []
        for i in range(60):
            price = 50000 + i * 10
            rows.append([1700000000000 + i * 300000, str(price), str(price + 5),
                         str(price - 5), str(price + 2), "1.25", 0, "0", 0, 0, 0, "0"])
        response = BytesIO(json.dumps(rows).encode())
        with patch.object(analysis.urllib.request, "urlopen", return_value=response):
            result = analysis.analyze("BTCUSD", "5m")
        self.assertEqual(result["execution"], "analysis_only_no_orders")
        self.assertEqual(result["risk_policy"]["max_planned_loss_usd"], 0.50)
        self.assertTrue(result["risk_policy"]["manual_only"])
        self.assertFalse(result["risk_policy"]["risk_sizing_permitted"])
        self.assertIn("not an Exness quote", result["warning"])
        self.assertNotIn("entry", result)
        self.assertEqual(result["risk_gate"]["status"], "NO TRADE")
        self.assertEqual(result["risk_policy"]["max_planned_loss_usd"], 0.50)
        self.assertFalse(result["risk_gate"]["broker_quote_verified"])

    def test_insufficient_btc_history_fails_closed(self):
        response = BytesIO(json.dumps([]).encode())
        with patch.object(analysis.urllib.request, "urlopen", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "Insufficient candle history"):
                analysis.fetch_candles("BTCUSD", "5m")

    def test_unknown_symbol_is_rejected(self):
        with self.assertRaises(ValueError):
            analysis.fetch_candles("ETHUSD", "5m")


if __name__ == "__main__":
    unittest.main()
