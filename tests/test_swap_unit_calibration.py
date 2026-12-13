import unittest
from datetime import datetime, timezone
from railway_app.swap_unit_calibration import calibrate_swap_units


def recent():
    return datetime.now(timezone.utc).isoformat()


class SwapUnitCalibrationTests(unittest.TestCase):
    def call(self, **overrides):
        args = dict(
            symbol="EURUSD", calculator_symbol="EURUSD", swap_long="-6", swap_short="0",
            pip_value_usd="0.10",
            calculator_swap_long_usd="-0.60",
            calculator_swap_short_usd="0",
            calculator_checked_at=recent(),
        )
        args.update(overrides)
        return calibrate_swap_units(**args)

    def test_calculator_symbol_suffix_mismatch_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "exactly match"):
            self.call(calculator_symbol="EURUSDm")

    def test_pips_match(self):
        result = self.call()
        self.assertEqual(result["status"], "CALIBRATED")
        self.assertEqual(result["inferred_api_swap_unit"], "PIPS")
        self.assertTrue(result["rate_units_verified"])
        self.assertFalse(result["risk_budget_verified"])
        self.assertEqual(result["trade_execution"], "disabled")

    def test_points_match(self):
        result = self.call(calculator_swap_long_usd="-0.06")
        self.assertEqual(result["inferred_api_swap_unit"], "POINTS")

    def test_unrecognized_ratio_fails_closed(self):
        result = self.call(calculator_swap_long_usd="-0.33")
        self.assertEqual(result["status"], "UNRESOLVED")
        self.assertFalse(result["rate_units_verified"])

    def test_opposite_sign_fails_closed(self):
        result = self.call(calculator_swap_long_usd="0.60")
        self.assertEqual(result["status"], "MISMATCH")

    def test_both_zero_cannot_identify_units(self):
        result = self.call(swap_long="0", calculator_swap_long_usd="0")
        self.assertEqual(result["status"], "UNRESOLVED")

    def test_stale_reference_rejected(self):
        with self.assertRaisesRegex(ValueError, "15 minutes"):
            self.call(calculator_checked_at="2020-01-01T00:00:00+00:00")

    def test_non_finite_rejected(self):
        with self.assertRaisesRegex(ValueError, "finite"):
            self.call(swap_long="NaN")


if __name__ == "__main__":
    unittest.main()
