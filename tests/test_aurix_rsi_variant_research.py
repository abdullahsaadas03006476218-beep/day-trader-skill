import unittest
from datetime import datetime, timedelta, timezone

from railway_app.aurix_replay import _has_irregular_gap
from railway_app.aurix_rsi_variant_research import (
    VARIANTS, _pullback_bearish, _risk_distance_is_valid, _wilder_rsi, run_aurix_rsi_variant_research,
)


class AurixRsiVariantResearchTests(unittest.TestCase):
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
                    "time": stamp.isoformat(), "open": close - 0.01,
                    "high": close + 0.08, "low": close - 0.08, "close": close,
                })
            result[frame] = rows
        return result

    def test_crypto_gap_check_only_rejects_gaps_inside_indicator_window(self):
        prefix = [0] * 100
        prefix[10:] = [1] * 90  # One old gap, outside the latest 60 candles.
        self.assertFalse(_has_irregular_gap(prefix, 100, 60))
        prefix[55:] = [2] * 45  # A newer gap falls inside the latest 60 candles.
        self.assertTrue(_has_irregular_gap(prefix, 100, 60))

    def test_risk_distance_guard_rejects_near_zero_stop(self):
        self.assertFalse(_risk_distance_is_valid(1.08672035, 1.08672))
        self.assertTrue(_risk_distance_is_valid(1.08672035, 1.0865))

    def test_wilder_rsi_handles_up_and_flat_series(self):
        self.assertEqual(_wilder_rsi([float(i) for i in range(20)]), 100.0)
        self.assertEqual(_wilder_rsi([100.0] * 20), 50.0)

    def test_pullback_definition_requires_all_four_stages(self):
        snap = {
            "1h": {"close": 95, "ema20": 96, "ema50": 98, "rsi14": 45},
            "4h": {"close": 97, "ema20": 97, "ema50": 99, "rsi14": 48},
            "15m": {"close": 98, "ema20": 98.5, "ema50": 99, "rsi14": 50},
            "5m": {"close": 96, "ema20": 97, "ema50": 98, "rsi14": 45},
        }
        rows15 = []
        for i in range(21):
            close = 98.5 if i < 20 else 98.0
            rows15.append({"close": close, "high": 100.0 if i == 20 else close + .1})
        rows5 = [{"low": 97.0, "close": 97.5}, {"low": 95.0, "close": 96.0}]
        passed, reason = _pullback_bearish(snap, {"15m": rows15, "5m": rows5})
        self.assertTrue(passed, reason)

    def test_variants_share_oos_boundaries_and_never_change_production(self):
        now = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
        result = run_aurix_rsi_variant_research(
            self.fixtures(now), symbol="EURUSD", as_of=now, folds=4
        )
        self.assertEqual(result["status"], "AURIX_RSI_VARIANT_RESEARCH_COMPLETE")
        self.assertEqual(set(result["variants"]), set(VARIANTS))
        self.assertFalse(result["production_rules_changed"])
        self.assertEqual(result["production_strategy_version"], "AURIX_MTF_CANDIDATE_V1")
        self.assertTrue(result["research_only"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])
        boundaries = result["comparison_controls"]["fold_boundaries"]
        for variant in VARIANTS:
            self.assertEqual(
                result["variants"][variant]["folds"][0]["oos_start"],
                boundaries[0]["oos_start"],
            )
            self.assertEqual(
                [f["oos_start"] for f in result["variants"][variant]["folds"]],
                [f["oos_start"] for f in result["variants"]["CUTLER_BASELINE"]["folds"]],
            )
            self.assertIn("0.1", result["variants"][variant]["aggregate_cost_sensitivity"])

    def test_indexed_research_handles_extended_history(self):
        now = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
        result = run_aurix_rsi_variant_research(
            self.fixtures(now, bars=1200), symbol="EURUSD", as_of=now, folds=4
        )
        self.assertEqual(result["status"], "AURIX_RSI_VARIANT_RESEARCH_COMPLETE")
        for variant in VARIANTS:
            self.assertEqual(len(result["variants"][variant]["folds"]), 4)
            self.assertEqual(
                result["variants"][variant]["folds"][0]["oos_bars"],
                result["comparison_controls"]["fold_boundaries"][0]["oos_bars"],
            )
    def test_bad_fold_parameters_rejected(self):
        now = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
        with self.assertRaisesRegex(ValueError, "folds"):
            run_aurix_rsi_variant_research(
                self.fixtures(now), symbol="EURUSD", as_of=now, folds=1
            )


if __name__ == "__main__":
    unittest.main()
