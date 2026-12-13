import json
import threading
import unittest
from http.server import HTTPServer
from urllib.error import HTTPError
from urllib.request import urlopen
from unittest.mock import patch

from railway_app.server import Handler


class DataQualityRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = "http://127.0.0.1:%s" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def get_json(self, path):
        with urlopen(self.base_url + path, timeout=3) as response:
            return response.status, json.loads(response.read().decode())

    def btc_payload(self, source_count=3, dispersion=0.1):
        names = ["Binance spot BTCUSDT", "Coinbase BTC-USD", "Kraken XBTUSD"]
        return {
            "symbol": "BTCUSD",
            "sources": [
                {"source": name, "status": "ok", "data": {"bid": 100, "ask": 101}}
                for name in names[:source_count]
            ],
            "cross_exchange_check": {"max_spread_percent": dispersion},
        }

    def test_btc_route_returns_reference_only_pass(self):
        with patch("railway_app.server.market_intelligence", return_value=self.btc_payload()):
            status, result = self.get_json("/data-quality?symbol=BTCUSD")
        self.assertEqual(status, 200)
        self.assertEqual(result["quality"], "REFERENCE_OK")
        self.assertEqual(result["trade_decision"], "NO TRADE")
        self.assertFalse(result["broker_quote_verified"])
        self.assertEqual(result["trade_execution"], "disabled")

    def test_btc_route_fails_closed_when_sources_are_insufficient(self):
        with patch("railway_app.server.market_intelligence", return_value=self.btc_payload(source_count=1)):
            status, result = self.get_json("/data-quality?symbol=BTCUSD")
        self.assertEqual(status, 200)
        self.assertEqual(result["quality"], "DEGRADED")
        self.assertEqual(result["trade_decision"], "NO TRADE")

    def test_btc_route_fails_closed_on_excessive_dispersion(self):
        with patch("railway_app.server.market_intelligence", return_value=self.btc_payload(dispersion=0.4)):
            status, result = self.get_json("/data-quality?symbol=BTCUSD")
        self.assertEqual(status, 200)
        self.assertEqual(result["quality"], "DEGRADED")
        self.assertFalse(result["usable_for_reference_context"])

    def test_gold_route_is_limited_reference_and_never_a_signal(self):
        payload = {"symbol": "XAUUSD", "available_reference": "Yahoo Finance"}
        with patch("railway_app.server.market_intelligence", return_value=payload):
            status, result = self.get_json("/data-quality?symbol=XAUUSD")
        self.assertEqual(status, 200)
        self.assertEqual(result["quality"], "LIMITED_REFERENCE")
        self.assertEqual(result["trade_decision"], "NO TRADE")
        self.assertFalse(result["broker_quote_verified"])
        self.assertEqual(result["trade_execution"], "disabled")

    def test_unsupported_symbol_returns_bad_request(self):
        with patch("railway_app.server.market_intelligence", return_value={}):
            with self.assertRaises(HTTPError) as caught:
                self.get_json("/data-quality?symbol=USDCAD")
        self.assertEqual(caught.exception.code, 400)
        result = json.loads(caught.exception.read().decode())
        self.assertEqual(result["trade_decision"], "NO TRADE")
        self.assertEqual(result["trade_execution"], "disabled")

    def test_upstream_failure_returns_service_unavailable_and_no_trade(self):
        with patch("railway_app.server.market_intelligence", side_effect=RuntimeError("feed down")):
            with self.assertRaises(HTTPError) as caught:
                self.get_json("/data-quality?symbol=BTCUSD")
        self.assertEqual(caught.exception.code, 503)
        result = json.loads(caught.exception.read().decode())
        self.assertEqual(result["error"], "public_feed_quality_unavailable")
        self.assertEqual(result["trade_decision"], "NO TRADE")
        self.assertEqual(result["trade_execution"], "disabled")


if __name__ == "__main__":
    unittest.main()
