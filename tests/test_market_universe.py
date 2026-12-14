import unittest
from unittest.mock import patch

from railway_app.market_universe import discover_instruments


class MarketUniverseTests(unittest.TestCase):
    @patch("railway_app.market_universe._get_json")
    def test_discovers_and_normalizes_catalogue_symbols(self, fetch):
        fetch.return_value = [
            {"name": "eurusd", "description": "Euro vs US Dollar", "type": "Forex",
             "exchange": "Forex", "source": "MT5"},
            {"name": "AAPL", "description": "Apple", "type": "Stock"},
            {"name": "EURUSD", "type": "Forex"},
            {"name": "bad symbol!", "type": "Forex"},
        ]
        result = discover_instruments(limit=10)
        self.assertEqual(result["status"], "OK")
        self.assertEqual([x["symbol"] for x in result["instruments"]], ["EURUSD", "AAPL"])
        self.assertEqual(result["instruments"][0]["asset_class"], "forex")
        self.assertFalse(result["orders_placed"])
        self.assertEqual(result["trade_execution"], "disabled")
        fetch.assert_called_once()

    @patch("railway_app.market_universe._get_json")
    def test_asset_class_filter_and_search(self, fetch):
        fetch.return_value = [
            {"name": "EURUSD", "type": "Forex"},
            {"name": "BTCUSD", "type": "Crypto"},
        ]
        result = discover_instruments(asset_class="crypto", query="bitcoin")
        self.assertEqual([x["symbol"] for x in result["instruments"]], ["BTCUSD"])
        self.assertIn("/symbols/search?", fetch.call_args.args[0])

    def test_rejects_bad_filter_and_limit(self):
        with self.assertRaises(ValueError):
            discover_instruments(asset_class="unknown")
        with self.assertRaises(ValueError):
            discover_instruments(limit=501)

    @patch("railway_app.market_universe._get_json", side_effect=TimeoutError("timeout"))
    def test_feed_failure_fails_closed(self, fetch):
        result = discover_instruments()
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertEqual(result["decision"], "WAIT")
        self.assertFalse(result["orders_placed"])


if __name__ == "__main__":
    unittest.main()
