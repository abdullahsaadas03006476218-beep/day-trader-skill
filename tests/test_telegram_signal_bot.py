import unittest
from unittest.mock import patch
from railway_app.telegram_signal_bot import (
    TelegramSignalBot, format_signal_message, parse_chat_allowlist
)


class TelegramSignalBotTests(unittest.TestCase):
    def test_allowlist_parsing(self):
        self.assertEqual(parse_chat_allowlist("123, 456,,789"), {"123", "456", "789"})

    def test_signal_message_never_claims_trade_approval(self):
        message = format_signal_message("BTCUSD", {
            "signal": "WAIT", "candidate_direction": "BULLISH",
            "quality_status": "HIGH_EVIDENCE_CANDIDATE", "evidence_score": 80,
            "reasons": ["Four timeframes agree."],
        })
        self.assertIn("WAIT", message)
        self.assertIn("not win probability", message)
        self.assertIn("Entry/SL/TP: NOT APPROVED", message)
        self.assertIn("Execution: DISABLED", message)

    def test_signal_message_includes_broker_and_timeframe_evidence(self):
        message = format_signal_message("BTCUSD", {
            "signal": "WAIT", "quality_status": "BROKER_VERIFICATION_REQUIRED",
            "timeframes": {"4h": {"bias": "bullish"}, "1h": {"bias": "bullish"},
                           "15m": {"bias": "neutral"}, "5m": {"bias": "bullish"}},
            "broker_verification": {"quote_verified": True,
                "contract_spec_verified": False,
                "quote": {"bid": 100, "ask": 101, "spread": 1, "age_seconds": 2}},
        })
        self.assertIn("Exness bid/ask: 100 / 101", message)
        self.assertIn("4h=bullish", message)
        self.assertIn("contract verified: False", message)

    def test_fullscan_joins_all_evidence_layers_and_exposes_metrics(self):
        bot = TelegramSignalBot("not-a-real-token", {"123"})
        signal = {"signal": "WAIT", "quality_status": "BROKER_VERIFICATION_REQUIRED",
                  "reasons": ["costs pending"]}
        market = {"sources": [{"source": "Exchange A", "status": "ok",
                               "data": {"funding_rate": 0.0001,
                                        "bid_ask_imbalance": 0.2}}],
                  "cross_exchange_check": {"median_reference_price": 50000,
                                           "max_spread_percent": 0.02}}
        copytrade = {"status": "signal_only", "native_platform_connectors": [],
                     "minimum_consensus_providers": 2}
        broker = {"status": "NOT_READY", "missing_or_unverified": [{"field": "fees"}]}
        quality = {"quality": "REFERENCE_OK", "usable_for_reference_context": True}
        with patch.object(bot, "_local_json", side_effect=[
                signal, market, copytrade, broker, quality]):
            report = bot._fullscan("BTCUSD")
        self.assertIn("funding_rate=0.0001", report)
        self.assertIn("bid_ask_imbalance=0.2", report)
        self.assertIn("PUBLIC DATA QUALITY: REFERENCE_OK", report)
        self.assertIn("BROKER READINESS: NOT_READY", report)
        self.assertIn("COPY-TRADE: signal_only", report)
        self.assertIn("DECISION: WAIT", report)
        self.assertIn("Exness order access: NONE", report)

    def test_chat_allowlist_enforced(self):
        bot = TelegramSignalBot("not-a-real-token", {"123"})
        self.assertTrue(bot._authorized("123"))
        self.assertFalse(bot._authorized("456"))

    def test_bot_never_has_order_execution_flag_enabled(self):
        bot = TelegramSignalBot("not-a-real-token", {"123"})
        self.assertFalse(hasattr(bot, "place_order"))
        self.assertFalse(hasattr(bot, "execute_trade"))


if __name__ == "__main__":
    unittest.main()
