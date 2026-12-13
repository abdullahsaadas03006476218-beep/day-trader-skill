import unittest

from railway_app.market_availability import classify_broker_availability


class BrokerMarketAvailabilityTests(unittest.TestCase):
    def test_enabled_is_reported_without_authorizing_trade(self):
        result = classify_broker_availability("enabled")
        self.assertEqual(result["status"], "BROKER reports ENABLED")
        self.assertTrue(result["can_be_considered_for_analysis"])
        self.assertFalse(result["session_inferred"])

    def test_disabled_is_not_assumed_to_be_a_session_schedule(self):
        result = classify_broker_availability("trading_disabled")
        self.assertEqual(result["status"], "BROKER reports DISABLED")
        self.assertFalse(result["can_be_considered_for_analysis"])
        self.assertFalse(result["session_inferred"])
        self.assertIn("next opening time are not inferred", result["note"])

    def test_missing_or_unknown_mode_fails_closed(self):
        for value in (None, "", "maintenance_pending"):
            result = classify_broker_availability(value)
            self.assertEqual(result["status"], "AVAILABILITY UNKNOWN")
            self.assertFalse(result["can_be_considered_for_analysis"])
            self.assertFalse(result["session_inferred"])


if __name__ == "__main__":
    unittest.main()
