"""Exness-only multi-timeframe candle loader for signal analysis.

Historical indicators are calculated from account-scoped Exness bid/ask candles.
There is deliberately no public-data fallback in this loader.
"""
from datetime import datetime, timedelta, timezone

from railway_app.exness_market_data import read_historical_candles, ExnessMarketDataError

TIMEFRAMES = {
    "4h": ("H4", 4 * 60 * 60),
    "1h": ("H1", 60 * 60),
    "15m": ("M15", 15 * 60),
    "5m": ("M5", 5 * 60),
}
HISTORY_BARS = 120
MAX_CANDLES = 160


def build_exness_candle_loader(client, now_factory=None):
    """Return the candle_loader interface expected by multi_timeframe_analysis."""
    def load(symbol, interval):
        key = str(interval or "").strip().lower()
        if key not in TIMEFRAMES:
            raise ValueError("Unsupported Exness signal timeframe.")
        timeframe, seconds = TIMEFRAMES[key]
        now = (now_factory or (lambda: datetime.now(timezone.utc)))()
        if now.tzinfo is None:
            raise ValueError("Signal candle clock must be timezone-aware.")
        end = now.astimezone(timezone.utc)
        start = end - timedelta(seconds=seconds * HISTORY_BARS)
        market = read_historical_candles(
            client, symbol, timeframe, start.isoformat(), end.isoformat(),
            price_type="both", max_total_candles=MAX_CANDLES,
        )
        rows = market.get("candles") if isinstance(market, dict) else None
        if not isinstance(rows, list) or len(rows) < 60:
            raise ExnessMarketDataError(
                "Insufficient Exness historical candles for " + key + "."
            )
        candles = []
        for row in rows:
            if not isinstance(row, dict):
                raise ExnessMarketDataError("Malformed Exness historical candle.")
            bid, ask = row.get("bid"), row.get("ask")
            if not isinstance(bid, dict) or not isinstance(ask, dict):
                raise ExnessMarketDataError("Exness bid/ask candle is incomplete.")
            values = {}
            for field in ("open", "high", "low", "close"):
                try:
                    bid_value, ask_value = float(bid[field]), float(ask[field])
                except (KeyError, TypeError, ValueError):
                    raise ExnessMarketDataError("Exness candle price is invalid.") from None
                if bid_value <= 0 or ask_value < bid_value:
                    raise ExnessMarketDataError("Exness candle price is crossed or non-positive.")
                values[field] = (bid_value + ask_value) / 2.0
            stamp = row.get("time")
            if not isinstance(stamp, str) or not stamp:
                raise ExnessMarketDataError("Exness candle timestamp is missing.")
            candles.append({
                "time": stamp,
                **values,
                "volume": float(row.get("volume") or 0),
            })
        return candles, "Exness account-scoped historical bid/ask midpoint candles"
    load.exness_account_scoped = True
    return load
