import unittest
from railway_app.broker_readiness import broker_readiness_diagnostics


class BrokerReadinessDiagnosticsTests(unittest.TestCase):
    def test_btc_and_gold_fail_closed(self):
        for symbol in ("BTCUSD", "XAUUSD"):
            result = broker_readiness_diagnostics(symbol)
            self.assertEqual(result["decision"], "NO TRADE")
            self.assertEqual(result["status"], "NOT_READY")
            self.assertFalse(result["broker_quote_verified"])
            self.assertFalse(result["contract_spec_verified"])
            self.assertEqual(result["trade_execution"], "disabled")
            self.assertFalse(result["orders_placed"])
            self.assertEqual(result["risk_policy"]["max_planned_loss_usd"], 0.50)

    def test_manual_snapshot_cannot_unlock_trade(self):
        result = broker_readiness_diagnostics("BTCUSD")
        self.assertIn("never marked broker_verified", result["manual_snapshot_policy"])

    def test_unsupported_symbol_rejected(self):
        with self.assertRaises(ValueError):
            broker_readiness_diagnostics("EURUSD")


if __name__ == "__main__":
    unittest.main()
