import json
import urllib.error
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from railway_app.analysis import _fetch_biquote_candles, fetch_candles


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload


def make_payload(symbol):
    now = datetime.now(timezone.utc)
    current_boundary = int(now.timestamp() // 300) * 300
    bars = [{
        "openTime": datetime.fromtimestamp(current_boundary, timezone.utc).isoformat(),
        "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
        "volume": 10, "tickVolume": 10, "isOpen": True,
    }]
    for offset in range(1, 61):
        stamp = datetime.fromtimestamp(current_boundary - offset * 300, timezone.utc)
        bars.append({
            "openTime": stamp.isoformat(),
            "open": 100.0 + offset / 100,
            "high": 101.0 + offset / 100,
            "low": 99.0 + offset / 100,
            "close": 100.5 + offset / 100,
            "volume": 0,
            "tickVolume": 20 + offset,
            "isOpen": False,
        })
    return {"symbol": symbol, "interval": "5m", "bars": bars}


class BiQuoteFallbackTests(unittest.TestCase):
    def test_closed_bars_are_sorted_and_open_bar_is_excluded(self):
        payload = make_payload("XAUUSD")
        with patch("railway_app.analysis.urllib.request.urlopen",
                   return_value=FakeResponse(payload)):
            candles, provider = _fetch_biquote_candles(
                "XAUUSD", "5m", {"User-Agent": "test"}
            )
        self.assertEqual(len(candles), 60)
        self.assertIn("BiQuote public-reference", provider)
        self.assertLess(candles[0]["time"], candles[-1]["time"])
        self.assertEqual(candles[-1]["volume"], 80.0)

    def test_xauusdt_uses_biquote_when_binance_is_region_blocked(self):
        blocked = urllib.error.HTTPError("https://fapi.binance.com", 451, "blocked", {}, None)
        with patch("railway_app.analysis.urllib.request.urlopen",
                   side_effect=[blocked, FakeResponse(make_payload("XAUUSDT"))]):
            candles, provider = fetch_candles("XAUUSDT", "5m")
        self.assertEqual(len(candles), 60)
        self.assertIn("BiQuote public-reference", provider)

    def test_yahoo_429_uses_biquote_fallback_for_usdjpy(self):
        blocked = urllib.error.HTTPError("https://query.yahoo.com", 429, "rate limited", {}, None)
        responses = [blocked, blocked, blocked, blocked, FakeResponse(make_payload("USDJPY"))]
        with patch("railway_app.analysis.urllib.request.urlopen", side_effect=responses), \
             patch("railway_app.analysis.time.sleep"):
            candles, provider = fetch_candles("USDJPY", "5m")
        self.assertEqual(len(candles), 60)
        self.assertIn("BiQuote public-reference", provider)

    def test_stale_biquote_history_is_rejected(self):
        payload = make_payload("XAUUSD")
        for bar in payload["bars"]:
            bar["openTime"] = "2026-01-01T00:00:00+00:00"
        with patch("railway_app.analysis.urllib.request.urlopen",
                   return_value=FakeResponse(payload)):
            with self.assertRaisesRegex(RuntimeError, "strictly chronological|stale"):
                _fetch_biquote_candles("XAUUSD", "5m", {})


if __name__ == "__main__":
    unittest.main()
