"""Free, unauthenticated public market references. Never used as broker execution quotes."""
import json
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, timezone

HEADERS = {"User-Agent": "day-trader-readonly-research/1.0", "Accept": "application/json"}

def _get_json(url, timeout=8):
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))

def _safe_source(name, fn):
    try:
        return {"source": name, "status": "ok", "data": fn()}
    except Exception as exc:
        return {"source": name, "status": "unavailable",
                "error": str(getattr(exc, "reason", exc))[:180]}

def _binance_spot():
    data = _get_json("https://data-api.binance.vision/api/v3/ticker/bookTicker?symbol=BTCUSDT")
    return {"bid": float(data["bidPrice"]), "ask": float(data["askPrice"])}

def _coinbase_spot():
    data = _get_json("https://api.exchange.coinbase.com/products/BTC-USD/ticker")
    return {"bid": float(data["bid"]), "ask": float(data["ask"]), "last": float(data["price"])}

def _kraken_spot():
    data = _get_json("https://api.kraken.com/0/public/Ticker?pair=XBTUSD")
    if data.get("error"):
        raise RuntimeError("; ".join(data["error"]))
    ticker = next(iter(data["result"].values()))
    return {"bid": float(ticker["b"][0]), "ask": float(ticker["a"][0]),
            "last": float(ticker["c"][0])}

def _binance_funding():
    rows = _get_json("https://fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT&limit=1")
    if not rows:
        raise RuntimeError("No funding-rate observation")
    return {"funding_rate": float(rows[-1]["fundingRate"]),
            "funding_time_ms": int(rows[-1]["fundingTime"])}

def _binance_open_interest():
    data = _get_json("https://fapi.binance.com/fapi/v1/openInterest?symbol=BTCUSDT")
    return {"open_interest_contracts": float(data["openInterest"]),
            "time_ms": int(data["time"])}

def _binance_positioning():
    params = urllib.parse.urlencode({"symbol": "BTCUSDT", "period": "5m", "limit": 1})
    global_rows = _get_json("https://fapi.binance.com/futures/data/globalLongShortAccountRatio?" + params)
    taker_rows = _get_json("https://fapi.binance.com/futures/data/takerlongshortRatio?" + params)
    result = {}
    if global_rows:
        row = global_rows[-1]
        result["global_long_short_account_ratio"] = float(row["longShortRatio"])
        result["global_long_account_percent"] = float(row["longAccount"]) * 100
        result["global_short_account_percent"] = float(row["shortAccount"]) * 100
    if taker_rows:
        row = taker_rows[-1]
        result["taker_buy_sell_volume_ratio"] = float(row["buySellRatio"])
        result["taker_buy_volume"] = float(row["buyVol"])
        result["taker_sell_volume"] = float(row["sellVol"])
    if not result:
        raise RuntimeError("No positioning observations")
    return result

def btc_market_intelligence():
    """Return independent public BTC references and derivatives context; no signal or order."""
    sources = [
        _safe_source("Binance spot BTCUSDT", _binance_spot),
        _safe_source("Coinbase BTC-USD", _coinbase_spot),
        _safe_source("Kraken XBTUSD", _kraken_spot),
        _safe_source("Binance USD-M funding", _binance_funding),
        _safe_source("Binance USD-M open interest", _binance_open_interest),
        _safe_source("Binance USD-M positioning (5m)", _binance_positioning),
    ]
    prices = []
    for item in sources[:3]:
        if item["status"] == "ok":
            data = item["data"]
            prices.append((data["bid"] + data["ask"]) / 2)
    consensus = None
    if len(prices) >= 2:
        consensus = {
            "available_sources": len(prices),
            "median_reference_price": sorted(prices)[len(prices)//2] if len(prices) % 2 else
                (sorted(prices)[len(prices)//2-1] + sorted(prices)[len(prices)//2]) / 2,
            "max_spread_percent": (max(prices) - min(prices)) / (sum(prices)/len(prices)) * 100,
            "note": "Cross-exchange BTC reference only; not an Exness BTCUSD quote."
        }
    return {
        "symbol": "BTCUSD",
        "as_of": datetime.now(timezone.utc).isoformat(),
        "sources": sources,
        "cross_exchange_check": consensus,
        "execution": "read_only_analysis_no_orders",
        "warning": "Public exchange data is not your Exness bid/ask. Basis, spread, contract, commission, slippage and execution can differ. Derivatives positioning is context, not a directional guarantee."
    }

def market_intelligence(symbol):
    if symbol == "BTCUSD":
        return btc_market_intelligence()
    if symbol == "XAUUSD":
        return {
            "symbol": "XAUUSD",
            "status": "limited_free_sources",
            "available_reference": "Existing Yahoo Finance XAUUSD chart adapter",
            "broker_reference": "Exness read-only quote must be checked separately in the connected ChatGPT Exness integration.",
            "not_connected_to_railway": "ChatGPT's Exness authorisation cannot be copied into Railway. No credentials are requested or stored.",
            "execution": "read_only_analysis_no_orders",
            "warning": "Yahoo is a public reference, not an Exness executable quote. No free, keyless, reliable multi-provider intraday gold feed has been wired into this service."
        }
    raise ValueError("Unsupported symbol. Use BTCUSD or XAUUSD.")
