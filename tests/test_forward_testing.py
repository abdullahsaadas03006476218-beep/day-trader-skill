import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from railway_app.forward_testing import (
    record_prediction, evaluate_predictions, report, refresh_due, refresh_failed,
    _closed_trade_diagnostics,
)


class ForwardTestingLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"FORWARD_TEST_STATE_PATH": os.path.join(self.temp.name, "state.json")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def stamp(self, minutes):
        return (datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc) + timedelta(minutes=minutes)).isoformat()

    def levels(self, side="BUY"):
        if side == "BUY":
            return {"entry_reference": 100, "stop_loss_reference": 98, "take_profit_reference": 103, "as_of": self.stamp(0)}
        return {"entry_reference": 100, "stop_loss_reference": 102, "take_profit_reference": 97, "as_of": self.stamp(0)}

    def test_records_and_deduplicates_shadow_candidate(self):
        args = dict(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                    as_of=self.stamp(0), source_provenance={"venues": ["binance", "kraken"]},
                    evidence_score=70)
        first = record_prediction(**args)
        second = record_prediction(**args)
        self.assertTrue(first["recorded"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(report()["total_predictions"], 1)
        self.assertEqual(report()["open"], 1)

    def test_stop_and_target_same_bar_assumes_stop(self):
        record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                          as_of=self.stamp(0), source_provenance={"venues": ["binance", "kraken"]})
        result = evaluate_predictions("BTCUSD", [{
            "time": self.stamp(0), "open": 100, "high": 104, "low": 97, "close": 101
        }])
        self.assertEqual(result["updated"], 1)
        state = report()
        self.assertEqual(state["closed"], 1)
        self.assertEqual(state["losses"], 1)
        self.assertEqual(state["expectancy_r"], -1.0)

    def test_target_closes_buy_prediction_at_one_point_five_r(self):
        record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                          as_of=self.stamp(0), source_provenance={"venues": ["binance", "kraken"]})
        evaluate_predictions("BTCUSD", [{
            "time": self.stamp(0), "open": 100, "high": 103, "low": 99, "close": 102
        }])
        state = report()
        self.assertEqual(state["wins"], 1)
        self.assertEqual(state["expectancy_r"], 1.5)
        self.assertEqual(state["profit_factor_r"], "infinite")

    def test_time_exit_occurs_only_after_full_horizon(self):
        record_prediction(symbol="ETHUSD", candidate_signal="SELL", levels=self.levels("SELL"),
                          as_of=self.stamp(0), source_provenance={"venues": ["binance", "kraken"]},
                          horizon_bars=2)
        first = evaluate_predictions("ETHUSD", [
            {"time": self.stamp(0), "open": 100, "high": 101, "low": 99, "close": 99.5}
        ])
        self.assertEqual(first["updated"], 0)
        second = evaluate_predictions("ETHUSD", [
            {"time": self.stamp(0), "open": 100, "high": 101, "low": 99, "close": 99.5},
            {"time": self.stamp(5), "open": 99.5, "high": 100, "low": 98, "close": 98.5},
        ])
        self.assertEqual(second["updated"], 1)
        self.assertEqual(report()["closed"], 1)

    def test_report_groups_realized_outcomes_by_evidence_score_without_calling_them_probabilities(self):
        record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                          as_of=self.stamp(0), source_provenance={"venues": ["binance", "kraken"]},
                          evidence_score=85)
        evaluate_predictions("BTCUSD", [{
            "time": self.stamp(0), "open": 100, "high": 103, "low": 99, "close": 102
        }])
        result = report()
        self.assertEqual(result["evidence_score_outcomes"]["80-100"]["closed"], 1)
        self.assertEqual(result["evidence_score_outcomes"]["80-100"]["win_rate_pct"], 100.0)
        self.assertEqual(result["evidence_score_outcomes"]["80-100"]["expectancy_r"], 1.5)
        self.assertIn("not calibrated probabilities", result["evidence_score_interpretation"])
        self.assertIsNone(result["evidence_score_outcomes"]["0-39"]["win_rate_pct"])

    def test_strategy_versions_are_separated_and_99_percent_claim_stays_unestablished(self):
        common = dict(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                      as_of=self.stamp(0), source_provenance={"venues": ["binance", "kraken"]})
        first = record_prediction(**common, strategy_version="AURIX_V1")
        second = record_prediction(**common, strategy_version="AURIX_V2")
        self.assertNotEqual(first["prediction_id"], second["prediction_id"])
        result = report()
        self.assertEqual(set(result["by_strategy_version"]), {"AURIX_V1", "AURIX_V2"})
        self.assertEqual(result["99_percent_claim_status"], "NOT_ESTABLISHED")
        self.assertEqual(result["sample_adequacy"], "INSUFFICIENT_SAMPLE")
        self.assertTrue(result["broker_cost_validation"].startswith("NOT_VALIDATED"))

    def test_risk_diagnostics_measure_chronological_drawdown_and_losing_streak(self):
        rows = [
            {"entry_time": self.stamp(0), "exit_time": self.stamp(5), "r_multiple": 1.5},
            {"entry_time": self.stamp(5), "exit_time": self.stamp(10), "r_multiple": -1.0},
            {"entry_time": self.stamp(10), "exit_time": self.stamp(15), "r_multiple": -1.5},
            {"entry_time": self.stamp(15), "exit_time": self.stamp(20), "r_multiple": 2.0},
        ]
        result = _closed_trade_diagnostics(rows)
        self.assertEqual(result["max_drawdown_r"], 2.5)
        self.assertEqual(result["longest_losing_streak"], 2)
        self.assertEqual(result["average_win_r"], 1.75)
        self.assertEqual(result["average_loss_r"], -1.25)
        self.assertEqual(result["largest_loss_r"], -1.5)

    def test_refresh_is_rate_limited(self):
        first = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
        self.assertTrue(refresh_due(first, minimum_interval_seconds=900))
        self.assertFalse(refresh_due(first + timedelta(minutes=10), minimum_interval_seconds=900))
        self.assertTrue(refresh_due(first + timedelta(minutes=16), minimum_interval_seconds=900))

    def test_total_refresh_failure_allows_bounded_retry_without_clearing_ledger(self):
        first = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)
        self.assertTrue(refresh_due(first, minimum_interval_seconds=900))
        result = refresh_failed(first + timedelta(seconds=30), retry_after_seconds=60)
        self.assertTrue(result["ledger_preserved"])
        self.assertFalse(refresh_due(first + timedelta(seconds=89), minimum_interval_seconds=900))
        self.assertTrue(refresh_due(first + timedelta(seconds=90), minimum_interval_seconds=900))

    def test_rejects_invalid_horizon_and_provenance(self):
        with self.assertRaisesRegex(ValueError, "horizon_bars"):
            record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                              as_of=self.stamp(0), source_provenance={}, horizon_bars=0)
        with self.assertRaisesRegex(ValueError, "source_provenance"):
            record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                              as_of=self.stamp(0), source_provenance=[])

    def test_evidence_score_must_be_finite_bounded_points(self):
        for invalid in (True, float("nan"), float("inf"), -1, 101, "70"):
            with self.subTest(value=invalid):
                with self.assertRaisesRegex(ValueError, "evidence_score"):
                    record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                                      as_of=self.stamp(0), source_provenance={},
                                      evidence_score=invalid)

    def test_rejects_gapped_evaluation_candles(self):
        record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                          as_of=self.stamp(0), source_provenance={})
        with self.assertRaisesRegex(ValueError, "consecutive"):
            evaluate_predictions("BTCUSD", [
                {"time": self.stamp(0), "open": 100, "high": 101, "low": 99, "close": 100},
                {"time": self.stamp(10), "open": 100, "high": 101, "low": 99, "close": 100},
            ])

    def test_does_not_shift_old_prediction_horizon_when_first_future_bar_is_missing(self):
        record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                          as_of=self.stamp(0), source_provenance={})
        result = evaluate_predictions("BTCUSD", [
            {"time": self.stamp(10), "open": 100, "high": 104, "low": 97, "close": 101},
            {"time": self.stamp(15), "open": 101, "high": 104, "low": 99, "close": 103},
        ])
        self.assertEqual(result["updated"], 0)
        self.assertEqual(report()["open"], 1)
        self.assertEqual(report()["closed"], 0)

    def test_rejects_entry_timestamp_off_five_minute_boundary(self):
        with self.assertRaisesRegex(ValueError, "5-minute candle boundary"):
            record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                              as_of="2026-12-14T00:01:00+00:00", source_provenance={})

    def test_buy_stop_gap_records_adverse_open_not_stop_price(self):
        record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                          as_of=self.stamp(0), source_provenance={})
        evaluate_predictions("BTCUSD", [
            {"time": self.stamp(0), "open": 100, "high": 101, "low": 99, "close": 100},
            {"time": self.stamp(5), "open": 97, "high": 104, "low": 96, "close": 100},
        ])
        row = report()
        self.assertEqual(row["closed"], 1)
        self.assertEqual(row["losses"], 1)
        self.assertEqual(row["expectancy_r"], -1.5)
        self.assertEqual(row["by_symbol"]["BTCUSD"]["closed"], 1)

    def test_sell_stop_gap_records_adverse_open_not_stop_price(self):
        record_prediction(symbol="ETHUSD", candidate_signal="SELL", levels=self.levels("SELL"),
                          as_of=self.stamp(0), source_provenance={})
        evaluate_predictions("ETHUSD", [
            {"time": self.stamp(0), "open": 100, "high": 101, "low": 99, "close": 100},
            {"time": self.stamp(5), "open": 103, "high": 104, "low": 96, "close": 100},
        ])
        row = report()
        self.assertEqual(row["closed"], 1)
        self.assertEqual(row["losses"], 1)
        self.assertEqual(row["expectancy_r"], -1.5)

    def test_entry_gap_beyond_target_is_invalidated_not_counted_as_a_win(self):
        record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                          as_of=self.stamp(0), source_provenance={})
        evaluate_predictions("BTCUSD", [{
            "time": self.stamp(0), "open": 104, "high": 105, "low": 103, "close": 104
        }])
        row = report()
        self.assertEqual(row["closed"], 0)
        self.assertEqual(row["invalidated"], 1)
        self.assertEqual(row["wins"], 0)

    def test_next_open_entry_price_and_r_multiple_use_actual_fill_reference(self):
        record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                          as_of=self.stamp(0), source_provenance={})
        evaluate_predictions("BTCUSD", [{
            "time": self.stamp(0), "open": 100.5, "high": 103, "low": 100, "close": 102
        }])
        row = report()
        self.assertEqual(row["closed"], 1)
        self.assertEqual(row["wins"], 1)
        self.assertEqual(row["expectancy_r"], 1.0)

    def test_rejects_naive_timestamp_and_invalid_levels(self):
        with self.assertRaises(ValueError):
            record_prediction(symbol="BTCUSD", candidate_signal="BUY", levels=self.levels(),
                              as_of="2026-12-14T00:00:00", source_provenance={})
        with self.assertRaises(ValueError):
            record_prediction(symbol="BTCUSD", candidate_signal="BUY",
                              levels={"entry_reference": 100, "stop_loss_reference": 101,
                                      "take_profit_reference": 103},
                              as_of=self.stamp(0), source_provenance={})


if __name__ == "__main__":
    unittest.main()
