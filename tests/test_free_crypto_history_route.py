import json
import threading
import unittest
from http.server import HTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

from railway_app.server import Handler


class FreeCryptoHistoryRouteTests(unittest.TestCase):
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

    def test_quality_pass_returns_reference_only_history_without_exness(self):
        history = {
            "symbol": "BTCUSD", "interval": "15m", "status": "ok",
            "decision": "REFERENCE_ONLY", "data_quality": "PASS",
            "source_count": 2, "candles": [{"time": "2026-12-14T10:00:00+00:00"}],
            "analysis_only": True, "trade_execution": "disabled", "orders_placed": False,
        }
        url = self.base_url + "/market-intelligence/free-history?symbol=BTCUSD&interval=15m&limit=200"
        with patch("railway_app.server.fetch_crypto_history", return_value=history) as fetch, patch(
            "railway_app.server.ExnessReadOnlyClient.from_env",
            side_effect=AssertionError("Exness must not be accessed"),
        ):
            result = json.loads(urlopen(url, timeout=3).read().decode())
        fetch.assert_called_once_with("BTCUSD", "15m", 200)
        self.assertEqual(result["decision"], "REFERENCE_ONLY")
        self.assertEqual(result["source_count"], 2)
        self.assertFalse(result["orders_placed"])

    def test_degraded_history_returns_503_and_wait(self):
        history = {
            "symbol": "BTCUSD", "interval": "15m", "status": "degraded",
            "decision": "WAIT", "data_quality": "FAIL", "source_count": 1,
            "candles": [], "trade_execution": "disabled", "orders_placed": False,
        }
        url = self.base_url + "/market-intelligence/free-history?symbol=BTCUSD&interval=15m&limit=200"
        with patch("railway_app.server.fetch_crypto_history", return_value=history):
            with self.assertRaises(HTTPError) as caught:
                urlopen(url, timeout=3)
        self.assertEqual(caught.exception.code, 503)
        result = json.loads(caught.exception.read().decode())
        self.assertEqual(result["decision"], "WAIT")
        self.assertFalse(result["orders_placed"])

    def test_invalid_symbol_returns_400(self):
        url = self.base_url + "/market-intelligence/free-history?symbol=XAUUSD&interval=15m&limit=200"
        with self.assertRaises(HTTPError) as caught:
            urlopen(url, timeout=3)
        self.assertEqual(caught.exception.code, 400)
        result = json.loads(caught.exception.read().decode())
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["trade_execution"], "disabled")


if __name__ == "__main__":
    unittest.main()
