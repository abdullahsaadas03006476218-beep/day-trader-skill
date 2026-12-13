import unittest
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
        self.assertIn("No entry/SL/TP approved.", message)
        self.assertIn("Execution: DISABLED", message)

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
