import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from railway_app.exness_market_data import (
    ExnessMarketDataError,
    read_live_tick,
)


class FakeSocket:
    def __init__(self, messages):
        self.messages = list(messages)
        self.sent = []
        self.closed = False

    def send(self, value):
        self.sent.append(json.loads(value))

    def settimeout(self, value):
        self.timeout = value

    def recv(self):
        if not self.messages:
            raise TimeoutError("no message")
        return self.messages.pop(0)

    def close(self):
        self.closed = True


class FakeClient:
    account_id = "16000875143"
    api_key = "public-id"
    gateway = "https://api.exness-api.com"
    key = object()

    def _get_json(self, host, path):
        self.discovery_request = (host, path)
        return {
            "account_id": self.account_id,
            "access_point": "https://ap.example.exness.com",
        }


class ExnessMarketDataTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 13, 3, 0, 0, tzinfo=timezone.utc)
        self.tick = json.dumps({
            "instrument": "BTCUSD",
            "bid": "48000.10",
            "ask": "48000.40",
            "timestamp": "2026-12-13T02:59:59.500Z",
        })

    def test_reads_fresh_tick_with_signed_get_handshake_and_read_only_payload(self):
        client = FakeClient()
        ws = FakeSocket([self.tick])
        with patch("railway_app.exness_market_data.websocket.create_connection",
                   return_value=ws) as connect, patch(
                       "railway_app.exness_market_data.signed_get_headers",
                       return_value={"EXN-API-KEY": "public-id", "EXN-SIGN": "signature"},
                   ) as sign:
            result = read_live_tick(client, "btcusd", now=self.now)

        self.assertEqual(result["status"], "LIVE_TICK_RECEIVED")
        self.assertEqual(result["bid"], 48000.10)
        self.assertEqual(result["ask"], 48000.40)
        self.assertEqual(result["spread"], 0.30)
        self.assertTrue(result["fresh"])
        self.assertTrue(result["broker_quote_verified"])
        self.assertFalse(result["contract_spec_verified"])
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])
        self.assertFalse(result["credentials_exposed"])
        self.assertEqual(ws.sent[0]["subscribe"]["instruments"], ["BTCUSD"])
        self.assertEqual(ws.sent[0]["subscribe"]["event"], "ticks")
        self.assertTrue(ws.closed)
        args = connect.call_args.kwargs
        self.assertEqual(args["subprotocols"], ["exness-ws-protocol"])
        self.assertIn("/v1/server-events/accounts/16000875143/ws/ticks", args["url"])
        sign.assert_called_once()

    def test_stale_tick_is_not_verified(self):
        client = FakeClient()
        stale = json.dumps({
            "instrument": "BTCUSD",
            "bid": 48000,
            "ask": 48001,
            "timestamp": "2026-12-13T02:59:00Z",
        })
        ws = FakeSocket([stale])
        with patch("railway_app.exness_market_data.websocket.create_connection", return_value=ws):
            result = read_live_tick(client, "BTCUSD", now=self.now)
        self.assertFalse(result["fresh"])
        self.assertFalse(result["broker_quote_verified"])
        self.assertEqual(result["decision"], "NO TRADE")

    def test_invalid_quote_is_ignored_and_failure_is_sanitized(self):
        client = FakeClient()
        invalid = json.dumps({
            "instrument": "BTCUSD",
            "bid": 48001,
            "ask": 48000,
            "timestamp": "2026-12-13T02:59:59Z",
        })
        ws = FakeSocket([invalid])
        with patch("railway_app.exness_market_data.websocket.create_connection", return_value=ws):
            with self.assertRaisesRegex(ExnessMarketDataError, "stream unavailable"):
                read_live_tick(client, "BTCUSD", now=self.now)

    def test_rejects_unsupported_symbol_before_connecting(self):
        with patch("railway_app.exness_market_data.websocket.create_connection") as connect:
            with self.assertRaisesRegex(ValueError, "BTCUSD or XAUUSD"):
                read_live_tick(FakeClient(), "EURUSD", now=self.now)
        connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
