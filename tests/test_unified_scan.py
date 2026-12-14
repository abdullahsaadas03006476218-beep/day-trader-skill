import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from railway_app.unified_scan import (
    CORE_MARKETS, EXTENDED_PUBLIC_MARKETS, SKILLS, build_unified_market_scan,
)
from railway_app.runner import once_per_minutes, refresh_core_market_scans


class UnifiedMarketScanTests(unittest.TestCase):
    def test_core_and_extended_markets_are_kept_in_separate_lanes(self):
        levels = {"entry_reference": 100, "stop_loss_reference": 98,
                  "take_profit_reference": 103, "status": "RESEARCH_ONLY_NOT_EXECUTABLE"}
        rows = [
            {"symbol": "XAUUSD", "quality_status": "BROKER_VERIFICATION_REQUIRED",
             "candidate_direction": "SELL", "evidence_score": 70,
             "reference_levels": levels, "as_of": "2026-12-14T00:00:00+00:00"},
            {"symbol": "BTCUSD", "quality_status": "TIMEFRAME_CONFLICT",
             "candidate_direction": None, "evidence_score": 0},
        ]
        watchlist = {
            "mode": "daily", "as_of": "2026-12-14T00:00:00+00:00",
            "universe": 300, "scanned": 280, "failed": 20,
            "hits": [{"symbol": "AAPL", "setup": "breakout_20d", "price": 200,
                      "volume": 2_000_000}],
        }
        report = build_unified_market_scan(rows, watchlist, [])
        lanes = report["market_lanes"]
        self.assertEqual({x["symbol"] for x in lanes["core_markets"]}, set(CORE_MARKETS))
        self.assertEqual({x["symbol"] for x in lanes["extended_public_markets"]},
                         set(EXTENDED_PUBLIC_MARKETS))
        gold = next(x for x in lanes["core_markets"] if x["symbol"] == "XAUUSD")
        self.assertEqual(gold["status"], "RESEARCH_WATCH")
        self.assertEqual(gold["signal"], "WAIT")
        self.assertEqual(gold["candidate_direction"], "SELL")
        btc = next(x for x in lanes["core_markets"] if x["symbol"] == "BTCUSD")
        self.assertEqual(btc["status"], "WAIT")
        self.assertEqual(lanes["us_equity_scanner"]["matches"][0]["symbol"], "AAPL")
        self.assertEqual(lanes["us_equity_scanner"]["matches"][0]["signal"], "WAIT")
        self.assertEqual(lanes["us_equity_scanner"]["hit_count"], 1)

    def test_missing_feeds_and_unscanned_asset_classes_are_explicit(self):
        report = build_unified_market_scan([], {}, [])
        self.assertTrue(all(x["status"] == "WAIT" for x in report["market_lanes"]["core_markets"]))
        unavailable = report["coverage"]["not_currently_scanned_without_verified_free_intraday_adapter"]
        self.assertIn("indices", unavailable)
        self.assertIn("listed futures", unavailable)
        self.assertEqual(report["kronos"]["status"], "DESIGN_ONLY_NOT_ACTIVE")
        self.assertEqual(report["safety"]["max_planned_loss_usd"], 0.50)
        self.assertEqual(report["safety"]["exness_access"], "NOT_USED")
        self.assertFalse(report["ranking_policy"]["evidence_points_are_probabilities"])

    def test_all_eleven_skill_slots_are_present_even_when_not_run(self):
        report = build_unified_market_scan([], {}, [])
        self.assertEqual(set(report["skill_chain"]), set(SKILLS))
        self.assertTrue(all(v["status"] == "not_run_in_this_cycle"
                            for v in report["skill_chain"].values()))

    def test_scan_results_are_ordered_by_evidence_only_within_market_lane(self):
        rows = [
            {"symbol": "EURUSD", "quality_status": "BROKER_VERIFICATION_REQUIRED",
             "candidate_direction": "SELL", "evidence_score": 50},
            {"symbol": "GBPUSD", "quality_status": "BROKER_VERIFICATION_REQUIRED",
             "candidate_direction": "SELL", "evidence_score": 80},
        ]
        report = build_unified_market_scan(rows, {}, [])
        ranked = report["market_lanes"]["core_markets"]
        self.assertEqual(ranked[0]["symbol"], "GBPUSD")
        self.assertEqual(ranked[1]["symbol"], "EURUSD")


class RunnerUnifiedScanTests(unittest.TestCase):
    def test_interval_marker_limits_refresh(self):
        markers = {}
        now = datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc)
        self.assertTrue(once_per_minutes("scan", 15, now, markers))
        self.assertFalse(once_per_minutes("scan", 15, now, markers))
        self.assertTrue(once_per_minutes("scan", 15, now.replace(minute=15), markers))

    def test_refresh_requests_only_public_signal_quality_for_core_and_extended(self):
        def fake(base, symbol, timeout):
            return {"symbol": symbol, "quality_status": "TIMEFRAME_CONFLICT"}
        with patch("railway_app.runner._fetch_public_signal", side_effect=fake):
            result = refresh_core_market_scans()
        self.assertEqual(result["symbols"], list(CORE_MARKETS + EXTENDED_PUBLIC_MARKETS))
        self.assertEqual(len(result["results"]), len(CORE_MARKETS + EXTENDED_PUBLIC_MARKETS))
        self.assertEqual(result["execution"], "disabled")
        self.assertEqual(result["exness_access"], "not_used")


if __name__ == "__main__":
    unittest.main()
