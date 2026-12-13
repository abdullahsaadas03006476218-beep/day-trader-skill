import unittest
from railway_app.currency_conversion import convert_jpy_to_usd


class JpyUsdConversionTests(unittest.TestCase):
    def test_positive_proceeds_use_ask(self):
        result = convert_jpy_to_usd(15000, usd_jpy_bid=150, usd_jpy_ask=150.1, quote_verified=True)
        self.assertEqual(result["status"], "CONVERTED")
        self.assertAlmostEqual(result["amount_usd"], 15000 / 150.1)
        self.assertEqual(result["conversion_side"], "ask_for_positive_proceeds")

    def test_negative_liability_uses_bid_conservatively(self):
        result = convert_jpy_to_usd(-15000, usd_jpy_bid=150, usd_jpy_ask=150.1, quote_verified=True)
        self.assertAlmostEqual(result["amount_usd"], -100)
        self.assertEqual(result["conversion_side"], "bid_for_negative_liability")

    def test_unverified_quote_fails_closed(self):
        result = convert_jpy_to_usd(-15000, usd_jpy_bid=150, usd_jpy_ask=150.1, quote_verified=False)
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertIsNone(result["amount_usd"])
        self.assertEqual(result["decision"], "NO TRADE")

    def test_invalid_rates_rejected(self):
        with self.assertRaises(ValueError):
            convert_jpy_to_usd(100, usd_jpy_bid=151, usd_jpy_ask=150, quote_verified=True)


if __name__ == "__main__":
    unittest.main()
