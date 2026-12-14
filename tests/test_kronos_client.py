import io
import os
import urllib.error
import unittest
from unittest.mock import patch


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload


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

    def test_retries_transient_503_then_returns_research_only_forecast(self):
        from railway_app.kronos_client import request_kronos_forecast
        success = _Response(b'{"status":"FORECAST_ONLY","symbol":"BTCUSD"}')
        unavailable = urllib.error.HTTPError(
            "https://sidecar/forecast", 503, "temporarily unavailable", {}, io.BytesIO(b"")
        )
        with patch.dict(os.environ, {"KRONOS_SERVICE_URL": "https://sidecar"}), \
             patch("railway_app.kronos_client.urllib.request.urlopen",
                   side_effect=[unavailable, success]) as open_url, \
             patch("railway_app.kronos_client.time.sleep") as sleep:
            result = request_kronos_forecast("BTCUSD", [{"time": "x"}] * 60)
        self.assertEqual(result["status"], "FORECAST_ONLY")
        self.assertEqual(open_url.call_count, 2)
        sleep.assert_called_once_with(0.25)
        self.assertFalse(result["forecast_used_for_signal"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])

    def test_does_not_retry_permanent_http_error(self):
        from railway_app.kronos_client import request_kronos_forecast
        denied = urllib.error.HTTPError(
            "https://sidecar/forecast", 401, "unauthorized", {}, io.BytesIO(b"")
        )
        with patch.dict(os.environ, {"KRONOS_SERVICE_URL": "https://sidecar"}), \
             patch("railway_app.kronos_client.urllib.request.urlopen", side_effect=denied) as open_url, \
             patch("railway_app.kronos_client.time.sleep") as sleep:
            result = request_kronos_forecast("BTCUSD", [{"time": "x"}] * 60)
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertEqual(open_url.call_count, 1)
        sleep.assert_not_called()
        self.assertFalse(result["forecast_used_for_signal"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])


if __name__ == "__main__":
    unittest.main()
