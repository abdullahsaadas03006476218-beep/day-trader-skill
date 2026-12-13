import json
import os
import unittest
from unittest.mock import patch

from railway_app.universal_market_data import coverage_report, provider_status, read_quote


class UniversalMarketDataTests(unittest.TestCase):
    def test_coverage_lists_all_asset_classes_and_no_execution(self):
        report = coverage_report()
        names = {item["asset_class"] for item in report["asset_classes"]}
        self.assertEqual(names, {
            "equities", "etfs", "forex", "commodities", "futures",
            "options", "crypto", "indices", "rates_bonds",
        })
        self.assertEqual(report["trade_execution"], "disabled")
        self.assertEqual(report["exness_access"], "not_used")
        self.assertFalse(report["orders_placed"])

    def test_provider_status_never_exposes_key_values(self):
        with patch.dict(os.environ, {"TWELVE_DATA_API_KEY": "secret-value"}, clear=True):
            status = provider_status()
        self.assertEqual(status["twelve_data"]["status"], "configured_read_only")
        self.assertNotIn("secret-value", json.dumps(status))
        self.assertFalse(status["twelve_data"]["write_access"])

    def test_quote_returns_wait_when_no_provider_is_configured(self):
        with patch.dict(os.environ, {}, clear=True):
            result = read_quote("AAPL", "stocks")
        self.assertEqual(result["status"], "not_configured")
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["trade_execution"], "disabled")

    def test_quote_uses_twelve_data_without_any_broker(self):
        with patch.dict(os.environ, {"TWELVE_DATA_API_KEY": "test-key"}, clear=True), patch(
            "railway_app.universal_market_data._get_json",
            return_value={"close": "192.5", "currency": "USD", "exchange": "NASDAQ"},
        ) as fetch:
            result = read_quote("AAPL", "equities")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["observation"]["price"], 192.5)
        self.assertEqual(result["observation"]["provider"], "twelve_data")
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])
        fetch.assert_called_once()

    def test_invalid_asset_class_is_rejected(self):
        with self.assertRaises(ValueError):
            read_quote("AAPL", "unknown")


if __name__ == "__main__":
    unittest.main()
