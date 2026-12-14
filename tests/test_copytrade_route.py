import json
import os
import threading
import unittest
from datetime import datetime, timezone
from http.server import HTTPServer
from urllib.error import HTTPError
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from railway_app.server import Handler


class CopyTradeRouteTests(unittest.TestCase):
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

    def payload(self):
        now = datetime.now(timezone.utc).isoformat()
        providers = []
        signals = []
        for pid in ("alpha", "beta"):
            providers.append({
                "provider_id": pid, "verified_live": True, "track_record_days": 180,
                "closed_trades": 300, "profit_factor": 1.8, "max_drawdown_pct": 8,
                "avg_r_multiple": 0.35, "max_risk_per_trade_pct": 0.5,
                "martingale": False, "grid": False,
            })
            signals.append({"provider_id": pid, "symbol": "BTCUSD", "side": "BUY",
                            "timestamp": now, "entry": 100, "stop_loss": 99,
                            "take_profit": 102})
        return {"providers": providers, "signals": signals}

    def test_myfxbook_browser_diagnostic_page_does_not_embed_credentials(self):
        response = urlopen(self.base_url + "/copytrade/myfxbook/test", timeout=3)
        page = response.read().decode()
        self.assertEqual(response.status, 200)
        self.assertIn("type=" + chr(34) + "password", page)
        self.assertIn("Authorization", page)
        self.assertIn("credentials:'same-origin'", page)
        self.assertIn("no-store", response.headers.get("Cache-Control"))
        self.assertNotIn("COPYTRADE_WEBHOOK_TOKEN", page.split("<script>")[0])

    def test_myfxbook_browser_diagnostic_authenticates_with_authorization_header(self):
        request = Request(
            self.base_url + "/copytrade/myfxbook/test",
            data=b"",
            headers={"Authorization": "Bearer test-secret"},
            method="POST",
        )
        with patch.dict(os.environ, {"COPYTRADE_WEBHOOK_TOKEN": "test-secret"}), \
             patch("railway_app.server.myfxbook_client_from_env") as client:
            client.return_value.snapshot.return_value = {
                "own_accounts": [{"id": 1}], "watched_accounts": []
            }
            response = urlopen(request, timeout=3)
            page = response.read().decode()
        self.assertEqual(response.status, 200)
        self.assertIn("LOGIN_SUCCESS", page)
        client.return_value.snapshot.assert_called_once_with()

    def test_myfxbook_browser_diagnostic_rejects_missing_authorization_header(self):
        request = Request(
            self.base_url + "/copytrade/myfxbook/test",
            data=b"",
            method="POST",
        )
        with patch.dict(os.environ, {"COPYTRADE_WEBHOOK_TOKEN": "test-secret"}), \
             patch("railway_app.server.myfxbook_client_from_env") as client:
            with self.assertRaises(HTTPError) as error:
                urlopen(request, timeout=3)
            page = error.exception.read().decode()
        self.assertEqual(error.exception.code, 401)
        self.assertIn("TOKEN_REJECTED", page)
        client.assert_not_called()

    def test_status_is_signal_only_and_has_no_live_connectors(self):
        result = json.loads(urlopen(self.base_url + "/copytrade/status", timeout=3).read().decode())
        self.assertEqual(result["status"], "signal_only")
        self.assertEqual(result["native_platform_connectors"], ["Myfxbook read-only personal-account API"])
        self.assertEqual(result["provider_verification"]["status"], "NO_INDEPENDENTLY_VERIFIED_PROVIDERS")
        self.assertFalse(result["provider_verification"]["native_platform_adapters_connected"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertEqual(result["exness_access"], "not_used")

    def test_webhook_fails_closed_when_token_not_configured(self):
        request = Request(self.base_url + "/copytrade/evaluate",
                          data=json.dumps(self.payload()).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(HTTPError) as error:
                urlopen(request, timeout=3)
        self.assertEqual(error.exception.code, 503)
        body = json.loads(error.exception.read().decode())
        self.assertEqual(body["decision"], "WAIT")
        self.assertFalse(body["orders_placed"])

    def test_authenticated_webhook_returns_consensus_without_execution(self):
        request = Request(self.base_url + "/copytrade/evaluate",
                          data=json.dumps(self.payload()).encode(),
                          headers={"Content-Type": "application/json",
                                   "Authorization": "Bearer test-secret"}, method="POST")
        with patch.dict(os.environ, {"COPYTRADE_WEBHOOK_TOKEN": "test-secret"}):
            result = json.loads(urlopen(request, timeout=3).read().decode())
        self.assertEqual(result["decision"], "WAIT")
        self.assertIsNone(result["candidate_direction"])
        self.assertEqual(result["copy_signal_status"], "UNVERIFIED_WAIT")
        self.assertEqual(result["independently_verified_provider_count"], 0)
        self.assertEqual(result["provider_verification"]["status"], "NO_INDEPENDENTLY_VERIFIED_PROVIDERS")
        self.assertFalse(result["provider_verification"]["native_platform_adapters_connected"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])
        self.assertEqual(result["exness_access"], "not_used")


if __name__ == "__main__":
    unittest.main()
