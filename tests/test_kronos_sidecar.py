import unittest
from datetime import datetime, timedelta, timezone

from kronos_service.app import _validate


class KronosSidecarInputTests(unittest.TestCase):
    def candles(self, count=55):
        now_epoch = int(datetime.now(timezone.utc).timestamp())
        latest_open = datetime.fromtimestamp((now_epoch // 300 - 1) * 300, timezone.utc)
        first = latest_open - timedelta(minutes=5 * (count - 1))
        rows = []
        for index in range(count):
            stamp = first + timedelta(minutes=5 * index)
            price = 100.0 + index * 0.01
            rows.append({
                "time": stamp.isoformat(),
                "open": price, "high": price + 0.1,
                "low": price - 0.1, "close": price + 0.02,
                "volume": 1.0,
            })
        return rows

    def test_accepts_closed_recent_five_minute_history_for_six_market_universe(self):
        for symbol in ("XAUUSDT", "XAUUSD", "BTCUSD", "EURUSD", "GBPUSD", "USDJPY"):
            with self.subTest(symbol=symbol):
                parsed_symbol, candles = _validate({
                    "symbol": symbol, "interval": "5m",
                    "candles": self.candles(), "prediction_bars": 12,
                })
                self.assertEqual(parsed_symbol, symbol)
                self.assertEqual(len(candles), 55)

    def test_rejects_unsupported_symbol(self):
        with self.assertRaisesRegex(ValueError, "Unsupported symbol"):
            _validate({"symbol": "ETHUSD", "interval": "5m",
                       "candles": self.candles(), "prediction_bars": 12})

    def test_rejects_stale_latest_candle(self):
        rows = self.candles()
        old = datetime.now(timezone.utc) - timedelta(hours=2)
        old = datetime.fromtimestamp((int(old.timestamp()) // 300 - 1) * 300, timezone.utc)
        for index, row in enumerate(rows):
            stamp = old - timedelta(minutes=5 * (len(rows) - 1 - index))
            row["time"] = stamp.isoformat()
        with self.assertRaisesRegex(ValueError, "stale"):
            _validate({"symbol": "BTCUSD", "interval": "5m",
                       "candles": rows, "prediction_bars": 12})

    def test_rejects_unclosed_latest_candle(self):
        rows = self.candles()
        rows[-1]["time"] = datetime.now(timezone.utc).isoformat()
        with self.assertRaisesRegex(ValueError, "5-minute boundary|not confirmed closed"):
            _validate({"symbol": "BTCUSD", "interval": "5m",
                       "candles": rows, "prediction_bars": 12})


if __name__ == "__main__":
    unittest.main()
