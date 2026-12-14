import unittest
from datetime import datetime, timedelta, timezone

from railway_app.aurix_replay import run_aurix_replay


class AurixReplayTests(unittest.TestCase):
    def fixtures(self, now, bars=200):
        result = {}
        seconds_by_frame = {"4h": 14400, "1h": 3600, "15m": 900, "5m": 300}
        for frame, seconds in seconds_by_frame.items():
            rows, close = [], 100.0
            changes = (0.20, -0.15, 0.20, -0.15, 0.10)
            for index in range(bars):
                if index:
                    close += changes[(index - 1) % len(changes)]
                stamp = now - timedelta(seconds=seconds * (bars - index))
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
        funnel = result["rejection_diagnostics"]["qualification_funnel"]
        self.assertEqual(
            funnel["valid_snapshots"],
            result["oos_bars_considered"] - result["data_quality_rejections"],
        )
        stages = [
            funnel["one_hour_direction_established"],
            funnel["four_hour_context_accepted"],
            funnel["fifteen_minute_setup_confirmed"],
            funnel["five_minute_entry_confirmed"],
            funnel["technical_quality_passed"],
        ]
        self.assertTrue(all(later <= earlier for earlier, later in zip(stages, stages[1:])))
        self.assertLessEqual(funnel["technical_quality_passed"], result["qualified_candidates"])
        self.assertTrue(all(fold["oos_bars"] >= 10 for fold in result["folds"]))
        self.assertTrue(all(trade["broker_quote_verified"] is False
                            for fold in result["folds"] for trade in fold["trades"]))

    def test_extended_history_replay_uses_indexed_closed_candle_windows(self):
        now = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
        frames = self.fixtures(now, bars=1200)
        result = run_aurix_replay(frames, symbol="EURUSD", as_of=now)
        self.assertEqual(result["status"], "AURIX_EXACT_RULE_REPLAY_COMPLETE")
        self.assertEqual(result["oos_bars_considered"], sum(
            fold["counts"]["bars_considered"] for fold in result["folds"]
        ))
        self.assertTrue(all(fold["oos_bars"] >= 10 for fold in result["folds"]))
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])

    def test_fx_weekend_session_boundaries_use_new_york_dst(self):
        from railway_app.aurix_replay import _fx_market_open
        cases = [
            ("2026-01-09T21:59:00+00:00", True),
            ("2026-01-09T22:00:00+00:00", False),
            ("2026-01-11T21:59:00+00:00", False),
            ("2026-01-11T22:00:00+00:00", True),
            ("2026-07-10T20:59:00+00:00", True),
            ("2026-07-10T21:00:00+00:00", False),
            ("2026-07-12T20:59:00+00:00", False),
            ("2026-07-12T21:00:00+00:00", True),
            ("2026-07-13T12:00:00+00:00", True),
        ]
        for stamp, expected in cases:
            with self.subTest(stamp=stamp):
                self.assertEqual(_fx_market_open(datetime.fromisoformat(stamp)), expected)

    def test_crypto_is_not_subject_to_fx_weekend_session_filter(self):
        from railway_app.aurix_replay import _is_fx_session_closed
        saturday = datetime(2026, 7, 11, 12, 0, tzinfo=timezone.utc)
        self.assertFalse(_is_fx_session_closed("BTCUSD", saturday))
        self.assertTrue(_is_fx_session_closed("EURUSD", saturday))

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
