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
        bars = self.make_bars()
        now = datetime(2026, 12, 15, 1, 10, tzinfo=timezone.utc)
        closed = _closed_bars(bars, 60, now)
        self.assertEqual(len(closed), 70)

    def test_insufficient_bars_fails_closed(self):
        with self.assertRaises(ValueError):
            analyze_smc_ict_timeframe(self.make_bars(59))


if __name__ == "__main__":
    unittest.main()
