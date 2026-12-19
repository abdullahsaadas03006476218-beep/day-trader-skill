import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from railway_app.tradingview_webhook import ingest_tradingview_alert, tradingview_status, tradingview_evidence_for_analysis


class TradingViewWebhookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "alerts.json"
        self.now = datetime.now(timezone.utc)
        self.payload = {
            "secret": "test-secret-value-that-is-long-enough",
            "symbol": "BTCUSDT", "tickerid": "BINANCE:BTCUSDT", "exchange": "BINANCE",
            "timeframe": "15",
            "time": (self.now - timedelta(minutes=16)).isoformat(),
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

    def test_mtf_crosscheck_matches_exact_symbol_and_is_non_authoritative(self):
        ingest_tradingview_alert(self.payload, self.payload["secret"], self.path, self.now)
        result = tradingview_evidence_for_analysis("BTCUSDT", {"timeframes": {"15m": {"close": 102.1}}}, self.path, self.now)
        self.assertEqual(result["status"], "EVIDENCE_AVAILABLE")
        self.assertEqual(result["timeframes"]["15m"]["status"], "PRICE_CLOSE_ENOUGH_FOR_REFERENCE")
        self.assertEqual(result["decision_effect"], "NONE")
        self.assertEqual(result["signal_grade_effect"], "NONE")
        self.assertEqual(result["trade_execution"], "disabled")

    def test_mtf_crosscheck_does_not_alias_symbols(self):
        ingest_tradingview_alert(self.payload, self.payload["secret"], self.path, self.now)
        result = tradingview_evidence_for_analysis("BTCUSD", {"timeframes": {"15m": {"close": 102}}}, self.path, self.now)
        self.assertEqual(result["status"], "NO_FRESH_MATCHING_EVIDENCE")
        self.assertEqual(result["timeframes"]["15m"]["status"], "NO_TRADINGVIEW_ALERT")

    def test_mtf_crosscheck_flags_divergence_for_review_only(self):
        ingest_tradingview_alert(self.payload, self.payload["secret"], self.path, self.now)
        result = tradingview_evidence_for_analysis("BTCUSDT", {"timeframes": {"15m": {"close": 105}}}, self.path, self.now)
        self.assertEqual(result["timeframes"]["15m"]["status"], "PRICE_DIVERGENCE_REVIEW")
        self.assertEqual(result["decision_effect"], "NONE")

    def test_inconsistent_ohlc_is_rejected(self):
        invalid = dict(self.payload, high=98)
        with self.assertRaisesRegex(ValueError, "ohlc_inconsistent"):
            ingest_tradingview_alert(invalid, self.payload["secret"], self.path, self.now)


if __name__ == "__main__":
    unittest.main()
