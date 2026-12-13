import json
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import HTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

from railway_app.server import Handler


class ExnessBacktestRouteDiagnosticsTests(unittest.TestCase):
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

    def test_insufficient_exness_history_reports_actual_count_and_range(self):
        start = datetime.now(timezone.utc) - timedelta(days=30)
        candles = []
        for index in range(83):
            stamp = (start + timedelta(hours=index)).isoformat()
            candles.append({
                "time": stamp,
                "bid": {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5},
                "ask": {"open": 100.1, "high": 101.1, "low": 99.1, "close": 100.6},
            })
        market = {
            "candles": candles,
            "count": len(candles),
            "complete_request": True,
        }
        url = (self.base_url + "/backtest?source=exness&symbol=BTCUSD&interval=1h"
               "&days=30&lots=0.01&contract_size=1&commission_cost_usd=0"
               "&slippage_reserve_usd=0&financing_reserve_usd=0")
        with patch("railway_app.server.ExnessReadOnlyClient.from_env", return_value=object()), patch(
            "railway_app.server.read_instrument_conditions", return_value={
                "contract_spec_verified": True,
                "values": {"volume_min": "0.01", "contract_size": "1"},
            }
        ), patch("railway_app.server.read_historical_candles", return_value=market), patch(
            "railway_app.server.run_backtest"
        ) as run_backtest:
            with self.assertRaises(HTTPError) as caught:
                urlopen(url, timeout=3)
        self.assertEqual(caught.exception.code, 400)
        result = json.loads(caught.exception.read().decode())
        self.assertEqual(result["status"], "INSUFFICIENT_HISTORICAL_CANDLES")
        self.assertEqual(result["source_candles"], 83)
        self.assertEqual(result["required_candles"], 160)
        self.assertEqual(result["shortfall"], 77)
        self.assertEqual(result["requested_days"], 30)
        self.assertEqual(result["source_timeframe"], "H1")
        self.assertEqual(result["oldest_candle_time"], candles[0]["time"])
        self.assertEqual(result["latest_candle_time"], candles[-1]["time"])
        self.assertTrue(result["complete_request"])
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])
        run_backtest.assert_not_called()


    def test_multi_market_risk_report_assesses_all_five_instruments(self):
        candles = []
        start = datetime.now(timezone.utc) - timedelta(days=8)
        for index in range(170):
            stamp = (start + timedelta(hours=index)).isoformat()
            candles.append({
                "time":stamp,
                "bid":{"open":100.0,"high":101.0,"low":99.0,"close":100.5},
                "ask":{"open":100.1,"high":101.1,"low":99.1,"close":100.6},
            })
        market = {"candles":candles,"count":len(candles),"complete_request":True}
        symbols = ("BTCUSD","XAUUSD","EURUSD","USDJPY","GBPJPY")

        def conditions(_client, symbol):
            contract = 1 if symbol == "BTCUSD" else 100 if symbol == "XAUUSD" else 100000
            return {
                "contract_spec_verified":True,
                "fees_verified":True,
                "swap_costs_verified":False,
                "slippage_costs_verified":False,
                "risk_budget_verified":False,
                "values":{
                    "volume_min":"0.01",
                    "contract_size":str(contract),
                    "trade_mode":"enabled",
                },
            }

        def backtest(*args, **kwargs):
            feasibility = {
                "status":"MIN_VOLUME_EXCEEDS_RISK_BUDGET",
                "broker_minimum_lots":kwargs["min_lots"],
                "signals_checked":2,
                "minimum_planned_loss_usd":1.0,
                "maximum_planned_loss_usd":2.0,
                "average_planned_loss_usd":1.5,
                "feasible_signals":0,
                "infeasible_signals":2,
                "risk_cap_usd":0.5,
            }
            return {"signal_diagnostics":{
                "train":{"minimum_volume_feasibility":feasibility},
                "out_of_sample":{"minimum_volume_feasibility":feasibility},
            }}

        url = self.base_url + "/multi-market-risk-report?interval=1h&days=7"
        with patch("railway_app.server.ExnessReadOnlyClient.from_env", return_value=object()), patch(
            "railway_app.server.read_instrument_conditions", side_effect=conditions
        ), patch("railway_app.server.read_historical_candles", return_value=market), patch(
            "railway_app.server.run_backtest", side_effect=backtest
        ):
            result = json.loads(urlopen(url, timeout=3).read().decode())

        self.assertEqual(result["status"],"MULTI_MARKET_RISK_REPORT")
        self.assertEqual(result["summary"]["markets_requested"],5)
        self.assertEqual(result["summary"]["markets_assessed"],5)
        self.assertEqual(result["summary"]["markets_exceeding_risk_budget"],5)
        self.assertEqual(result["summary"]["broker_reports_enabled"],5)
        self.assertEqual(result["summary"]["broker_reports_disabled"],0)
        self.assertEqual(result["summary"]["broker_availability_unknown"],0)
        self.assertEqual([item["symbol"] for item in result["markets"]],list(symbols))
        self.assertTrue(all(item["decision"]=="NO TRADE" for item in result["markets"]))
        for item in result["markets"]:
            self.assertEqual(item["broker_availability"]["status"], "BROKER reports ENABLED")
            self.assertFalse(item["broker_availability"]["session_inferred"])
            self.assertIn("SWAP_UNITS_OR_CONVERSION_NOT_VERIFIED",
                          item["risk_verification_blockers"])
            self.assertIn("SLIPPAGE_NOT_BOUNDED",
                          item["risk_verification_blockers"])
            self.assertIn("FULL_EXECUTION_COST_RISK_BUDGET_NOT_VERIFIED",
                          item["risk_verification_blockers"])
            self.assertIn("BROKER_MINIMUM_VOLUME_EXCEEDS_RISK_CAP",
                          item["risk_verification_blockers"])
            profile = item["execution_cost_profile"]
            self.assertEqual(profile["status"], "HISTORICAL_SPREAD_PROFILE")
            self.assertEqual(profile["source"], "Exness account-scoped historical bid/ask candles")
            self.assertEqual(len(profile["slippage_stress_scenarios"]), 3)
            self.assertFalse(profile["slippage_verified"])
            self.assertFalse(profile["slippage_bounded"])
            self.assertFalse(profile["swap_verified"])
            self.assertFalse(profile["risk_budget_verified"])
            self.assertEqual(profile["swap_unit_status"], "UNVERIFIED_UNDOCUMENTED")
            self.assertEqual(len(profile["risk_feasibility_stress"]), 3)
            fixed = profile["fixed_signal_combined_cost_sensitivity"]
            self.assertTrue(fixed["candidate_set_is_identical_across_all_scenarios"])
            self.assertEqual(len(fixed["summary"]), 30)
            self.assertEqual(fixed["decision"], "NO TRADE")
            for stress in profile["risk_feasibility_stress"]:
                self.assertTrue(stress["sensitivity_only"])
                self.assertTrue(stress["not_a_bound_or_guarantee"])
            self.assertEqual(profile["decision"], "NO TRADE")
            sweep = item["stop_distance_sensitivity"]
            self.assertEqual([point["stop_atr"] for point in sweep],
                             [0.5, 0.75, 1.0, 1.25, 1.5])
            self.assertTrue(all(point["sensitivity_only"] for point in sweep))
            self.assertTrue(all(point["not_a_trade_recommendation"] for point in sweep))
        self.assertEqual(result["trade_execution"],"disabled")
        self.assertFalse(result["orders_placed"])

    def test_free_crypto_backtest_uses_public_history_without_exness(self):
        candles = []
        start = datetime.now(timezone.utc) - timedelta(minutes=15 * 210)
        for index in range(210):
            stamp = (start + timedelta(minutes=15 * index)).isoformat()
            close = 100.0 + index * 0.01
            candles.append({
                "time": stamp, "open": close, "high": close + 0.1,
                "low": close - 0.1, "close": close,
            })
        history = {
            "data_quality": "PASS", "candles": candles, "source_count": 3,
            "sources": [
                {"venue": "binance", "provider_symbol": "ETHUSDT"},
                {"venue": "coinbase", "provider_symbol": "ETH-USD"},
                {"venue": "kraken", "provider_symbol": "ETHUSD"},
            ],
            "source_errors": [], "common_closed_bars": len(candles),
            "max_close_dispersion_pct": 0.02,
            "received_at": datetime.now(timezone.utc).isoformat(),
        }
        url = (self.base_url + "/backtest?source=free_crypto&symbol=ETHUSD&interval=15m"
               "&limit=210&lots=0.01&contract_size=1&spread_cost_usd=0.01"
               "&commission_cost_usd=0&slippage_reserve_usd=0&financing_reserve_usd=0")
        with patch("railway_app.server.fetch_crypto_history", return_value=history) as fetch, patch(
            "railway_app.server.ExnessReadOnlyClient.from_env",
            side_effect=AssertionError("Exness must not be accessed"),
        ):
            result = json.loads(urlopen(url, timeout=3).read().decode())
        fetch.assert_called_once_with("ETHUSD", "15m", 210)
        self.assertEqual(result["symbol"], "ETHUSD")
        self.assertEqual(result["research_status"], "RESEARCH_ONLY")
        self.assertEqual(result["provider"],
                         "Binance/Coinbase/Kraken aligned public spot OHLC composite")
        self.assertEqual(result["historical_reference"]["source_count"], 3)
        self.assertEqual(result["source_candles"], 210)
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertFalse(result["execution"]["orders_placed"])
        self.assertEqual(result["trade_execution"], "disabled")

    def test_free_crypto_backtest_blocks_degraded_history(self):
        url = (self.base_url + "/backtest?source=free_crypto&symbol=BTCUSD&interval=15m"
               "&limit=200&lots=0.01&contract_size=1&spread_cost_usd=0.01"
               "&commission_cost_usd=0&slippage_reserve_usd=0&financing_reserve_usd=0")
        with patch("railway_app.server.fetch_crypto_history", return_value={
            "data_quality": "FAIL", "source_count": 1, "common_closed_bars": 0,
            "source_errors": [{"venue": "kraken", "status": "unavailable"}],
        }) as fetch, patch("railway_app.server.run_backtest") as run, patch(
            "railway_app.server.ExnessReadOnlyClient.from_env",
            side_effect=AssertionError("Exness must not be accessed"),
        ):
            with self.assertRaises(HTTPError) as caught:
                urlopen(url, timeout=3)
        self.assertEqual(caught.exception.code, 503)
        result = json.loads(caught.exception.read().decode())
        self.assertEqual(result["status"], "REFERENCE_HISTORY_QUALITY_FAILED")
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertFalse(result["orders_placed"])
        fetch.assert_called_once_with("BTCUSD", "15m", 200)
        run.assert_not_called()

    def test_free_crypto_backtest_blocks_pass_quality_but_insufficient_history(self):
        candles = [
            {"time": (datetime.now(timezone.utc) - timedelta(minutes=15 * (100 - i))).isoformat(),
             "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5}
            for i in range(100)
        ]
        url = (self.base_url + "/backtest?source=free_crypto&symbol=BTCUSD&interval=15m"
               "&limit=200&lots=0.01&contract_size=1&spread_cost_usd=0.01"
               "&commission_cost_usd=0&slippage_reserve_usd=0&financing_reserve_usd=0")
        with patch("railway_app.server.fetch_crypto_history", return_value={
            "data_quality": "PASS", "candles": candles, "source_count": 2,
            "source_errors": [], "common_closed_bars": 100,
        }), patch("railway_app.server.run_backtest") as run:
            with self.assertRaises(HTTPError) as caught:
                urlopen(url, timeout=3)
        self.assertEqual(caught.exception.code, 503)
        result = json.loads(caught.exception.read().decode())
        self.assertEqual(result["status"], "INSUFFICIENT_COMMON_CLOSED_BARS")
        self.assertEqual(result["source_candles"], 100)
        self.assertEqual(result["required_candles"], 160)
        self.assertFalse(result["orders_placed"])
        run.assert_not_called()

    def test_free_crypto_backtest_requires_160_candles(self):
        url = (self.base_url + "/backtest?source=free_crypto&symbol=BTCUSD&interval=15m"
               "&limit=100&lots=0.01&contract_size=1&spread_cost_usd=0.01"
               "&commission_cost_usd=0&slippage_reserve_usd=0&financing_reserve_usd=0")
        with self.assertRaises(HTTPError) as caught:
            urlopen(url, timeout=3)
        self.assertEqual(caught.exception.code, 400)
        result = json.loads(caught.exception.read().decode())
        self.assertIn("at least 160", result["error"])

    def test_multi_market_risk_report_rejects_unsupported_interval(self):
        url = self.base_url + "/multi-market-risk-report?interval=3m&days=7"
        with self.assertRaises(HTTPError) as caught:
            urlopen(url, timeout=3)
        self.assertEqual(caught.exception.code,400)
        result = json.loads(caught.exception.read().decode())
        self.assertEqual(result["error"],"unsupported_interval")
        self.assertEqual(result["trade_execution"],"disabled")

if __name__ == "__main__":
    unittest.main()
