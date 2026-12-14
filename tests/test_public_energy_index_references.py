import unittest

from railway_app.analysis import YAHOO_SYMBOLS, YAHOO_INSTRUMENT_TYPES
from railway_app.mtf_analysis import multi_timeframe_analysis
from railway_app.market_sources import market_intelligence


class PublicEnergyIndexReferenceTests(unittest.TestCase):
    def test_energy_and_index_reference_symbols_are_mapped(self):
        expected = {
            "WTI", "BRENT", "NATGAS", "HEATINGOIL", "GASOLINE",
            "SPX", "NDX", "DJI", "RUT", "DXY",
        }
        self.assertTrue(expected.issubset(YAHOO_SYMBOLS))
        self.assertTrue(expected.issubset(YAHOO_INSTRUMENT_TYPES))

    def test_energy_and_index_market_intelligence_is_reference_only(self):
        for symbol in ("WTI", "BRENT", "NATGAS", "SPX", "NDX", "DXY"):
            result = market_intelligence(symbol)
            self.assertEqual(result["status"], "public_reference_mapping_not_feed_verified")
            self.assertEqual(result["execution"], "read_only_analysis_no_orders")
            self.assertIn("Not accessed", result["broker_reference"])

    def test_unknown_symbols_still_fail_closed(self):
        with self.assertRaises(ValueError):
            multi_timeframe_analysis("NOT_A_MARKET", candle_loader=lambda *_: ([], "test"))


if __name__ == "__main__":
    unittest.main()
