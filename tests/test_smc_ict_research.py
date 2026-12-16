import unittest
from datetime import datetime, timezone

from railway_app.smc_ict_research import analyze_smc_ict_timeframe, _closed_bars


class SmcIctResearchTests(unittest.TestCase):
    def make_bars(self, count=70):
        bars = []
        for i in range(count):
            close = 100 + (i % 7) * 0.1
            bars.append({"time": "2026-12-16T00:00:%02d+00:00" % (i % 60),
                         "open": close, "high": close + 0.5,
                         "low": close - 0.5, "close": close})
        # Replace timestamps with strictly increasing minutes.
        from datetime import timedelta
        start = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
        for i, bar in enumerate(bars):
            bar["time"] = (start + timedelta(minutes=i)).isoformat()
        return bars

    def test_structure_report_contains_smc_ict_fields(self):
        report = analyze_smc_ict_timeframe(self.make_bars())
        self.assertIn("break_of_structure", report)
        self.assertIn("liquidity_sweep", report)
        self.assertIn("fair_value_gap", report)
        self.assertIn("order_block", report)
        self.assertIn("ote_zone", report)
        self.assertEqual(report["confirmed_closed_bars"], 70)

    def test_unclosed_candle_is_excluded(self):
        bars = self.make_bars(71)
        now = datetime(2026, 12, 15, 1, 10, tzinfo=timezone.utc)
        closed = _closed_bars(bars, 60, now)
        self.assertEqual(len(closed), 70)
        self.assertEqual(closed[-1]["time"], "2026-12-15T01:09:00+00:00")

    def test_stale_candle_window_is_rejected(self):
        bars = self.make_bars(70)
        now = datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc)
        with self.assertRaisesRegex(ValueError, "stale"):
            _closed_bars(bars, 60, now)

    def test_full_research_is_wait_only_and_requires_closed_bars(self):
        from datetime import timedelta
        from railway_app.smc_ict_research import run_smc_ict_research
        now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        intervals = {"4h": 14400, "1h": 3600, "15m": 900, "5m": 300}
        def loader(symbol, interval):
            seconds = intervals[interval]
            rows = []
            start = now - timedelta(seconds=seconds * 60)
            for i in range(60):
                stamp = start + timedelta(seconds=seconds * i)
                base = 2000 + (i % 9) * 0.2
                rows.append({"time": stamp.isoformat(), "open": base,
                             "high": base + 0.5, "low": base - 0.5,
                             "close": base + (0.1 if i % 2 else -0.1)})
            return rows, "test fixture"
        result = run_smc_ict_research("BTCUSD", now=now, candle_loader=loader)
        self.assertEqual(result["decision"], "WAIT")
        self.assertEqual(result["execution"], "DISABLED")
        self.assertFalse(result["orders_placed"])
        self.assertEqual(set(result["timeframe_structure"]), {"4h", "1h", "15m", "5m"})

    def test_insufficient_bars_fails_closed(self):
        with self.assertRaises(ValueError):
            analyze_smc_ict_timeframe(self.make_bars(59))


if __name__ == "__main__":
    unittest.main()
