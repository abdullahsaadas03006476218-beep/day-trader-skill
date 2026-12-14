import os
import unittest
from unittest.mock import patch


class KronosClientTests(unittest.TestCase):
    def test_missing_sidecar_is_fail_closed_and_does_not_claim_forecast(self):
        from railway_app.kronos_client import request_kronos_forecast
        with patch.dict(os.environ, {}, clear=True):
            result = request_kronos_forecast("BTCUSD", [{"time": "x"}] * 60)
        self.assertEqual(result["status"], "NOT_CONFIGURED")
        self.assertFalse(result["forecast_used_for_signal"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])

    def test_rejects_insufficient_history_without_network(self):
        from railway_app.kronos_client import request_kronos_forecast
        with patch.dict(os.environ, {"KRONOS_SERVICE_URL": "http://unused"}):
            result = request_kronos_forecast("BTCUSD", [])
        self.assertEqual(result["status"], "INPUT_UNAVAILABLE")
        self.assertFalse(result["forecast_used_for_signal"])

    def test_rejects_non_five_minute_interval(self):
        from railway_app.kronos_client import request_kronos_forecast
        with patch.dict(os.environ, {"KRONOS_SERVICE_URL": "http://unused"}):
            result = request_kronos_forecast("BTCUSD", [{"time": "x"}] * 60, interval="1h")
        self.assertEqual(result["status"], "INPUT_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
