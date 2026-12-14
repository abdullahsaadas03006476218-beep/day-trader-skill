import unittest
from datetime import datetime, timedelta, timezone

from railway_app.aurix_replay import run_aurix_replay


class AurixReplayTests(unittest.TestCase):
    def fixtures(self, now):
        result = {}
        seconds_by_frame = {"4h": 14400, "1h": 3600, "15m": 900, "5m": 300}
        for frame, seconds in seconds_by_frame.items():
            rows, close = [], 100.0
            changes = (0.20, -0.15, 0.20, -0.15, 0.10)
            for index in range(200):
                if index:
                    close += changes[(index - 1) % len(changes)]
                stamp = now - timedelta(seconds=seconds * (200 - index))
                rows.append({
                    "time": stamp.isoformat(),
                    "open": close - 0.01,
                    "high": close + 0.08,
                    "low": close - 0.08,
                    "close": close,
                })
            result[frame] = rows
        return result

    def test_exact_rule_replay_runs_chronological_folds_and_never_executes(self):
        now = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
        result = run_aurix_replay(self.fixtures(now), symbol="EURUSD", as_of=now)
        self.assertEqual(result["status"], "AURIX_EXACT_RULE_REPLAY_COMPLETE")
        self.assertEqual(len(result["folds"]), 4)
        self.assertEqual(result["strategy_version"], "AURIX_MTF_CANDIDATE_V1")
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])
        self.assertIn("0.1", result["aggregate_oos_cost_sensitivity"])
        self.assertIn("rejection_diagnostics", result)
        self.assertEqual(set(result["timeframe_coverage_audit"]), {"4h", "1h", "15m", "5m"})
        for interval, audit in result["timeframe_coverage_audit"].items():
            self.assertGreater(audit["candles_overlapping_oos_window"], 0, interval)
            self.assertGreaterEqual(audit["largest_gap_seconds"], 0)
            self.assertEqual(audit["gap_classification"], "observed_gap_not_assumed_market_outage")
        self.assertEqual(
            sum(result["rejection_diagnostics"]["quality_status_counts"].values()),
            result["oos_bars_considered"] - result["data_quality_rejections"],
        )
        self.assertEqual(
            sum(result["rejection_diagnostics"]["bias_combinations"].values()),
            result["oos_bars_considered"] - result["data_quality_rejections"],
        )
        self.assertTrue(all(fold["oos_bars"] >= 10 for fold in result["folds"]))
        self.assertTrue(all(trade["broker_quote_verified"] is False
                            for fold in result["folds"] for trade in fold["trades"]))

    def test_missing_timeframe_fails_closed(self):
        now = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
        frames = self.fixtures(now)
        del frames["15m"]
        with self.assertRaisesRegex(ValueError, "Missing historical 15m"):
            run_aurix_replay(frames, symbol="EURUSD", as_of=now)

    def test_short_5m_history_is_rejected(self):
        now = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
        frames = self.fixtures(now)
        frames["5m"] = frames["5m"][-100:]
        with self.assertRaisesRegex(ValueError, "At least 160 confirmed 5m"):
            run_aurix_replay(frames, symbol="EURUSD", as_of=now)


if __name__ == "__main__":
    unittest.main()
