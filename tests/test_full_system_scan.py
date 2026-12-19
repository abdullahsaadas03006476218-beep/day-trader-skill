import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from railway_app.full_system_scan import build_full_system_scan, scan_one


class FullSystemScanTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)

    def test_final_decision_stays_wait_without_broker_verification(self):
        frames = {}
        for key, stamp in (("4h", "2026-12-15T08:00:00+00:00"),
                           ("1h", "2026-12-15T11:00:00+00:00"),
                           ("15m", "2026-12-15T11:45:00+00:00"),
                           ("5m", "2026-12-15T11:55:00+00:00")):
            frames[key] = {"as_of": stamp, "bias": "bearish", "close": 99,
                           "ema20": 100, "ema50": 101, "rsi14": 40, "atr14": 1}
        analysis = {"timeframes": frames, "timeframe_errors": {},
                    "as_of": "2026-12-15T12:00:00+00:00"}
        with patch("railway_app.full_system_scan._analysis_for", return_value=analysis), \
             patch("railway_app.full_system_scan.coverage_report", return_value={"providers": {}}):
            result = scan_one("EURUSD", self.now)
        self.assertEqual(result["data_quality"]["status"], "PASS")
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["risk_check"]["status"], "BLOCKED")
        self.assertEqual(result["profit_estimate"]["status"], "UNAVAILABLE")
        levels = result["technical_assessment"]["reference_levels"]
        self.assertEqual(levels["entry_reference"], 99.0)
        self.assertEqual(levels["stop_loss_reference"], 100.5)
        self.assertEqual(levels["take_profit_1_reference"], 97.5)
        self.assertEqual(levels["take_profit_2_reference"], 96.75)
        self.assertEqual(levels["take_profit_3_reference"], 96.0)
        self.assertEqual(result["technical_assessment"]["plan_status"], "RESEARCH_PLAN_ONLY")
        self.assertFalse(result["orders_placed"])

    def test_stale_data_fails_closed(self):
        frames = {}
        for key in ("4h", "1h", "15m", "5m"):
            frames[key] = {"as_of": "2026-12-14T00:00:00+00:00", "bias": "bearish",
                           "close": 99, "ema20": 100, "ema50": 101, "rsi14": 40, "atr14": 1}
        analysis = {"timeframes": frames, "timeframe_errors": {}, "as_of": "2026-12-14T00:00:00+00:00"}
        with patch("railway_app.full_system_scan._analysis_for", return_value=analysis):
            result = scan_one("EURUSD", self.now)
        self.assertEqual(result["data_quality"]["status"], "FAIL")
        self.assertEqual(result["decision"], "WAIT")

    def test_missing_timeframe_exposes_provider_error(self):
        analysis = {
            "timeframes": {"1h": {"bias": "neutral", "as_of": "2026-12-15T11:00:00+00:00"}},
            "providers": {"1h": "test public feed"},
            "timeframe_errors": {"4h": "provider timeout"},
            "as_of": "2026-12-15T12:00:00+00:00",
        }
        with patch("railway_app.full_system_scan._analysis_for", return_value=analysis):
            result = scan_one("BTCUSD", self.now)
        self.assertEqual(result["data_quality"]["status"], "FAIL")
        self.assertIn("4h", result["data_quality"]["missing_timeframes"])
        self.assertEqual(result["data_quality"]["timeframe_errors"]["4h"], "provider timeout")
        self.assertEqual(result["timeframe_diagnostics"]["4h"]["error"], "provider timeout")
        self.assertEqual(result["decision"], "WAIT")
        self.assertFalse(result["orders_placed"])

    def test_unavailable_symbol_is_not_fabricated(self):
        result = scan_one("OILXYZ", self.now)
        self.assertEqual(result["status"], "UNSUPPORTED_OR_NOT_CONNECTED")
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["news_context"]["status"], "UNAVAILABLE")

    def test_batch_scan_reports_partial_and_never_promotes_buy_sell(self):
        with patch("railway_app.full_system_scan.scan_one", side_effect=[
            {"symbol": "EURUSD", "status": "ASSESSMENT_COMPLETE", "data_quality": {"status": "PASS"},
             "technical_assessment": {"candidate_direction": "SELL"}, "decision": "WAIT"},
            {"symbol": "BTCUSD", "status": "SOURCE_UNAVAILABLE", "data_quality": {"status": "FAIL"},
             "technical_assessment": {}, "decision": "WAIT"},
        ]), patch("railway_app.full_system_scan.coverage_report", return_value={"providers": {}}):
            report = build_full_system_scan(["EURUSD", "BTCUSD"], self.now)
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["system_gates"]["risk"], "BLOCKED")
        self.assertEqual(report["summary"]["sell_candidates"], 1)
        self.assertEqual(report["summary"]["wait"], 2)
        self.assertTrue(all(x["decision"] == "WAIT" for x in report["results"]))

    def test_duplicate_or_oversized_requests_rejected(self):
        with self.assertRaises(ValueError):
            build_full_system_scan(["EURUSD", "EURUSD"], self.now)
        with self.assertRaises(ValueError):
            build_full_system_scan(["EURUSD"] * 13, self.now)


if __name__ == "__main__":
    unittest.main()
