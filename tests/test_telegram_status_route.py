import json
import threading
import unittest
from http.server import HTTPServer
from urllib.request import urlopen
from unittest.mock import patch

from railway_app.server import Handler


class TelegramStatusRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = "http://127.0.0.1:%s/telegram/status" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def test_status_does_not_expose_token_or_enable_execution(self):
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "secret-test-token",
                                       "TELEGRAM_ALLOWED_CHAT_IDS": "123,456"}):
            result = json.loads(urlopen(self.url, timeout=3).read().decode())
        self.assertTrue(result["token_configured"])
        self.assertEqual(result["allowed_chat_count"], 2)
        self.assertNotIn("secret-test-token", json.dumps(result))
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])
        self.assertEqual(result["exness_order_access"], "none")
        self.assertIn("/fullscan SYMBOL", result["commands"])
        self.assertIn("/copytrade", result["commands"])

    def test_missing_token_reports_bot_not_configured(self):
        with patch.dict("os.environ", {}, clear=True):
            result = json.loads(urlopen(self.url, timeout=3).read().decode())
        self.assertFalse(result["token_configured"])
        self.assertEqual(result["signal_mode"], "WAIT_or_observation_only")


if __name__ == "__main__":
    unittest.main()
