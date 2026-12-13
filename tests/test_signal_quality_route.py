import json
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
from urllib.request import urlopen
from unittest.mock import patch

from railway_app.exness_market_data import ExnessMarketDataError
from railway_app.server import Handler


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

    def aligned_analysis(self):
        stamp = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        frames = {
            key: {
                "bias": "bullish", "as_of": stamp, "close": 110,
                "ema20": 108, "ema50": 105, "rsi14": 60, "atr14": 1.5,
            }
            for key in ("4h", "1h", "15m", "5m")
        }
        return {
            "as_of": datetime.now(timezone.utc).isoformat(),
            "timeframes": frames,
            "timeframe_errors": {},
            "alignment": {"complete": True, "direction": "bullish", "all_four_aligned": True},
            "risk_gate": {"status": "NO TRADE"},
        }

    def test_route_fetches_broker_snapshot_but_still_never_promotes_candidate_to_trade(self):
        snapshot = {
            "broker_quote_verified": True, "fresh": True,
            "contract_spec_verified": True, "bid": 100.0, "ask": 100.2,
            "spread": 0.2, "timestamp": datetime.now(timezone.utc).isoformat(),
            "age_seconds": 0.2, "source": "Exness account ticks WebSocket",
            "instrument_conditions": {
                "fees_verified": True, "swap_costs_verified": False,
                "slippage_costs_verified": False, "risk_budget_verified": False,
            },
        }
        url = self.base_url + "/signal-quality?symbol=BTCUSD"
        with patch("railway_app.server.multi_timeframe_analysis", return_value=self.aligned_analysis()), patch(
            "railway_app.server.ExnessReadOnlyClient.from_env", return_value=object()
        ), patch("railway_app.server.read_market_snapshot", return_value=snapshot) as read_snapshot:
            result = json.loads(urlopen(url, timeout=3).read().decode())

        read_snapshot.assert_called_once()
        self.assertTrue(result["broker_verification"]["quote_verified"])
        self.assertTrue(result["broker_verification"]["contract_spec_verified"])
        self.assertFalse(result["broker_verification"]["swap_costs_verified"])
        self.assertFalse(result["broker_verification"]["slippage_costs_verified"])
        self.assertEqual(result["candidate_direction"], "BULLISH")
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])

    def test_missing_exness_snapshot_fails_closed_with_wait(self):
        url = self.base_url + "/signal-quality?symbol=BTCUSD"
        with patch("railway_app.server.multi_timeframe_analysis", return_value=self.aligned_analysis()), patch(
            "railway_app.server.ExnessReadOnlyClient.from_env", return_value=object()
        ), patch(
            "railway_app.server.read_market_snapshot",
            side_effect=ExnessMarketDataError("unavailable"),
        ):
            result = json.loads(urlopen(url, timeout=3).read().decode())

        self.assertEqual(result["signal"], "WAIT")
        self.assertFalse(result["broker_verification"]["quote_verified"])
        self.assertFalse(result["broker_verification"]["contract_spec_verified"])
        self.assertIsNotNone(result["broker_verification"]["error"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])


if __name__ == "__main__":
    unittest.main()
