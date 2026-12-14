import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch

from railway_app.server import Handler
from railway_app.runner import publish_unified_scan


class UnifiedScanPublishTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.report_path = os.path.join(self.temp.name, "unified-market-scan.json")
        self.token = "test-only-unified-scan-token"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%s" % self.server.server_port
        self.env = patch.dict(os.environ, {
            "UNIFIED_SCAN_INGEST_TOKEN": self.token,
            "UNIFIED_SCAN_STORE_PATH": self.report_path,
            "ANALYSIS_API_URL": self.base,
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def report(self):
        return {
            "report_type": "UNIFIED_CROSS_MARKET_RESEARCH",
            "as_of": "2026-12-14T08:00:00+00:00",
            "market_lanes": {},
            "safety": {"trade_execution": "DISABLED", "exness_access": "NOT_USED"},
        }

    def test_authenticated_report_is_published_and_read_back(self):
        body = json.dumps(self.report()).encode()
        req = Request(self.base + "/unified-market-scan", data=body, method="POST",
                      headers={"Content-Type": "application/json",
                               "X-Unified-Scan-Token": self.token})
        with urlopen(req, timeout=5) as response:
            result = json.loads(response.read())
        self.assertEqual(result["status"], "PUBLISHED")

        with urlopen(self.base + "/unified-market-scan", timeout=5) as response:
            saved = json.loads(response.read())
        self.assertEqual(saved["report_type"], "UNIFIED_CROSS_MARKET_RESEARCH")
        self.assertEqual(saved["safety"]["exness_access"], "NOT_USED")

    def test_missing_or_wrong_token_is_rejected(self):
        body = json.dumps(self.report()).encode()
        req = Request(self.base + "/unified-market-scan", data=body, method="POST")
        with self.assertRaises(HTTPError) as error:
            urlopen(req, timeout=5)
        self.assertEqual(error.exception.code, 401)

    def test_unsafe_execution_or_broker_access_report_is_rejected(self):
        report = self.report()
        report["safety"]["trade_execution"] = "ENABLED"
        req = Request(self.base + "/unified-market-scan", data=json.dumps(report).encode(),
                      method="POST", headers={"X-Unified-Scan-Token": self.token})
        with self.assertRaises(HTTPError) as error:
            urlopen(req, timeout=5)
        self.assertEqual(error.exception.code, 400)

    def test_runner_reports_missing_token_without_sending(self):
        with patch.dict(os.environ, {"UNIFIED_SCAN_INGEST_TOKEN": ""}):
            result = publish_unified_scan(self.report())
        self.assertEqual(result["status"], "NOT_CONFIGURED")


if __name__ == "__main__":
    unittest.main()
