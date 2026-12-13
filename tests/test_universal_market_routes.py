import json
import threading
import unittest
from http.server import HTTPServer
from urllib.request import urlopen
from unittest.mock import patch

from railway_app.server import Handler


class UniversalMarketRoutesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%s" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def test_coverage_route_reports_analysis_only(self):
        result = json.loads(urlopen(self.base + "/market-intelligence/coverage", timeout=3).read())
        self.assertEqual(len(result["asset_classes"]), 9)
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertEqual(result["exness_access"], "not_used")

    def test_quote_route_uses_configured_adapter(self):
        expected = {
            "status": "ok",
            "observation": {"provider": "twelve_data", "price": 123.45},
            "trade_execution": "disabled",
            "orders_placed": False,
        }
        with patch("railway_app.server.read_quote", return_value=expected) as quote:
            result = json.loads(urlopen(
                self.base + "/market-intelligence/quote?symbol=AAPL&asset_class=equities",
                timeout=3,
            ).read())
        quote.assert_called_once_with("AAPL", "equities")
        self.assertEqual(result["observation"]["price"], 123.45)
        self.assertFalse(result["orders_placed"])

    def test_quote_route_requires_both_parameters(self):
        try:
            urlopen(self.base + "/market-intelligence/quote?symbol=AAPL", timeout=3)
        except Exception as exc:
            self.assertEqual(exc.code, 400)
            result = json.loads(exc.read())
        else:
            self.fail("missing asset_class should return HTTP 400")
        self.assertEqual(result["error"], "symbol_and_asset_class_required")


if __name__ == "__main__":
    unittest.main()
