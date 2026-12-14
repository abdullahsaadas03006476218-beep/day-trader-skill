import json
import unittest
from unittest.mock import patch

from railway_app.myfxbook_readonly import (
    MyfxbookAPIError, MyfxbookReadOnlyClient, configuration_status,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        return self.payload[:limit]


class MyfxbookReadOnlyTests(unittest.TestCase):
    def test_snapshot_keeps_watched_accounts_unverified_and_logs_out(self):
        calls = []

        def opener(request, timeout):
            method = request.full_url.split("/api/")[1].split(".json")[0]
            calls.append(method)
            if method == "login":
                return FakeResponse({"error": False, "session": "secret-session"})
            if method == "get-my-accounts":
                return FakeResponse({"error": False, "accounts": [{
                    "id": 1, "accountId": "123", "name": "Owner", "demo": False,
                    "gain": 20, "drawdown": 5, "profitFactor": 1.5,
                    "firstTradeDate": "01/01/2025", "tracking": 365,
                }]})
            if method == "get-watched-accounts":
                return FakeResponse({"error": False, "accounts": [{
                    "name": "Provider A", "demo": False, "gain": 30, "drawdown": 7,
                }]})
            if method == "logout":
                return FakeResponse({"error": False, "message": "Logged out"})
            raise AssertionError(method)

        result = MyfxbookReadOnlyClient("user@example.com", "secret", opener).snapshot()
        self.assertEqual(result["status"], "CONNECTED_READ_ONLY")
        self.assertEqual(result["own_accounts"][0]["account_type"], "LIVE")
        self.assertEqual(result["watched_accounts"][0]["provider_eligibility"],
                         "UNVERIFIED_RAW_HISTORY_NOT_AVAILABLE")
        self.assertEqual(result["independently_verified_third_party_provider_count"], 0)
        self.assertEqual(calls, ["login", "get-my-accounts", "get-watched-accounts", "logout"])
        self.assertNotIn("secret-session", json.dumps(result))
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertEqual(result["exness_access"], "not_used")

    def test_bad_login_fails_closed(self):
        def opener(request, timeout):
            return FakeResponse({"error": True, "message": "Wrong email/password"})
        with self.assertRaises(MyfxbookAPIError):
            MyfxbookReadOnlyClient("user@example.com", "bad", opener).snapshot()

    def test_configuration_status_never_exposes_credentials(self):
        with patch.dict("os.environ", {"MYFXBOOK_EMAIL": "a@b.com", "MYFXBOOK_PASSWORD": "secret"}):
            result = configuration_status()
        self.assertTrue(result["configured"])
        self.assertNotIn("secret", json.dumps(result))
        self.assertEqual(result["trade_execution"], "disabled")


if __name__ == "__main__":
    unittest.main()
