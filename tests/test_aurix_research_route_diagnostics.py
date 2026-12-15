import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import urlopen
from unittest.mock import patch

from railway_app.server import Handler


class AurixResearchRouteDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%s/aurix-rsi-variant-research?symbol=EURUSD&folds=4" % (
            self.server.server_address[1]
        )

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_feed_failure_identifies_interval_and_preserves_safe_no_trade_state(self):
        with patch("railway_app.server.TIMEFRAMES", (("15m", 900),)), patch(
            "railway_app.server._load_timeframe_candles",
            side_effect=RuntimeError("Yahoo HTTP 429; fallback unavailable"),
        ):
            try:
                urlopen(self.url, timeout=5)
                self.fail("Expected a 503 research-data response.")
            except HTTPError as response:
                self.assertEqual(response.code, 503)
                payload = json.loads(response.read().decode("utf-8"))

        self.assertEqual(payload["status"], "RESEARCH_DATA_UNAVAILABLE")
        self.assertEqual(payload["symbol"], "EURUSD")
        self.assertEqual(payload["failed_interval"], "15m")
        self.assertEqual(payload["error_type"], "RuntimeError")
        self.assertIn("Yahoo HTTP 429", payload["error"])
        self.assertTrue(payload["research_only"])
        self.assertEqual(payload["decision"], "NO TRADE")
        self.assertEqual(payload["trade_execution"], "disabled")
        self.assertFalse(payload["orders_placed"])


if __name__ == "__main__":
    unittest.main()
