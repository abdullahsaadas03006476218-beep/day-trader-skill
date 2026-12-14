"""Free, unauthenticated public market references. Never used as broker execution quotes."""
import json
import urllib.parse
import urllib.request
from datetime import datetime, timezone

HEADERS = {"User-Agent": "day-trader-readonly-research/1.0", "Accept": "application/json"}
BINANCE_SPOT = "https://data-api.binance.vision"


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
    data = _get_json(BINANCE_SPOT + "/api/v3/ticker/bookTicker?symbol=BTCUSDT")
    bid, ask = float(data["bidPrice"]), float(data["askPrice"])
    if bid <= 0 or ask < bid:
        raise ValueError("Invalid Binance BTCUSDT bid/ask")
    return {"bid": bid, "ask": ask}


def _coinbase_spot():
    data = _get_json("https://api.exchange.coinbase.com/products/BTC-USD/ticker")
    bid, ask = float(data["bid"]), float(data["ask"])
    if bid <= 0 or ask < bid:
        raise ValueError("Invalid Coinbase BTC-USD bid/ask")
    return {"bid": bid, "ask": ask, "last": float(data["price"])}


def _kraken_spot():
    data = _get_json("https://api.kraken.com/0/public/Ticker?pair=XBTUSD")
    if data.get("error"):
        raise RuntimeError("; ".join(data["error"]))
    ticker = next(iter(data["result"].values()))
    bid, ask = float(ticker["b"][0]), float(ticker["a"][0])
    if bid <= 0 or ask < bid:
        raise ValueError("Invalid Kraken XBTUSD bid/ask")
    return {"bid": bid, "ask": ask, "last": float(ticker["c"][0])}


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


def _binance_order_book():
    """Top-20 spot book imbalance by quote notional; a snapshot, not queue certainty."""
    data = _get_json(BINANCE_SPOT + "/api/v3/depth?symbol=BTCUSDT&limit=100")
    bids = data.get("bids", [])[:20]
    asks = data.get("asks", [])[:20]
    bid_notional = sum(float(price) * float(qty) for price, qty in bids)
    ask_notional = sum(float(price) * float(qty) for price, qty in asks)
    total = bid_notional + ask_notional
    if not bids or not asks or total <= 0:
        raise RuntimeError("Incomplete Binance BTC order-book snapshot")
    return {
        "levels_per_side": min(len(bids), len(asks), 20),
        "bid_notional_usd_top20": round(bid_notional, 2),
        "ask_notional_usd_top20": round(ask_notional, 2),
        "bid_ask_imbalance": round((bid_notional - ask_notional) / total, 5),
        "snapshot_update_id": int(data["lastUpdateId"]),
        "interpretation": "Positive means more displayed bid notional; snapshot context only."
    }


def _binance_aggressor_flow():
    """Recent aggregate trades; buyer-is-maker means the taker was a seller."""
    rows = _get_json(BINANCE_SPOT + "/api/v3/aggTrades?symbol=BTCUSDT&limit=1000")
    if not rows:
        raise RuntimeError("No Binance aggregate trades")
    buy_qty = sell_qty = buy_usd = sell_usd = 0.0
    for row in rows:
        price, qty = float(row["p"]), float(row["q"])
        if price <= 0 or qty < 0:
            raise ValueError("Invalid aggregate-trade observation")
        if row["m"]:  # buyer is maker => aggressive seller
            sell_qty += qty
            sell_usd += price * qty
        else:
            buy_qty += qty
            buy_usd += price * qty
    total = buy_qty + sell_qty
    if total <= 0:
        raise RuntimeError("Aggregate-trade sample has zero volume")
    return {
        "sample_trades": len(rows),
        "taker_buy_qty_btc": round(buy_qty, 8),
        "taker_sell_qty_btc": round(sell_qty, 8),
        "taker_buy_notional_usd": round(buy_usd, 2),
        "taker_sell_notional_usd": round(sell_usd, 2),
        "taker_delta_btc": round(buy_qty - sell_qty, 8),
        "taker_buy_sell_ratio": round(buy_qty / sell_qty, 5) if sell_qty else None,
        "first_trade_time_ms": int(rows[0]["T"]),
        "last_trade_time_ms": int(rows[-1]["T"]),
        "interpretation": "Recent public BTCUSDT taker-flow sample; not Exness order flow."
    }


