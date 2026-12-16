import json
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
from urllib.request import urlopen
from urllib.error import HTTPError
from unittest.mock import patch

from railway_app.server import Handler, _public_crypto_provider_label


class SignalQualityRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = "http://127.0.0.1:%s" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def test_public_provider_label_exposes_hourly_4h_fallback(self):
        native = _public_crypto_provider_label({"data_quality": "PASS"})
        fallback = _public_crypto_provider_label({
            "data_quality": "PASS",
            "fallback_method": "four_consecutive_closed_cross_venue_1h_bars",
        })
        self.assertIn("public spot reference", native)
        self.assertIn("4h aggregated from four consecutive closed cross-venue 1h bars", fallback)
        self.assertIn("native 4h failed quality gate", fallback)

    def aligned_analysis(self):
        stamp = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        frames = {key: {"bias": "bullish", "as_of": stamp, "close": 110,
                        "ema20": 108, "ema50": 105, "rsi14": 60, "atr14": 1.5}
                   for key in ("4h", "1h", "15m", "5m")}
        return {"as_of": datetime.now(timezone.utc).isoformat(), "timeframes": frames,
                "timeframe_errors": {},
                "alignment": {"complete": True, "direction": "bullish", "all_four_aligned": True},
                "risk_gate": {"status": "NO TRADE"}}

    def test_route_returns_public_levels_and_never_touches_exness(self):
        url = self.base_url + "/signal-quality?symbol=BTCUSD"
        with patch("railway_app.server.fetch_crypto_history", return_value={"data_quality": "PASS", "candles": [], "source_count": 3}), patch(
            "railway_app.server.multi_timeframe_analysis", return_value=self.aligned_analysis()), patch(
            "railway_app.server.ExnessReadOnlyClient.from_env",
            side_effect=AssertionError("Exness must not be accessed"),
        ), patch("railway_app.server.read_market_snapshot",
                 side_effect=AssertionError("Exness snapshot must not be read")):
            result = json.loads(urlopen(url, timeout=3).read().decode())
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["candidate_signal"], "WAIT")
        self.assertEqual(result["candidate_direction"], "BULLISH")
        self.assertEqual(result["reference_levels"]["entry_reference"], 110.0)
        self.assertEqual(result["reference_levels"]["stop_loss_reference"], 107.75)
        self.assertEqual(result["reference_levels"]["take_profit_reference"], 113.375)
        self.assertEqual(result["broker_verification"]["source"], "NOT_ACCESSED_BY_DESIGN")
        self.assertFalse(result["broker_verification"]["quote_verified"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])

    def test_missing_public_data_returns_wait_without_broker_access(self):
        url = self.base_url + "/signal-quality?symbol=BTCUSD"
        with patch("railway_app.server.fetch_crypto_history",
                   side_effect=RuntimeError("public feed unavailable")), patch(
            "railway_app.server.ExnessReadOnlyClient.from_env",
            side_effect=AssertionError("Exness must not be accessed"),
        ):
            result = json.loads(urlopen(url, timeout=3).read().decode())
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["quality_status"], "INCOMPLETE_TIMEFRAMES")
        self.assertTrue(result["timeframe_errors"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])

    
    def test_status_lists_all_six_core_markets_and_public_only_route(self):
        result = json.loads(urlopen(self.base_url + "/status", timeout=3).read().decode())
        adapters = result["market_adapters"]
        for symbol in ("XAUUSDT", "XAUUSD", "BTCUSD", "EURUSD", "GBPUSD", "USDJPY"):
            self.assertIn(symbol, adapters)
        self.assertIn("public-only", result["analysis_endpoints"]["/signal-quality"])
        self.assertEqual(result["trade_execution"], "disabled")


if __name__ == "__main__":
    unittest.main()
