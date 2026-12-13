import unittest
from railway_app.swap_schedule import audit_swap_schedule


class SwapScheduleAuditTests(unittest.TestCase):
    def test_expected_triple_swap_days_match_for_all_supported_markets(self):
        cases = {
            "BTCUSD": "FRI",
            "XAUUSD": "WED",
            "EURUSD": "WED",
            "USDJPY": "WED",
            "GBPJPY": "WED",
        }
        for symbol, day in cases.items():
            with self.subTest(symbol=symbol):
                result = audit_swap_schedule(
                    symbol=symbol,
                    swap_multipliers=[{"day": day, "multiplier": 3}],
                )
                self.assertEqual(result["status"], "MATCH")
                self.assertTrue(result["schedule_verified"])
                self.assertFalse(result["rate_units_verified"])
                self.assertFalse(result["account_currency_cost_verified"])

    def test_mismatch_fails_closed(self):
        result = audit_swap_schedule(
            symbol="EURUSD",
            swap_multipliers=[{"day": "FRI", "multiplier": 3}],
        )
        self.assertEqual(result["status"], "MISMATCH")
        self.assertFalse(result["schedule_verified"])

    def test_missing_schedule_is_unavailable(self):
        result = audit_swap_schedule(symbol="XAUUSD", swap_multipliers=[])
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertFalse(result["schedule_verified"])

    def test_malformed_schedule_is_rejected(self):
        result = audit_swap_schedule(
            symbol="GBPJPY", swap_multipliers=[{"day": "WED"}])
        self.assertEqual(result["status"], "INVALID_API_SCHEDULE")
        self.assertFalse(result["schedule_verified"])


if __name__ == "__main__":
    unittest.main()
