"""Read-only gold technical analysis using Yahoo Finance chart candles.

XAUUSD is spot gold quoted in USD/oz. XAUUSDT is deliberately not mapped here:
it is not a standard Yahoo symbol and must not be conflated with XAUTUSDT.
"""
import json
import urllib.request
from datetime import datetime, timezone

YAHOO_SYMBOLS = {"XAUUSD": "XAUUSD=X"}

def fetch_candles(symbol="XAUUSD", interval="15m", range_="5d"):
    if symbol not in YAHOO_SYMBOLS:
        raise ValueError("Unsupported symbol. XAUUSDT requires a separately verified feed.")
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + YAHOO_SYMBOLS[symbol] + "?interval=" + interval + "&range=" + range_)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as response:
        payload = json.loads(response.read().decode())
    result = payload["chart"]["result"][0]
    quote = result["indicators"]["quote"][0]
    candles = []
    for i, stamp in enumerate(result.get("timestamp", [])):
        vals = [quote[k][i] for k in ("open", "high", "low", "close")]
        if all(v is not None for v in vals):
            candles.append({"time": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
                            "open": vals[0], "high": vals[1], "low": vals[2], "close": vals[3]})
    if len(candles) < 55:
        raise RuntimeError("Insufficient fresh candle history from the data provider.")
    return candles

def ema(values, period):
    alpha = 2.0 / (period + 1)
    out = values[0]
    for value in values[1:]:
        out = alpha * value + (1 - alpha) * out
    return out

def analyze(symbol="XAUUSD", interval="15m"):
    candles = fetch_candles(symbol, interval)
    closes = [c["close"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]
    last = closes[-1]
    e20, e50 = ema(closes[-20:], 20), ema(closes[-50:], 50)
    changes = [closes[i] - closes[i-1] for i in range(1, len(closes))]
    gains = [max(x, 0) for x in changes[-14:]]
    losses = [max(-x, 0) for x in changes[-14:]]
    avg_gain, avg_loss = sum(gains)/14, sum(losses)/14
    rsi = 100.0 if avg_loss == 0 else 100 - 100/(1 + avg_gain/avg_loss)
    tr = []
    for i in range(-14, 0):
        prev = closes[i-1]
        tr.append(max(highs[i]-lows[i], abs(highs[i]-prev), abs(lows[i]-prev)))
    atr = sum(tr)/len(tr)
    if last > e20 > e50 and rsi >= 55:
        bias = "bullish"
    elif last < e20 < e50 and rsi <= 45:
        bias = "bearish"
    else:
        bias = "neutral"
    return {
        "symbol": symbol, "interval": interval, "provider": "Yahoo Finance chart feed",
        "as_of": candles[-1]["time"], "latest_close": round(last, 3),
        "ema20": round(e20, 3), "ema50": round(e50, 3),
        "rsi14": round(rsi, 2), "atr14": round(atr, 3),
        "technical_bias": bias,
        "interpretation": {
            "bullish": "Trend and momentum are aligned upward; wait for confirmation and define invalidation.",
            "bearish": "Trend and momentum are aligned downward; wait for confirmation and define invalidation.",
            "neutral": "Trend and momentum are mixed; no directional edge from these filters."
        }[bias],
        "candles_used": len(candles),
        "execution": "analysis_only_no_orders",
        "warning": "Yahoo data may be delayed or unavailable. This is not a guaranteed entry or financial advice."
    }
