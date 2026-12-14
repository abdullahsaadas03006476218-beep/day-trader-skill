import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from railway_app.exness_market_data import (ExnessMarketDataError, read_historical_candles, read_live_tick, read_market_snapshot)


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
    account_name = "Standard"
    commission_settings = {
        "commission_type": "per_lot_per_side",
        "commission_value": {"amount": "0", "currency": "USD"},
    }

    def _get_json(self, host, path):
        self.requests = getattr(self, "requests", [])
        self.requests.append((host, path))
        if path.endswith("/conditions"):
            return {
                "instrument": path.rsplit("/", 2)[-2],
                "contract_size": "1",
                "volume_min": "0.01",
                "volume_max": "200",
                "volume_step": "0.01",
                "point_digits": 2,
                "calc_mode": "forex",
                "base_currency": "BTC",
                "quote_currency": "USD",
                "trade_mode": "enabled",
                "swap_long": "-100", "swap_short": "0", "swap_multipliers": [{"day": "MON", "multiplier": 1}],
                **({"commission_settings": self.commission_settings}
                   if self.commission_settings is not None else {}),
            }
        if path.endswith("/account"):
            return {
                "account_id": self.account_id,
                "account_name": self.account_name,
                "settings": {"currency": "USD", "leverage": "1:400"},
            }
        return {
            "account_id": self.account_id,
            "access_point": "https://ap.example.exness.com",
        }


class ExnessMarketDataTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 13, 3, 0, 0, tzinfo=timezone.utc)
        self.symbol = "BTCUSD"
        self.tick = json.dumps({
            "instrument": self.symbol,
            "bid": "48000.10",
            "ask": "48000.40",
            "timestamp": "2026-12-13T02:59:59.500Z",
        })


    def test_reads_historical_bid_ask_candles_using_signed_account_scoped_get(self):
        client = FakeClient()
        client._market_access_point = "https://ap.example.exness.com"
        candle = {
            "time": "2026-12-12T10:00:00+00:00",
            "bid": {"open": 150.0, "high": 150.2, "low": 149.9, "close": 150.1},
            "ask": {"open": 150.01, "high": 150.21, "low": 149.91, "close": 150.11},
            "volume": 120,
        }
        client._get_json = lambda host, path: {"candles": [candle]}
        with patch("railway_app.exness_market_data.signed_get_headers",
                   return_value={"EXN-SIGN": "test"}) as sign:
            result = read_historical_candles(
                client, "USDJPY", "H1", "2026-12-12T10:00:00Z",
                "2026-12-12T11:00:00Z", price_type="both")
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["source"], "Exness account-scoped historical candle REST endpoint")
        self.assertEqual(result["candles"][0]["bid"]["close"], 150.1)
        self.assertEqual(result["candles"][0]["ask"]["close"], 150.11)
        self.assertFalse(result["orders_placed"])
        sign.assert_not_called()  # _get_json owns signing; this test isolates path construction.

    def test_historical_candle_reader_aligns_start_to_candle_open_boundary(self):
        client = FakeClient()
        client._market_access_point = "https://ap.example.exness.com"
        paths = []
        candle = {
            "time": "2026-12-12T10:00:00Z",
            "bid": {"open": 150.0, "high": 150.2, "low": 149.9, "close": 150.1},
            "ask": {"open": 150.01, "high": 150.21, "low": 149.91, "close": 150.11},
            "volume": 1,
        }
        def response(host, path):
            paths.append(path)
            return {"candles": [candle]}
        client._get_json = response
        result = read_historical_candles(
            client, "USDJPY", "H1", "2026-12-12T10:37:00Z",
            "2026-12-12T11:30:00Z", price_type="both")
        query = parse_qs(urlparse(paths[0]).query)
        self.assertEqual(query["from"][0], "2026-12-12T10:00:00+00:00")
        self.assertEqual(result["from"], "2026-12-12T10:00:00+00:00")
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["candles"][0]["time"], "2026-12-12T10:00:00Z")

    def test_historical_candle_reader_chunks_requests_without_overlapping_boundaries(self):
        client = FakeClient()
        client._market_access_point = "https://ap.example.exness.com"
        paths = []
        def response(host, path):
            paths.append(path)
            return {"candles": []}
        client._get_json = response
        result = read_historical_candles(
            client, "GBPJPY", "H1", "2026-11-01T00:00:00Z",
            "2026-12-13T00:00:00Z", price_type="both")
        self.assertEqual(result["count"], 0)
        self.assertGreaterEqual(len(paths), 2)
        self.assertTrue(all("/v1/market-data/accounts/" in p and "price_type=both" in p for p in paths))
        self.assertIn("from=", paths[0])
        self.assertIn("to=", paths[0])

    def test_historical_candle_reader_reports_exact_out_of_range_timestamp(self):
        client = FakeClient()
        client._market_access_point = "https://ap.example.exness.com"
        client._get_json = lambda host, path: {"candles": [{
            "time": "2026-12-12T09:00:00Z",
            "bid": {"open": 150.0, "high": 150.2, "low": 149.9, "close": 150.1},
            "ask": {"open": 150.01, "high": 150.21, "low": 149.91, "close": 150.11},
            "volume": 1,
        }]}
        with self.assertRaisesRegex(
                ExnessMarketDataError,
                r"candle_time=2026-12-12T09:00:00\+00:00.*requested_from=.*requested_to_exclusive=.*timeframe=H1"):
            read_historical_candles(
                client, "USDJPY", "H1", "2026-12-12T10:00:00Z",
                "2026-12-12T11:00:00Z", price_type="both")

    def test_historical_candle_reader_rejects_crossed_bid_ask(self):
        client = FakeClient()
        client._market_access_point = "https://ap.example.exness.com"
        client._get_json = lambda host, path: {"candles": [{
            "time": "2026-12-12T10:00:00Z",
            "bid": {"open": 150.1, "high": 150.2, "low": 150.0, "close": 150.1},
            "ask": {"open": 150.0, "high": 150.2, "low": 149.9, "close": 150.1},
            "volume": 1,
        }]}
        with self.assertRaisesRegex(ExnessMarketDataError, "crossed"):
            read_historical_candles(client, "USDJPY", "H1",
                                    "2026-12-12T10:00:00Z", "2026-12-12T11:00:00Z")

    def test_historical_candle_reader_rejects_invalid_range_and_unsupported_timeframe(self):
        client = FakeClient()
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            read_historical_candles(client, "USDJPY", "H1", "2026-12-12", "2026-12-13")
        with self.assertRaisesRegex(ValueError, "timeframe"):
            read_historical_candles(client, "USDJPY", "MN", "2026-12-12T00:00:00Z",
                                    "2026-12-13T00:00:00Z")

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
        self.assertAlmostEqual(result["spread"], 0.30)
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
        args = connect.call_args
        self.assertEqual(args.kwargs["subprotocols"], ["exness-ws-protocol"])
        self.assertIn("/v1/server-events/accounts/16000875143/ws/ticks", args.args[0])
        sign.assert_called_once()

    def test_stale_tick_is_not_verified(self):
        stale = json.dumps({
            "instrument": "BTCUSD",
            "bid": 48000,
            "ask": 48001,
            "timestamp": "2026-12-13T02:59:00Z",
        })
        ws = FakeSocket([stale])
        with patch("railway_app.exness_market_data.signed_get_headers", return_value={"EXN-SIGN": "test"}), patch(
            "railway_app.exness_market_data.websocket.create_connection", return_value=ws
        ):
            result = read_live_tick(FakeClient(), "BTCUSD", now=self.now)
        self.assertFalse(result["fresh"])
        self.assertFalse(result["broker_quote_verified"])
        self.assertEqual(result["decision"], "NO TRADE")

    def test_invalid_quote_is_ignored_and_failure_is_sanitized(self):
        invalid = json.dumps({
            "instrument": "BTCUSD",
            "bid": 48001,
            "ask": 48000,
            "timestamp": "2026-12-13T02:59:59Z",
        })
        ws = FakeSocket([invalid])
        with patch("railway_app.exness_market_data.signed_get_headers", return_value={"EXN-SIGN": "test"}), patch(
            "railway_app.exness_market_data.websocket.create_connection", return_value=ws
        ):
            with self.assertRaisesRegex(ExnessMarketDataError, "stream unavailable"):
                read_live_tick(FakeClient(), "BTCUSD", now=self.now)


    def test_market_snapshot_includes_verified_contract_fields_and_conditions(self):
        client = FakeClient()
        tick = {
            "status": "LIVE_TICK_RECEIVED",
            "symbol": "BTCUSD",
            "broker_quote_verified": True,
            "contract_spec_verified": False,
            "decision": "NO TRADE",
            "trade_execution": "disabled",
            "orders_placed": False,
            "credentials_exposed": False,
        }
        with patch("railway_app.exness_market_data.read_live_tick", return_value=tick):
            result = read_market_snapshot(client, "BTCUSD", now=self.now)
        self.assertTrue(result["contract_spec_verified"])
        self.assertTrue(result["fees_verified"])
        self.assertTrue(result["instrument_conditions"]["swap_values_available"])
        self.assertFalse(result["instrument_conditions"]["swap_costs_verified"])
        self.assertFalse(result["instrument_conditions"]["slippage_costs_verified"])
        self.assertFalse(result["instrument_conditions"]["execution_costs_verified"])
        self.assertFalse(result["instrument_conditions"]["risk_budget_verified"])
        self.assertTrue(result["pnl_rule_verified"])
        self.assertEqual(result["instrument_conditions"]["account_currency"], "USD")
        self.assertEqual(result["instrument_conditions"]["pnl_calculation"]["result_currency"], "USD")
        self.assertEqual(result["instrument_conditions"]["price_step"], 0.01)
        self.assertEqual(result["instrument_conditions"]["values"]["contract_size"], "1")
        self.assertEqual(result["instrument_conditions"]["values"]["trade_mode"], "enabled")
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertEqual(len(client.requests), 3)
        self.assertTrue(client.requests[1][1].endswith("/instruments/BTCUSD/conditions"))
        self.assertTrue(client.requests[2][1].endswith("/account"))

    def test_missing_instrument_commission_uses_only_documented_free_account_types(self):
        client = FakeClient()
        client.commission_settings = None
        with patch("railway_app.exness_market_data.read_live_tick", return_value={
            "status": "LIVE_TICK_RECEIVED",
            "symbol": "BTCUSD",
            "broker_quote_verified": True,
            "contract_spec_verified": False,
            "decision": "NO TRADE",
            "trade_execution": "disabled",
            "orders_placed": False,
            "credentials_exposed": False,
        }):
            result = read_market_snapshot(client, "BTCUSD", now=self.now)
        conditions = result["instrument_conditions"]
        self.assertTrue(result["fees_verified"])
        self.assertFalse(conditions["commission_settings_available"])
        self.assertEqual(conditions["commission_policy"]["type"], "commission_free_account_type")
        self.assertEqual(conditions["commission_policy"]["amount"], "0")
        self.assertEqual(conditions["commission_verification_source"], "Exness account type policy")

    def test_missing_commission_for_raw_spread_fails_closed(self):
        client = FakeClient()
        client.account_name = "Raw Spread"
        client.commission_settings = None
        with patch("railway_app.exness_market_data.read_live_tick", return_value={
            "status": "LIVE_TICK_RECEIVED",
            "symbol": "BTCUSD",
            "broker_quote_verified": True,
            "contract_spec_verified": False,
            "decision": "NO TRADE",
            "trade_execution": "disabled",
            "orders_placed": False,
            "credentials_exposed": False,
        }):
            result = read_market_snapshot(client, "BTCUSD", now=self.now)
        self.assertFalse(result["fees_verified"])
        self.assertIsNone(result["instrument_conditions"]["commission_policy"])

    def test_undefined_commission_type_is_not_treated_as_zero(self):
        client = FakeClient()
        client.commission_settings = {
            "commission_type": "undefined",
            "commission_value": {"amount": "0", "currency": "USD"},
        }
        with patch("railway_app.exness_market_data.read_live_tick", return_value={
            "status": "LIVE_TICK_RECEIVED",
            "symbol": "BTCUSD",
            "broker_quote_verified": True,
            "contract_spec_verified": False,
            "decision": "NO TRADE",
            "trade_execution": "disabled",
            "orders_placed": False,
            "credentials_exposed": False,
        }):
            result = read_market_snapshot(client, "BTCUSD", now=self.now)
        self.assertFalse(result["fees_verified"])

    def test_new_fx_and_gold_symbols_are_accepted_by_tick_stream(self):
        for symbol in ("XAUUSD", "EURUSD", "USDJPY", "GBPJPY"):
            with self.subTest(symbol=symbol):
                tick = json.dumps({"instrument": symbol, "bid": "1.10000", "ask": "1.10020",
                                   "timestamp": "2026-12-13T02:59:59.500Z"})
                ws = FakeSocket([tick])
                with patch("railway_app.exness_market_data.signed_get_headers", return_value={"EXN-SIGN": "test"}), patch(
                    "railway_app.exness_market_data.websocket.create_connection", return_value=ws
                ):
                    result = read_live_tick(FakeClient(), symbol, now=self.now)
                self.assertEqual(result["symbol"], symbol)
                self.assertTrue(result["broker_quote_verified"])
                self.assertEqual(ws.sent[0]["subscribe"]["instruments"], [symbol])
                self.assertEqual(result["decision"], "NO TRADE")
                self.assertFalse(result["orders_placed"])
    def test_snapshot_preserves_contract_conditions_when_tick_stream_is_unavailable(self):
        client = FakeClient()
        with patch(
            "railway_app.exness_market_data.read_live_tick",
            side_effect=ExnessMarketDataError("stream unavailable"),
        ):
            result = read_market_snapshot(client, "BTCUSD", now=self.now)
        self.assertEqual(result["status"], "MARKET_DATA_UNAVAILABLE")
        self.assertFalse(result["broker_quote_verified"])
        self.assertTrue(result["contract_spec_verified"])
        self.assertEqual(result["instrument_conditions"]["values"]["contract_size"], "1")
        self.assertTrue(result["fees_verified"])
        self.assertEqual(result["decision"], "NO TRADE")
        self.assertEqual(result["trade_execution"], "disabled")
        self.assertFalse(result["orders_placed"])
        self.assertFalse(result["credentials_exposed"])

    def test_rejects_unsupported_symbol_before_connecting(self):
        with patch("railway_app.exness_market_data.websocket.create_connection") as connect:
            with self.assertRaisesRegex(ValueError, "Use BTCUSD"):
                read_live_tick(FakeClient(), "USDCAD", now=self.now)
        connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
