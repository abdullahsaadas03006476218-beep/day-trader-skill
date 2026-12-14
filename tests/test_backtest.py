import unittest
from datetime import datetime, timedelta, timezone

from railway_app.backtest import run_backtest


class BacktestTests(unittest.TestCase):
    def candles(self, count=240):
        rows = []
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for i in range(count):
            # Alternating trends create both directional and neutral conditions.
            phase = (i // 35) % 2
            drift = 0.8 if phase == 0 else -0.8
            close = 100 + (i % 35) * drift
            rows.append({"time": (start + timedelta(minutes=15*i)).isoformat(),
                         "open": close, "high": close + 1,
                         "low": close - 1, "close": close})
        return rows

    def params(self):
        return dict(symbol="BTCUSD", interval="15m", lots=0.01, contract_size=1,
                    spread_cost_usd=0.001, commission_cost_usd=0.001,
                    slippage_reserve_usd=0.001, financing_reserve_usd=0.0)

    def test_returns_separate_train_and_holdout_metrics(self):
        result = run_backtest(self.candles(), **self.params())
        self.assertIn("train", result)
        self.assertIn("out_of_sample", result)
        self.assertEqual(result["split"]["method"], "chronological_no_shuffle")
        self.assertFalse(result["execution"]["orders_placed"])
        self.assertEqual(result["research_status"], "RESEARCH_ONLY")
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertFalse(result["broker_quote_verified"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertLessEqual(result["assumptions"]["max_planned_loss_usd"], 0.50)
        for segment in ("train", "out_of_sample"):
            diagnostic = result["signal_diagnostics"][segment]
            self.assertEqual(diagnostic["executed_trades"], result[segment]["trades"])
            self.assertEqual(diagnostic["eligible_entries"], diagnostic["executed_trades"])
            self.assertEqual(
                diagnostic["buy_signals"] + diagnostic["sell_signals"],
                diagnostic["invalid_atr_signals"] + diagnostic["risk_limit_rejections"]
                + diagnostic["eligible_entries"]
            )
            self.assertEqual(
                diagnostic["bars_evaluated"],
                diagnostic["no_signal_bars"] + diagnostic["buy_signals"]
                + diagnostic["sell_signals"]
            )

    def test_stop_gap_reports_realized_loss_beyond_planned_risk_cap(self):
        rows = []
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for i in range(240):
            close = 100.0 + i * 0.1
            rows.append({"time": (start + timedelta(minutes=15*i)).isoformat(),
                         "open": close, "high": close + 0.2,
                         "low": close - 0.2, "close": close})
        # A completed bullish signal enters on the next bar; a later opening
        # gap through the stop produces a realized loss above the $0.50 cap.
        rows[52] = dict(rows[52], open=90.0, high=91.0, low=89.0, close=90.0)
        result = run_backtest(
            rows, **dict(self.params(), lots=0.1, contract_size=1.0),
            stop_atr=1.5, target_r=2.0, max_hold_bars=3,
        )
        trades = result["trades"]["train"] + result["trades"]["out_of_sample"]
        breached = [trade for trade in trades if trade["risk_cap_breached"]]
        self.assertTrue(breached)
        self.assertGreater(breached[0]["realized_loss_usd"], 0.50)
        self.assertTrue(any(
            segment["realized_risk_cap_breaches"] > 0
            for segment in (result["signal_diagnostics"]["train"],
                            result["signal_diagnostics"]["out_of_sample"])
        ))
        self.assertIn("Planned-loss eligibility cap only",
                      result["assumptions"]["risk_cap_semantics"])

    def test_win_rate_interval_is_reported_with_small_sample_warning(self):
        result = run_backtest(self.candles(), **self.params())
        for segment in ("train", "out_of_sample"):
            stats = result[segment]
            interval = stats["win_rate_95_ci_pct"]
            self.assertIsNotNone(interval)
            self.assertLessEqual(interval["lower_pct"], stats["win_rate_pct"])
            self.assertGreaterEqual(interval["upper_pct"], stats["win_rate_pct"])
            self.assertEqual(interval["method"], "95% Wilson score interval")
            self.assertIn("serial dependence", interval["assumption"])
            if stats["trades"] < 30:
                self.assertIsNotNone(stats["sample_size_warning"])

    def test_signal_diagnostics_explain_zero_trade_segments(self):
        result = run_backtest(self.candles(), **self.params())
        for segment in ("train", "out_of_sample"):
            diagnostic = result["signal_diagnostics"][segment]
            self.assertIn("bars_evaluated", diagnostic)
            self.assertIn("no_signal_bars", diagnostic)
            self.assertIn("buy_signals", diagnostic)
            self.assertIn("sell_signals", diagnostic)
            self.assertIn("risk_limit_rejections", diagnostic)
            rejection_risk = diagnostic["risk_rejection_planned_loss_usd"]
            self.assertEqual(rejection_risk["rejections"], diagnostic["risk_limit_rejections"])
            if rejection_risk["rejections"]:
                self.assertGreater(rejection_risk["minimum"], 0.50)
                self.assertGreaterEqual(rejection_risk["maximum"], rejection_risk["minimum"])
            self.assertIn("eligible_entries", diagnostic)
            self.assertEqual(diagnostic["executed_trades"], result[segment]["trades"])

    def test_simulated_positions_do_not_overlap(self):
        result = run_backtest(self.candles(), **self.params())
        for segment in ("train", "out_of_sample"):
            trades = result["trades"][segment]
            for previous, following in zip(trades, trades[1:]):
                self.assertLessEqual(previous["exit_time"], following["entry_time"])

    def test_hard_cap_clamps_user_value(self):
        result = run_backtest(self.candles(), **dict(self.params(), max_loss_usd=50))
        self.assertEqual(result["assumptions"]["max_planned_loss_usd"], 0.50)

    def test_costs_must_be_explicit(self):
        params = self.params()
        del params["spread_cost_usd"]
        with self.assertRaises(TypeError):
            run_backtest(self.candles(), **params)

    def test_crypto_backtest_rejects_missing_interval(self):
        rows = self.candles()
        rows.pop(100)
        with self.assertRaisesRegex(ValueError, "consecutive"):
            run_backtest(rows, **self.params())

    def test_crypto_backtest_rejects_interval_mismatch(self):
        with self.assertRaisesRegex(ValueError, "supported fixed interval"):
            run_backtest(self.candles(), **dict(self.params(), interval="2h"))

    def test_non_crypto_backtest_does_not_assume_continuous_sessions(self):
        rows = self.candles()
        for index in range(120, len(rows)):
            rows[index]["time"] = (datetime.fromisoformat(rows[index]["time"]) +
                                   timedelta(hours=48)).isoformat()
        result = run_backtest(rows, **dict(self.params(), symbol="EURUSD"))
        self.assertEqual(result["symbol"], "EURUSD")

    def test_unsorted_candles_rejected(self):
        rows = self.candles()
        rows[10], rows[11] = rows[11], rows[10]
        with self.assertRaisesRegex(ValueError, "chronological"):
            run_backtest(rows, **self.params())

    def test_eurusd_and_ethusd_supported_and_jpy_pairs_require_conversion(self):
        result = run_backtest(self.candles(), **dict(self.params(), symbol="EURUSD"))
        self.assertEqual(result["symbol"], "EURUSD")
        eth = run_backtest(self.candles(), **dict(self.params(), symbol="ETHUSD"))
        self.assertEqual(eth["symbol"], "ETHUSD")


    def test_jpy_backtest_requires_timestamp_matched_conversion_quotes(self):
        params = dict(self.params(), symbol="USDJPY")
        with self.assertRaisesRegex(ValueError, "timestamp-matched historical USDJPY"):
            run_backtest(self.candles(), **params)

    def test_jpy_backtest_converts_pnl_using_exit_timestamp_and_conservative_side(self):
        rows = self.candles()
        quotes = [{"time": row["time"], "bid": 150.0, "ask": 150.2, "bid_low": 149.0, "ask_high": 151.0} for row in rows]
        result = run_backtest(
            rows, **dict(self.params(), symbol="USDJPY"),
            historical_usdjpy_quotes=quotes)
        self.assertEqual(result["pnl_currency"], "JPY")
        self.assertTrue(result["historical_conversion"]["required"])
        for segment in ("train", "out_of_sample"):
            for trade in result["trades"][segment]:
                self.assertAlmostEqual(
                    trade["gross_pnl_usd"],
                    trade["gross_pnl_quote"] / trade["pnl_conversion_rate"], places=5)
                expected_side = "ask" if trade["gross_pnl_quote"] >= 0 else "bid"
                self.assertEqual(trade["pnl_conversion_side"], expected_side)
                self.assertLessEqual(trade["planned_loss_usd"], 0.50)


    def test_jpy_planned_risk_uses_entry_quote_not_future_conversion_low(self):
        rows = self.candles()
        quotes = [{"time": row["time"], "bid": 150.0, "ask": 150.2,
                   "bid_low": 100.0, "ask_high": 151.0} for row in rows]
        result = run_backtest(
            rows, **dict(self.params(), symbol="USDJPY"),
            historical_usdjpy_quotes=quotes)
        quote_by_time = {quote["time"]: quote for quote in quotes}
        trades = result["trades"]["train"] + result["trades"]["out_of_sample"]
        self.assertTrue(trades)
        for trade in trades:
            entry_bid = quote_by_time[trade["entry_time"]]["bid"]
            expected = trade["price_risk_quote"] / entry_bid + trade["costs_usd"]
            self.assertAlmostEqual(trade["planned_loss_usd"], expected, places=6)
            self.assertEqual(trade["planned_risk_conversion_rate"], entry_bid)

    def test_jpy_intrabar_conversion_uses_conservative_candle_extremes(self):
        rows = self.candles()
        quotes = [{"time": row["time"], "bid": 150.0, "ask": 150.2,
                   "bid_low": 149.0, "ask_high": 151.0} for row in rows]
        result = run_backtest(
            rows, **dict(self.params(), symbol="USDJPY"),
            historical_usdjpy_quotes=quotes)
        for segment in ("train", "out_of_sample"):
            for trade in result["trades"][segment]:
                if trade["gross_pnl_quote"] >= 0:
                    self.assertEqual(trade["pnl_conversion_rate"], 151.0)
                    self.assertEqual(trade["pnl_conversion_side"], "ask")
                else:
                    self.assertEqual(trade["pnl_conversion_rate"], 149.0)
                    self.assertEqual(trade["pnl_conversion_side"], "bid")

    def test_jpy_conversion_quote_timestamps_normalize_equivalent_offsets(self):
        rows = self.candles()
        quotes = [{"time": row["time"], "bid": 150.0, "ask": 150.2,
                   "bid_low": 149.0, "ask_high": 151.0} for row in rows]
        quotes[0]["time"] = "2026-01-01T01:00:00+01:00"
        result = run_backtest(rows, **dict(self.params(), symbol="USDJPY"),
                              historical_usdjpy_quotes=quotes)
        self.assertEqual(result["data_candles"], len(rows) - 1)

    def test_jpy_conversion_quotes_reject_timezone_naive_timestamps(self):
        rows = self.candles()
        quotes = [{"time": row["time"], "bid": 150.0, "ask": 150.2} for row in rows]
        quotes[5]["time"] = "2026-01-01T01:15:00"
        with self.assertRaisesRegex(ValueError, "explicit timezone"):
            run_backtest(rows, **dict(self.params(), symbol="USDJPY"),
                         historical_usdjpy_quotes=quotes)

    def test_jpy_backtest_rejects_missing_or_misaligned_conversion_quotes(self):
        rows = self.candles()
        quotes = [{"time": row["time"], "bid": 150.0, "ask": 150.2, "bid_low": 149.0, "ask_high": 151.0} for row in rows]
        quotes[10]["time"] = (datetime.fromisoformat(quotes[10]["time"]) +
                              timedelta(minutes=1)).isoformat()
        with self.assertRaisesRegex(ValueError, "exactly match"):
            run_backtest(rows, **dict(self.params(), symbol="GBPJPY"),
                         historical_usdjpy_quotes=quotes)

    def test_jpy_backtest_rejects_invalid_conversion_spread(self):
        rows = self.candles()
        quotes = [{"time": row["time"], "bid": 150.2, "ask": 150.0, "bid_low": 150.2, "ask_high": 150.0} for row in rows]
        with self.assertRaisesRegex(ValueError, "non-crossed"):
            run_backtest(rows, **dict(self.params(), symbol="GBPJPY"),
                         historical_usdjpy_quotes=quotes)

    def test_two_sided_backtest_uses_ask_for_buy_entry_and_bid_for_exit(self):
        rows = self.candles()
        quotes = []
        for row in rows:
            quotes.append({"time": row["time"],
                           "bid": {k: row[k] - 0.05 for k in ("open","high","low","close")},
                           "ask": {k: row[k] + 0.05 for k in ("open","high","low","close")}})
        result = run_backtest(rows, **self.params(), bid_ask_candles=quotes)
        for segment in ("train", "out_of_sample"):
            for trade in result["trades"][segment]:
                entry_i = next(i for i, row in enumerate(rows) if row["time"] == trade["entry_time"])
                if trade["side"] == "BUY":
                    self.assertAlmostEqual(trade["entry"], quotes[entry_i]["ask"]["open"])
                else:
                    self.assertAlmostEqual(trade["entry"], quotes[entry_i]["bid"]["open"])
        self.assertIn("BUY enters ask/exits bid", result["assumptions"]["fill_prices"])

    def test_two_sided_backtest_normalizes_equivalent_timezone_offsets(self):
        rows = self.candles()
        quotes = [{"time": row["time"],
                   "bid": {k: row[k] - .01 for k in ("open","high","low","close")},
                   "ask": {k: row[k] + .01 for k in ("open","high","low","close")}}
                  for row in rows]
        quotes[0]["time"] = "2026-01-01T01:00:00+01:00"
        result = run_backtest(rows, **self.params(), bid_ask_candles=quotes)
        self.assertEqual(result["data_candles"], len(rows) - 1)

    def test_two_sided_backtest_rejects_timezone_naive_timestamps(self):
        rows = self.candles()
        quotes = [{"time": row["time"],
                   "bid": {k: row[k] - .01 for k in ("open","high","low","close")},
                   "ask": {k: row[k] + .01 for k in ("open","high","low","close")}}
                  for row in rows]
        quotes[0]["time"] = "2026-01-01T00:00:00"
        with self.assertRaisesRegex(ValueError, "explicit timezone"):
            run_backtest(rows, **self.params(), bid_ask_candles=quotes)

    def test_two_sided_backtest_rejects_misaligned_or_crossed_candles(self):
        rows = self.candles()
        quotes = [{"time": row["time"],
                   "bid": {k: row[k] - .01 for k in ("open","high","low","close")},
                   "ask": {k: row[k] + .01 for k in ("open","high","low","close")}}
                  for row in rows]
        broken = [dict(x) for x in quotes]
        broken[5] = dict(broken[5], time="2026-01-02T00:00:00+00:00")
        with self.assertRaisesRegex(ValueError, "timestamps"):
            run_backtest(rows, **self.params(), bid_ask_candles=broken)
        crossed = [dict(x) for x in quotes]
        crossed[6] = dict(crossed[6], ask={k: crossed[6]["bid"][k] - .01 for k in ("open","high","low","close")})
        with self.assertRaisesRegex(ValueError, "crossed"):
            run_backtest(rows, **self.params(), bid_ask_candles=crossed)

    def test_minimum_volume_feasibility_reports_risk_at_broker_minimum(self):
        result = run_backtest(
            self.candles(),
            **self.params(),
            min_lots=0.01,
            stop_atr=100.0,
        )
        for segment in ("train", "out_of_sample"):
            diagnostic = result["signal_diagnostics"][segment]
            feasibility = diagnostic["minimum_volume_feasibility"]
            self.assertEqual(feasibility["status"], "MIN_VOLUME_EXCEEDS_RISK_BUDGET")
            self.assertEqual(feasibility["broker_minimum_lots"], 0.01)
            self.assertEqual(
                feasibility["signals_checked"],
                diagnostic["buy_signals"] + diagnostic["sell_signals"],
            )
            self.assertEqual(
                feasibility["feasible_signals"] + feasibility["infeasible_signals"],
                feasibility["signals_checked"],
            )
            self.assertGreater(feasibility["infeasible_signals"], 0)
            self.assertGreater(feasibility["minimum_planned_loss_usd"], 0.50)

    def test_research_mode_measures_hypothetical_trades_without_changing_live_risk_gate(self):
        normal = run_backtest(self.candles(), **self.params(), stop_atr=100.0)
        research = run_backtest(self.candles(), **self.params(), stop_atr=100.0,
                                research_only_ignore_risk_limit=True)
        self.assertTrue(research["research_simulation_only"])
        self.assertFalse(research["risk_limit_applied_to_simulated_entries"])
        self.assertTrue(normal["risk_limit_applied_to_simulated_entries"])
        self.assertEqual(normal["decision"], "NO TRADE")
        self.assertEqual(research["decision"], "NO TRADE")
        self.assertFalse(research["execution"]["orders_placed"])
        for segment in ("train", "out_of_sample"):
            diag = research["signal_diagnostics"][segment]
            self.assertGreater(diag["risk_limit_bypassed_for_research"], 0)
            self.assertGreater(diag["executed_trades"], 0)
            self.assertGreater(research["trades"][segment][0]["planned_loss_usd"], 0.50)

    def test_minimum_volume_rejects_user_lot_below_broker_minimum(self):
        with self.assertRaisesRegex(ValueError, "below the broker's verified minimum"):
            run_backtest(
                self.candles(),
                **dict(self.params(), lots=0.005),
                min_lots=0.01,
            )

    def test_invalid_ohlc_rejected(self):
        rows = self.candles()
        rows[5]["high"] = 1
        with self.assertRaisesRegex(ValueError, "Invalid OHLC"):
            run_backtest(rows, **self.params())

    def test_non_finite_ohlc_prices_are_rejected(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            rows = self.candles()
            rows[5]["close"] = bad
            with self.subTest(value=bad):
                with self.assertRaisesRegex(ValueError, "finite and positive"):
                    run_backtest(rows, **self.params())

    def test_timezone_naive_candle_timestamps_are_rejected(self):
        rows = self.candles()
        rows[5]["time"] = "2026-01-01T01:15:00"
        with self.assertRaisesRegex(ValueError, "explicit timezone"):
            run_backtest(rows, **self.params())

    def test_equivalent_timezone_offsets_normalize_to_utc(self):
        rows = self.candles()
        rows[0]["time"] = "2026-01-01T01:00:00+01:00"
        result = run_backtest(rows, **self.params())
        self.assertEqual(result["data_candles"], len(rows) - 1)


if __name__ == "__main__":
    unittest.main()
