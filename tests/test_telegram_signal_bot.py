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

    def test_fullscan_joins_all_research_layers_without_approving_trade(self):
        bot = TelegramSignalBot("not-a-real-token", {"123"})
        signal = {"signal": "WAIT", "quality_status": "BROKER_VERIFICATION_REQUIRED",
                  "reasons": ["costs pending"]}
        market = {"sources": [{"source": "Exchange A", "status": "ok"}],
                  "cross_exchange_check": {"median_reference_price": 50000}}
        copytrade = {"status": "signal_only", "native_platform_connectors": []}
        broker = {"status": "NOT_READY", "missing_or_unverified": [{ "field": "bid" }, { "field": "ask" }]}
        quality = {"quality": "REFERENCE_OK", "usable_for_reference_context": True,
                   "available_spot_sources": 3, "max_reference_dispersion_percent": 0.1}
        with patch.object(bot, "_local_json", side_effect=[signal, market, copytrade, broker]) as local:
            with patch("railway_app.telegram_signal_bot.assess_public_feed_quality", return_value=quality):
                report = bot._fullscan("BTCUSD")
        self.assertEqual([call.args[0] for call in local.call_args_list], [
            "signal-quality", "market-intelligence", "copytrade/status", "broker-readiness"
        ])
        self.assertIn("Exchange A: ok", report)
        self.assertIn("Public-feed quality: REFERENCE_OK", report)
        self.assertIn("Broker readiness: NOT_READY | missing/unverified checks: 2", report)
        self.assertIn("Broker checks to resolve: bid, ask", report)
        self.assertIn("Copy-trade providers: signal_only", report)
        self.assertIn("Final decision remains WAIT", report)
        self.assertIn("Entry/SL/TP: NOT APPROVED", report)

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
