import json
import os
import threading
import unittest
from http.server import HTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

from railway_app.server import Handler


class ExnessConnectionRouteTests(unittest.TestCase):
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

    def test_missing_credentials_fails_closed_without_echoing_secrets(self):
        names = ("EXN_API_KEY", "EXN_PRIVATE_KEY", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL")
        with patch.dict(os.environ, {name: "" for name in names}):
            with self.assertRaises(HTTPError) as caught:
                urlopen(self.base_url + "/exness-connection", timeout=3)
        self.assertEqual(caught.exception.code, 503)
        result = json.loads(caught.exception.read().decode())
        self.assertEqual(result["status"], "NOT_CONFIGURED")
        self.assertEqual(set(result["missing_variables"]), set(names))
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])
        self.assertFalse(result["credentials_exposed"])


if __name__ == "__main__":
    unittest.main()
