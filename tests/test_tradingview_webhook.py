import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from railway_app.tradingview_webhook import ingest_tradingview_alert, tradingview_status


class TradingViewWebhookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "alerts.json"
        self.now = datetime.now(timezone.utc)
        self.payload = {
            "secret": "test-secret-value-that-is-long-enough",
            "symbol": "BTCUSDT", "tickerid": "BINANCE:BTCUSDT", "exchange": "BINANCE",
            "timeframe": "15",
            "time": (self.now - timedelta(minutes=10)).isoformat(),
            "timenow": self.now.isoformat(),
            "open": 100, "high": 103, "low": 99, "close": 102, "volume": 12,
            "confirmed": True, "action": "bar_close",
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_valid_alert_is_stored_as_evidence_only(self):
        result = ingest_tradingview_alert(self.payload, self.payload["secret"], self.path, self.now)
        self.assertEqual(result["status"], "ACCEPTED_AS_EVIDENCE")
        self.assertEqual(result["decision_effect"], "NONE")
        stored = json.loads(self.path.read_text())["alerts"][0]
        self.assertNotIn("secret", stored)
        self.assertEqual(stored["trade_execution"], "disabled")
        self.assertEqual(tradingview_status(self.path, configured=True)["alerts_received"], 1)

    def test_duplicate_bar_is_ignored(self):
        ingest_tradingview_alert(self.payload, self.payload["secret"], self.path, self.now)
        result = ingest_tradingview_alert(self.payload, self.payload["secret"], self.path, self.now)
        self.assertEqual(result["status"], "DUPLICATE_IGNORED")
        self.assertEqual(len(json.loads(self.path.read_text())["alerts"]), 1)

    def test_wrong_token_is_rejected(self):
        with self.assertRaises(PermissionError):
            ingest_tradingview_alert(self.payload, "different-secret", self.path, self.now)

    def test_unconfigured_token_is_rejected(self):
        with self.assertRaises(RuntimeError):
            ingest_tradingview_alert(self.payload, "", self.path, self.now)

    def test_unconfirmed_or_stale_alert_is_rejected(self):
        unconfirmed = dict(self.payload, confirmed=False)
        with self.assertRaisesRegex(ValueError, "confirmed_bar_required"):
            ingest_tradingview_alert(unconfirmed, self.payload["secret"], self.path, self.now)
        stale = dict(self.payload, timenow=(self.now - timedelta(minutes=8)).isoformat())
        with self.assertRaisesRegex(ValueError, "alert_timestamp_stale_or_future"):
            ingest_tradingview_alert(stale, self.payload["secret"], self.path, self.now)

    def test_inconsistent_ohlc_is_rejected(self):
        invalid = dict(self.payload, high=98)
        with self.assertRaisesRegex(ValueError, "ohlc_inconsistent"):
            ingest_tradingview_alert(invalid, self.payload["secret"], self.path, self.now)


if __name__ == "__main__":
    unittest.main()
