import os
import unittest
from unittest.mock import patch

from railway_app.openai_analysis import (
    DEFAULT_MODEL, analyze_with_openai, openai_provider_status,
)


class OpenAIAnalysisTests(unittest.TestCase):
    def test_default_model_and_safe_unconfigured_status(self):
        with patch.dict(os.environ, {}, clear=True):
            status = openai_provider_status()
        self.assertEqual(status["model"], DEFAULT_MODEL)
        self.assertEqual(status["status"], "NOT_CONFIGURED")
        self.assertFalse(status["api_key_present"])
        self.assertEqual(status["execution"], "DISABLED")
        self.assertFalse(status["webhook_auth_configured"])

    def test_missing_key_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "not configured"):
                analyze_with_openai({"market_context": {"symbol": "XAUUSD"}})

    def test_oversized_context_rejected(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-secret", "AI_ANALYSIS_WEBHOOK_TOKEN": "test-token"}, clear=True):
            with self.assertRaisesRegex(ValueError, "20000-character"):
                analyze_with_openai({"market_context": {"data": "x" * 20001}})


if __name__ == "__main__":
    unittest.main()
