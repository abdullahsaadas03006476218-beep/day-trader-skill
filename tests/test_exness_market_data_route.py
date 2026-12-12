import json
import threading
import unittest
from http.server import HTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

from railway_app.server import Handler


class ExnessMarketDataRouteTests(unittest.TestCase):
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

    def test_returns_read_only_tick_snapshot(self):
        expected = {
            "status": "LIVE_TICK_RECEIVED",
            "symbol": "BTCUSD",
            "bid": 48000.1,
            "ask": 48000.4,
            "fresh": True,
            "broker_quote_verified": True,
            "contract_spec_verified": False,
            "decision": "NO TRADE",
            "trade_execution": "disabled",
            "orders_placed": False,
            "credentials_exposed": False,
        }
        with patch("railway_app.server.ExnessReadOnlyClient.from_env", return_value=object()), patch(
            "railway_app.server.read_market_snapshot", return_value=expected
        ) as read_tick:
            result = json.loads(urlopen(self.base_url + "/exness-market-data?symbol=BTCUSD", timeout=3).read())
        self.assertEqual(result, expected)
        read_tick.assert_called_once()

    def test_stream_failure_fails_closed_without_detail_leak(self):
        with patch("railway_app.server.ExnessReadOnlyClient.from_env", return_value=object()), patch(
            "railway_app.server.read_market_snapshot", side_effect=RuntimeError("private upstream detail")
        ):
            with self.assertRaises(HTTPError) as caught:
                urlopen(self.base_url + "/exness-market-data?symbol=BTCUSD", timeout=3)
        self.assertEqual(caught.exception.code, 503)
        result = json.loads(caught.exception.read().decode())
        self.assertEqual(result["status"], "MARKET_DATA_UNAVAILABLE")
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertFalse(result["broker_quote_verified"])
        self.assertFalse(result["contract_spec_verified"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])
        self.assertFalse(result["credentials_exposed"])
        self.assertNotIn("private upstream detail", json.dumps(result))

    def test_unsupported_symbol_is_rejected(self):
        with self.assertRaises(HTTPError) as caught:
            urlopen(self.base_url + "/exness-market-data?symbol=EURUSD", timeout=3)
        self.assertEqual(caught.exception.code, 400)
        result = json.loads(caught.exception.read().decode())
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertFalse(result["orders_placed"])


if __name__ == "__main__":
    unittest.main()
