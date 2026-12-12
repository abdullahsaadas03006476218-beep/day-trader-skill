import unittest
from unittest.mock import patch
from railway_app import market_sources

class FreeMarketSourcesTests(unittest.TestCase):
    def test_btc_consensus_uses_multiple_public_sources(self):
        def fake(url, timeout=8):
            if "data-api.binance.vision" in url:
                return {"bidPrice":"60000","askPrice":"60002"}
            if "coinbase" in url:
                return {"bid":"60001","ask":"60003","price":"60002"}
            if "kraken" in url:
                return {"error":[],"result":{"XXBTZUSD":{"b":["59999"],"a":["60001"],"c":["60000"]}}}
            if "fundingRate" in url:
                return [{"fundingRate":"0.0001","fundingTime":1700000000000}]
            if "openInterest" in url:
                return {"openInterest":"12345","time":1700000000000}
            if "globalLongShortAccountRatio" in url:
                return [{"longShortRatio":"1.2","longAccount":"0.545","shortAccount":"0.455"}]
            if "takerlongshortRatio" in url:
                return [{"buySellRatio":"1.1","buyVol":"100","sellVol":"90"}]
            raise AssertionError(url)
        with patch.object(market_sources, "_get_json", side_effect=fake):
            result = market_sources.btc_market_intelligence()
        self.assertEqual(result["cross_exchange_check"]["available_sources"], 3)
        self.assertEqual(result["execution"], "read_only_analysis_no_orders")
        self.assertEqual(result["sources"][3]["data"]["funding_rate"], 0.0001)
        self.assertEqual(result["sources"][4]["data"]["open_interest_contracts"], 12345.0)

    def test_source_failure_does_not_hide_other_feeds(self):
        def fake(url, timeout=8):
            if "data-api.binance.vision" in url:
                raise RuntimeError("blocked")
            if "coinbase" in url:
                return {"bid":"60000","ask":"60002","price":"60001"}
            if "kraken" in url:
                return {"error":[],"result":{"XXBTZUSD":{"b":["59999"],"a":["60001"],"c":["60000"]}}}
            raise RuntimeError("optional feed unavailable")
        with patch.object(market_sources, "_get_json", side_effect=fake):
            result = market_sources.btc_market_intelligence()
        self.assertEqual(result["sources"][0]["status"], "unavailable")
        self.assertEqual(result["cross_exchange_check"]["available_sources"], 2)

    def test_gold_route_does_not_claim_fake_live_multi_source(self):
        result = market_sources.market_intelligence("XAUUSD")
        self.assertEqual(result["status"], "limited_free_sources")
        self.assertIn("cannot be copied into Railway", result["not_connected_to_railway"])

if __name__ == "__main__":
    unittest.main()