def btc_market_intelligence():
    """Return independent public BTC references and derivatives/order-flow context."""
    sources = [
        _safe_source("Binance spot BTCUSDT", _binance_spot),
        _safe_source("Coinbase BTC-USD", _coinbase_spot),
        _safe_source("Kraken XBTUSD", _kraken_spot),
        _safe_source("Binance USD-M funding", _binance_funding),
        _safe_source("Binance USD-M open interest", _binance_open_interest),
        _safe_source("Binance USD-M positioning (5m)", _binance_positioning),
        _safe_source("Binance spot order book (top 20 levels)", _binance_order_book),
        _safe_source("Binance spot recent aggressor flow (up to 1000 trades)", _binance_aggressor_flow),
    ]
    prices = []
    for item in sources[:3]:
        if item["status"] == "ok":
            data = item["data"]
            prices.append((data["bid"] + data["ask"]) / 2)
    consensus = None
    if len(prices) >= 2:
        ordered = sorted(prices)
        consensus = {
            "available_sources": len(prices),
            "median_reference_price": ordered[len(ordered)//2] if len(ordered) % 2 else
                (ordered[len(ordered)//2-1] + ordered[len(ordered)//2]) / 2,
            "max_spread_percent": (max(prices) - min(prices)) / (sum(prices)/len(prices)) * 100,
            "note": "Cross-exchange BTC reference only; not an Exness BTCUSD quote."
        }
    return {
        "symbol": "BTCUSD",
        "as_of": datetime.now(timezone.utc).isoformat(),
        "sources": sources,
        "cross_exchange_check": consensus,
        "execution": "read_only_analysis_no_orders",
        "warning": "Public exchange data is not your Exness bid/ask. Basis, spread, contract, commission, slippage and execution can differ. Derivatives positioning and order-flow snapshots are context, not a directional guarantee."
    }


def market_intelligence(symbol):
    if symbol == "BTCUSD":
        return btc_market_intelligence()
    reference_symbols = {
        "XAUUSD": "XAUUSD=X", "EURUSD": "EURUSD=X", "USDJPY": "USDJPY=X",
        "GBPUSD": "GBPUSD=X", "GBPJPY": "GBPJPY=X",
        "WTI": "CL=F", "BRENT": "BZ=F", "NATGAS": "NG=F",
        "HEATINGOIL": "HO=F", "GASOLINE": "RB=F",
        "SPX": "^GSPC", "NDX": "^NDX", "DJI": "^DJI",
        "RUT": "^RUT", "DXY": "DX-Y.NYB",
    }
    if symbol == "XAUUSDT":
        return {
            "symbol": symbol,
            "status": "public_futures_reference",
            "available_reference": "Binance USD-M TradFi perpetual continuous-kline reference",
            "execution": "read_only_analysis_no_orders",
            "warning": "This is a Binance futures reference, not spot gold or an Exness CFD quote. Contract basis, trading hours, fees and liquidity may differ."
        }
    if symbol in reference_symbols:
        energy_or_index = symbol in {"WTI", "BRENT", "NATGAS", "HEATINGOIL", "GASOLINE", "SPX", "NDX", "DJI", "RUT", "DXY"}
        return {
            "symbol": symbol,
            "status": ("public_reference_mapping_not_feed_verified" if energy_or_index else "limited_free_sources"),
            "available_reference": "Yahoo Finance " + reference_symbols[symbol] + " chart reference",
            "instrument_type": ("energy front-month futures or cash-index reference" if energy_or_index else "FX/gold reference"),
            "broker_reference": "Not accessed. This public reference is not a broker quote or contract specification.",
            "execution": "read_only_analysis_no_orders",
            "warning": ("Yahoo energy/index data may be delayed or session-limited; futures rolls, cash-index methodology, contract multipliers, basis and CFD pricing differ. " if energy_or_index else "Yahoo is a public reference, not an Exness executable CFD quote. FX/gold spread, contract size, financing, currency conversion and market sessions can differ. ") + "No broker account or wallet is accessed."
        }
    raise ValueError("Unsupported symbol. Use BTCUSD, XAUUSD, XAUUSDT, EURUSD, USDJPY, GBPUSD, GBPJPY, WTI, BRENT, NATGAS, HEATINGOIL, GASOLINE, SPX, NDX, DJI, RUT or DXY.")
