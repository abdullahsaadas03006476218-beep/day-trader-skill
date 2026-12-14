import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
from urllib.request import Request, urlopen
from unittest.mock import patch

from railway_app.server import Handler


class ForwardTestingRouteTests(unittest.TestCase):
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

    def aligned_analysis(self):
        current = datetime.now(timezone.utc)
        aligned_minute = current.minute - (current.minute % 5)
        stamp = current.replace(minute=aligned_minute, second=0, microsecond=0).isoformat()
        frames = {key: {"bias": "bullish", "as_of": stamp, "close": 110,
                        "ema20": 108, "ema50": 105, "rsi14": 60, "atr14": 1.5}
                  for key in ("4h", "1h", "15m", "5m")}
        self._entry_stamp = stamp
        return {"as_of": datetime.now(timezone.utc).isoformat(), "timeframes": frames,
                "timeframe_errors": {}, "providers": {key: "public composite" for key in frames},
                "alignment": {"complete": True, "direction": "bullish", "all_four_aligned": True}}

    def test_total_refresh_outage_is_reported_and_retry_cooldown_is_reset(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            os.environ, {"FORWARD_TEST_STATE_PATH": os.path.join(temp, "state.json")}
        ), patch("railway_app.server.forward_refresh_due", return_value=True), patch(
            "railway_app.server.multi_timeframe_analysis",
            side_effect=RuntimeError("public history temporarily unavailable")
        ), patch("railway_app.server.forward_refresh_failed") as failed, patch(
            "railway_app.server.ExnessReadOnlyClient.from_env",
            side_effect=AssertionError("Exness must not be accessed")
        ):
            request = Request(self.base_url + "/forward-test/refresh", data=b"", method="POST")
            result = json.loads(urlopen(request, timeout=3).read().decode())
            self.assertEqual(result["status"], "REFRESH_UNAVAILABLE")
            self.assertEqual(len(result["source_errors"]), 2)
            self.assertEqual(result["report"]["total_predictions"], 0)
            failed.assert_called_once_with()
            self.assertEqual(result["trade_execution"], "disabled")
            self.assertFalse(result["orders_placed"])
            self.assertEqual(result["exness_access"], "not_used")

    def test_refresh_records_public_candidates_without_exness(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(
            os.environ, {"FORWARD_TEST_STATE_PATH": os.path.join(temp, "state.json")}
        ), patch("railway_app.server.forward_refresh_due", return_value=True), patch(
            "railway_app.server.multi_timeframe_analysis", return_value=self.aligned_analysis()
        ), patch("railway_app.server.fetch_crypto_history", return_value={
            "data_quality": "PASS", "candles": [{
                "time": self._entry_stamp,
                "open": 110, "high": 111, "low": 109, "close": 110.5,
            }], "source_count": 3,
        }), patch("railway_app.server.ExnessReadOnlyClient.from_env",
                  side_effect=AssertionError("Exness must not be accessed")):
            request = Request(self.base_url + "/forward-test/refresh", data=b"", method="POST")
            result = json.loads(urlopen(request, timeout=3).read().decode())
            self.assertEqual(result["status"], "REFRESH_COMPLETE")
            self.assertEqual(result["report"]["total_predictions"], 2)
            self.assertEqual(result["report"]["open"], 2)
            self.assertEqual(result["trade_execution"], "disabled")
            self.assertFalse(result["orders_placed"])
            self.assertIn("4h", result["symbols"][0]["timeframe_observations"])
            self.assertTrue(result["symbols"][0]["reasons"])
            self.assertIsNotNone(result["symbols"][0]["evidence_score"])
            report = json.loads(urlopen(self.base_url + "/forward-test/report", timeout=3).read().decode())
            self.assertEqual(report["total_predictions"], 2)
            self.assertEqual(report["closed"], 0)


if __name__ == "__main__":
    unittest.main()
