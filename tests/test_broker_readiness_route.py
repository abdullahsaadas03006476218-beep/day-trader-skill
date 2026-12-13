import json
import threading
import unittest
from http.server import HTTPServer
from urllib.error import HTTPError
from urllib.request import urlopen

from railway_app.server import Handler


class BrokerReadinessRouteTests(unittest.TestCase):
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

    def test_supported_symbols_return_no_trade_until_verified(self):
        for symbol in ("BTCUSD", "XAUUSD", "EURUSD", "USDJPY", "GBPJPY"):
            with urlopen(self.base_url + "/broker-readiness?symbol=" + symbol, timeout=3) as response:
                result = json.loads(response.read().decode())
                self.assertEqual(response.status, 200)
            self.assertEqual(result["decision"], "NO TRADE")
            self.assertFalse(result["broker_quote_verified"])
            self.assertFalse(result["contract_spec_verified"])
            self.assertEqual(result["trade_execution"], "disabled")

    def test_unsupported_symbol_returns_400_and_no_trade(self):
        with self.assertRaises(HTTPError) as caught:
            urlopen(self.base_url + "/broker-readiness?symbol=USDCAD", timeout=3)
        self.assertEqual(caught.exception.code, 400)
        result = json.loads(caught.exception.read().decode())
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertFalse(result["orders_placed"])


if __name__ == "__main__":
    unittest.main()
