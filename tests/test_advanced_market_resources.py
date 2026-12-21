import unittest
from unittest.mock import patch

from railway_app import advanced_market_resources as resources


class AdvancedMarketResourcesTests(unittest.TestCase):
    @patch.object(resources, "_binance_endpoint")
    def test_btc_derivatives_aggregates_depth_and_funding(self, endpoint):
        def fake(path, params=None, futures=False):
            if path == "/fapi/v1/openInterest":
                return {"symbol": "BTCUSDT", "openInterest": "100.5", "time": 123}
            if path == "/fapi/v1/premiumIndex":
                return {"markPrice": "65000", "indexPrice": "64990", "lastFundingRate": "0.0001"}
            if path == "/fapi/v1/fundingRate":
                return [{"fundingRate": "0.0001", "fundingTime": "123"}]
            if path == "/futures/data/globalLongShortAccountRatio":
                return [{"longShortRatio": "1.2", "timestamp": "123"}]
            if path == "/futures/data/takerlongshortRatio":
                return [{"buySellRatio": "1.1", "buyVol": "10", "sellVol": "9", "timestamp": "123"}]
            if path == "/api/v3/depth":
                return {"bids": [["10", "3"]], "asks": [["11", "1"]], "lastUpdateId": 9}
            raise AssertionError(path)
        endpoint.side_effect = fake
        result = resources.btc_derivatives()
        self.assertEqual(result["quality"], "PASS")
        self.assertEqual(result["metrics"]["open_interest_contracts"], 100.5)
        self.assertEqual(result["metrics"]["spot_depth_imbalance"], 0.5)
        self.assertFalse(result["orders_placed"])

    def test_rejects_unapproved_symbol(self):
        with self.assertRaises(ValueError):
            resources.btc_derivatives("BTCUSD")

    @patch.object(resources, "_get_text", return_value="observation_date,DGS10\n2026-12-18,4.12\n")
    def test_fred_latest_parses_last_observation(self, _):
        result = resources.fred_latest("DGS10")
        self.assertEqual(result["value"], 4.12)
        self.assertEqual(result["date"], "2026-12-18")

    @patch.object(resources, "_get_text", return_value="observation_date,DGS10\n2026-12-18,.\n")
    def test_fred_missing_observation_fails_closed(self, _):
        with self.assertRaises(RuntimeError):
            resources.fred_latest("DGS10")

    def test_report_enforces_analysis_only_safety(self):
        with patch.object(resources, "btc_derivatives", return_value={"quality": "PASS"}):
            report = resources.build_report("BTCUSDT")
        self.assertTrue(report["safety"]["analysis_only"])
        self.assertEqual(report["safety"]["max_planned_loss_usd"], 0.50)
        self.assertFalse(report["safety"]["orders_placed"])


if __name__ == "__main__":
    unittest.main()
