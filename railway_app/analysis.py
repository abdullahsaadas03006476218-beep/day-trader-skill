"""Read-only technical analysis using public reference feeds; never routes orders."""
import json
import urllib.parse
import urllib.request
import urllib.error
import time
from railway_app.risk_gate import broker_readiness_gate, configured_risk_cap_usd
from datetime import datetime, timezone

# Public Yahoo symbols are reference instruments only; they are not broker CFDs.
# Energy futures and cash-index references are deliberately kept distinct.
YAHOO_SYMBOLS = {
    "XAUUSD": "XAUUSD=X", "EURUSD": "EURUSD=X", "USDJPY": "USDJPY=X",
    "GBPUSD": "GBPUSD=X", "GBPJPY": "GBPJPY=X",
    "WTI": "CL=F", "BRENT": "BZ=F", "NATGAS": "NG=F",
    "HEATINGOIL": "HO=F", "GASOLINE": "RB=F",
    "SPX": "^GSPC", "NDX": "^NDX", "DJI": "^DJI",
    "RUT": "^RUT", "DXY": "DX-Y.NYB",
}
YAHOO_INSTRUMENT_TYPES = {
    "WTI": "NYMEX WTI crude oil front-month futures reference",
    "BRENT": "ICE Brent crude oil front-month futures reference",
    "NATGAS": "NYMEX natural gas front-month futures reference",
    "HEATINGOIL": "NYMEX heating oil front-month futures reference",
    "GASOLINE": "NYMEX RBOB gasoline front-month futures reference",
    "SPX": "S&P 500 cash index reference",
    "NDX": "Nasdaq-100 cash index reference",
    "DJI": "Dow Jones Industrial Average cash index reference",
    "RUT": "Russell 2000 cash index reference",
    "DXY": "US Dollar Index reference",
}
BINANCE_INTERVALS = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w", "1M"}
PUBLIC_FEED_WARNING = (
    "Public reference data is not an Exness quote. Bid/ask, spread, execution price, "
    "commission and slippage may differ. Do not use this price as an executable entry. "
    "Analysis only; manual execution only; no broker orders are sent."
)

def fetch_candles(symbol="XAUUSD", interval="15m"):
    if interval not in BINANCE_INTERVALS:
        raise ValueError("Unsupported interval.")
    req_headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    candles = []
    provider = None
    if symbol == "BTCUSD":
        params = urllib.parse.urlencode({"symbol": "BTCUSDT", "interval": interval, "limit": 200})
        url = "https://api.binance.com/api/v3/klines?" + params
        req = urllib.request.Request(url, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                rows = json.loads(response.read().decode())
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as exc:
            raise RuntimeError("Binance BTC public reference feed unavailable: " +
                               str(getattr(exc, "reason", exc))) from exc
        for row in rows:
            if not isinstance(row, list) or len(row) < 6:
                continue
            candles.append({
                "time": datetime.fromtimestamp(int(row[0]) / 1000, timezone.utc).isoformat(),
                "open": float(row[1]), "high": float(row[2]), "low": float(row[3]),
                "close": float(row[4]), "volume": float(row[5])
            })
        provider = "Binance spot BTCUSDT public klines (BTCUSD reference only)"
    elif symbol in YAHOO_SYMBOLS:
        yahoo_interval = "60m" if interval == "1h" else interval
        if yahoo_interval not in ("1m", "2m", "5m", "15m", "30m", "60m", "1d"):
            raise ValueError("Yahoo reference feed does not support this interval.")
        path = ("/v8/finance/chart/" + YAHOO_SYMBOLS[symbol]
                + "?interval=" + yahoo_interval + "&range=" + ("1mo" if yahoo_interval == "60m" else "5d"))
        payload = None
        last_error = "no response"
        for host in ("query2.finance.yahoo.com", "query1.finance.yahoo.com"):
            url = "https://" + host + path
            for attempt in range(2):
                req = urllib.request.Request(url, headers=req_headers)
                try:
                    with urllib.request.urlopen(req, timeout=20) as response:
                        payload = json.loads(response.read().decode())
                    break
                except urllib.error.HTTPError as exc:
                    last_error = "Yahoo HTTP %s" % exc.code
                    if exc.code != 429 and exc.code < 500:
                        break
                except (urllib.error.URLError, OSError, ValueError) as exc:
                    last_error = str(getattr(exc, "reason", exc))
                if attempt == 0:
                    time.sleep(1)
            if payload is not None:
                break
        if payload is None:
            raise RuntimeError("Yahoo chart feed unavailable: " + last_error)
        result = payload["chart"]["result"][0]
        quote = result["indicators"]["quote"][0]
        for i, stamp in enumerate(result.get("timestamp", [])):
            vals = [quote[k][i] for k in ("open", "high", "low", "close")]
            if all(v is not None for v in vals):
                candles.append({"time": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
                                "open": float(vals[0]), "high": float(vals[1]),
                                "low": float(vals[2]), "close": float(vals[3])})
        provider = "Yahoo Finance chart feed (" + symbol + " public reference)"
    elif symbol == "XAUUSDT":
        params = urllib.parse.urlencode({
            "pair": "XAUUSDT", "contractType": "TRADIFI_PERPETUAL",
            "interval": interval, "limit": 200
        })
        url = "https://fapi.binance.com/fapi/v1/continuousKlines?" + params
        req = urllib.request.Request(url, headers=req_headers)
        with urllib.request.urlopen(req, timeout=15) as response:
            rows = json.loads(response.read().decode())
        for row in rows:
            candles.append({
                "time": datetime.fromtimestamp(int(row[0]) / 1000, timezone.utc).isoformat(),
                "open": float(row[1]), "high": float(row[2]),
                "low": float(row[3]), "close": float(row[4]), "volume": float(row[5])
            })
        provider = "Binance USD-M Futures TRADIFI_PERPETUAL continuous klines"
    else:
        raise ValueError("Unsupported symbol. Use BTCUSD, XAUUSD, XAUUSDT, EURUSD, USDJPY, GBPUSD or GBPJPY.")
    if len(candles) < 55:
        raise RuntimeError("Insufficient candle history from the selected market-data provider.")
    return candles, provider

def ema(values, period):
    alpha = 2.0 / (period + 1)
    out = values[0]
    for value in values[1:]:
        out = alpha * value + (1 - alpha) * out
    return out

def analyze(symbol="XAUUSD", interval="15m"):
    candles, provider = fetch_candles(symbol, interval)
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
    is_btc = symbol == "BTCUSD"
    return {
        "symbol": symbol, "interval": interval, "provider": provider,
        "instrument_type": ("BTCUSDT spot public reference" if is_btc else
                            "USDT-margined gold perpetual" if symbol == "XAUUSDT" else
                            YAHOO_INSTRUMENT_TYPES.get(symbol, "spot gold USD reference")),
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
        "risk_gate": broker_readiness_gate(symbol),
        "risk_policy": {"max_planned_loss_usd": configured_risk_cap_usd(), "manual_only": True,
                        "risk_sizing_permitted": False,
                        "note": "No order ticket is generated; broker contract value and all costs must be verified first."},
        "warning": PUBLIC_FEED_WARNING if is_btc else
            ("Yahoo energy/index data is a public futures or cash-index reference, not an Exness CFD quote. Front-month rolls, exchange sessions, contract multipliers, basis, spreads and financing can differ. " if symbol in YAHOO_INSTRUMENT_TYPES else
             "Yahoo FX/gold reference candles are not Exness executable quotes; weekend closures, spreads, financing, contract sizes and currency conversion can differ. ") + PUBLIC_FEED_WARNING
    }
