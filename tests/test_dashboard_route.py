import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import urlopen

from railway_app.server import Handler


class DashboardRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = "http://127.0.0.1:%s/dashboard" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def test_dashboard_is_served_and_uses_existing_scan_api(self):
        with urlopen(self.url, timeout=5) as response:
            page = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn("text/html", response.headers.get("Content-Type", ""))
        self.assertIn("<title>AB ALVI BOT · Trading Intelligence</title>", page)
        self.assertIn("AB ALVI BOT / MARKET INTELLIGENCE", page)
        self.assertIn("/full-system-scan", page)
        self.assertIn("/forward-test/report", page)
        self.assertIn("DISABLED", page)
        self.assertIn("Scan now", page)
        self.assertIn("ENTRY REFERENCE", page)
        self.assertIn("STOP LOSS", page)
        self.assertIn("TAKE PROFIT 1 · 1R", page)
        self.assertIn("take_profit_1_reference", page)
        self.assertIn("NO VALID PRICE PLAN", page)
        self.assertIn("RSI & bearish pullback research", page)
        self.assertIn("/aurix-rsi-variant-research", page)
        self.assertIn("SMC / ICT strategy research", page)
        self.assertIn("/smc-ict-research", page)
        self.assertIn("Wilder RSI", page)
        self.assertIn("BEARISH_PULLBACK", page)

    def test_dashboard_has_no_order_submission_action(self):
        with urlopen(self.url, timeout=5) as response:
            page = response.read().decode("utf-8")
        self.assertNotIn("/orders", page)
        self.assertNotIn("place-order", page)
        self.assertNotIn("execute-trade", page)


if __name__ == "__main__":
    unittest.main()
