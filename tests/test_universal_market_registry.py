import unittest

from railway_app.universal_market_registry import (
    ANALYSIS_ONLY_POLICY,
    ASSET_CLASSES,
    describe_coverage,
    normalise_asset_class,
)


class UniversalMarketRegistryTests(unittest.TestCase):
    def test_all_target_asset_classes_are_registered(self):
        expected = {
            "equities", "etfs", "forex", "commodities", "futures",
            "options", "crypto", "indices", "rates_bonds",
        }
        self.assertEqual(set(ASSET_CLASSES), expected)

    def test_common_aliases_normalise(self):
        self.assertEqual(normalise_asset_class("FX"), "forex")
        self.assertEqual(normalise_asset_class("stocks"), "equities")
        self.assertEqual(normalise_asset_class("fixed income"), "rates_bonds")

    def test_unknown_asset_class_is_rejected(self):
        with self.assertRaises(ValueError):
            normalise_asset_class("imaginary-market")

    def test_coverage_never_claims_a_feed_is_connected(self):
        result = describe_coverage("futures")
        self.assertEqual(result["feed_status"], "not_connected")
        self.assertEqual(result["execution"], "DISABLED")

    def test_execution_and_exness_boundaries_are_explicit(self):
        self.assertFalse(ANALYSIS_ONLY_POLICY["order_submission"])
        self.assertFalse(ANALYSIS_ONLY_POLICY["copy_execution"])
        self.assertEqual(ANALYSIS_ONLY_POLICY["exness_integration"], "OUT_OF_SCOPE_UNTOUCHED")


if __name__ == "__main__":
    unittest.main()
