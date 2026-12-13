"""Free public market intelligence with explicit provenance and fail-closed quality gates.

Crypto quotes are cross-checked across independent public venues. ECB FX rates are
daily reference observations only, never intraday/executable quotes. No broker
credentials, order endpoints, or execution methods exist here.
"""
from __future__ import annotations

import csv
import io
import json
import statistics
import urllib.parse
import urllib.request
from datetime import datetime, timezone

TIMEOUT_SECONDS = 8
HEADERS = {"User-Agent": "day-trader-free-market-intelligence/1.0", "Accept": "application/json"}
CRYPTO_PAIRS = {
    "BTCUSD": {"binance": "BTCUSDT", "coinbase": "BTC-USD", "kraken": "XBTUSD"},
    "ETHUSD": {"binance": "ETHUSDT", "coinbase": "ETH-USD", "kraken": "ETHUSD"},
}
ECB_PAIRS = {"EURUSD", "USDJPY", "GBPJPY", "EURGBP", "EURJPY", "GBPUSD"}


def _get_json(url):
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def _get_text(url):
    request = urllib.request.Request(url, headers={**HEADERS, "Accept": "text/csv"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return response.read().decode("utf-8")


def _mid(bid, ask):
    bid, ask = float(bid), float(ask)
    if bid <= 0 or ask < bid:
        raise ValueError("Invalid or crossed bid/ask")
    return (bid + ask) / 2.0


def _crypto_observation(venue, symbol):
    pair = CRYPTO_PAIRS[symbol][venue]
    if venue == "binance":
        data = _get_json("https://data-api.binance.vision/api/v3/ticker/bookTicker?" +
                         urllib.parse.urlencode({"symbol": pair}))
        bid, ask = float(data["bidPrice"]), float(data["askPrice"])
        exchange_time = None
    elif venue == "coinbase":
        data = _get_json("https://api.exchange.coinbase.com/products/" + pair + "/ticker")
        bid, ask = float(data["bid"]), float(data["ask"])
        exchange_time = data.get("time")
    else:
        data = _get_json("https://api.kraken.com/0/public/Ticker?" +
                         urllib.parse.urlencode({"pair": pair}))
        if data.get("error"):
            raise RuntimeError("; ".join(data["error"]))
        ticker = next(iter(data["result"].values()))
        bid, ask = float(ticker["b"][0]), float(ticker["a"][0])
        exchange_time = None
    return {"venue": venue, "bid": bid, "ask": ask, "mid": _mid(bid, ask),
            "exchange_timestamp": exchange_time}


def crypto_consensus(symbol):
    """Return a cross-venue reference; fewer than two agreeing venues means WAIT."""
    symbol = str(symbol or "").strip().upper()
    if symbol not in CRYPTO_PAIRS:
        raise ValueError("Free cross-venue crypto coverage currently supports BTCUSD and ETHUSD.")
    received_at = datetime.now(timezone.utc)
    observations, errors = [], []
    for venue in ("binance", "coinbase", "kraken"):
        try:
            observations.append(_crypto_observation(venue, symbol))
        except Exception as exc:
            errors.append({"venue": venue, "status": "unavailable", "error": str(exc)[:160]})
    mids = [item["mid"] for item in observations]
    dispersion_pct = ((max(mids) - min(mids)) / statistics.median(mids) * 100.0) if len(mids) >= 2 else None
    quality_pass = len(mids) >= 2 and dispersion_pct <= 0.50
    return {
        "symbol": symbol, "asset_class": "crypto", "status": "ok" if quality_pass else "degraded",
        "decision": "WAIT" if not quality_pass else "REFERENCE_ONLY",
        "reference_mid": round(statistics.median(mids), 8) if mids else None,
        "source_count": len(observations), "required_source_count": 2,
        "dispersion_pct": round(dispersion_pct, 5) if dispersion_pct is not None else None,
        "dispersion_limit_pct": 0.50, "observations": observations, "source_errors": errors,
        "received_at": received_at.isoformat(),
        "timestamp_semantics": "received_at is local fetch time; venue event timestamps are included only when supplied.",
        "data_quality": "PASS" if quality_pass else "FAIL",
        "limitations": ["Cross-exchange spot reference, not an Exness CFD quote.",
                        "No derivatives, funding, contract specifications, spread costs or slippage are implied.",
                        "Reference-only output cannot authorize a trade."],
        "analysis_only": True, "trade_execution": "disabled", "orders_placed": False,
        "exness_access": "not_used",
    }


def _ecb_rate_per_eur(currency):
    url = ("https://data-api.ecb.europa.eu/service/data/EXR/D." +
           currency + ".EUR.SP00.A?format=csvdata&lastNObservations=1")
    rows = list(csv.DictReader(io.StringIO(_get_text(url))))
    if not rows:
        raise RuntimeError("ECB returned no observation for " + currency)
    row = rows[-1]
    return {"currency": currency, "rate_per_eur": float(row["OBS_VALUE"]),
            "date": row["TIME_PERIOD"], "source": "European Central Bank daily reference rate"}


def ecb_fx_reference(symbol):
    """Daily ECB reference only. Always WAIT; not a live quote or entry price."""
    symbol = str(symbol or "").strip().upper()
    if symbol not in ECB_PAIRS:
        raise ValueError("Unsupported ECB reference pair.")
    base, quote = symbol[:3], symbol[3:]
    received_at = datetime.now(timezone.utc)
    try:
        base_rate = 1.0 if base == "EUR" else _ecb_rate_per_eur(base)
        quote_rate = 1.0 if quote == "EUR" else _ecb_rate_per_eur(quote)
        base_value = 1.0 if base == "EUR" else base_rate["rate_per_eur"]
        quote_value = 1.0 if quote == "EUR" else quote_rate["rate_per_eur"]
        dates = [v["date"] for v in (base_rate, quote_rate) if isinstance(v, dict)]
        same_date = len(set(dates)) <= 1
        value = quote_value / base_value
        return {"symbol": symbol, "asset_class": "forex", "status": "reference_only",
                "decision": "WAIT", "reference_rate": round(value, 8),
                "reference_date": min(dates) if dates else None,
                "same_reference_date": same_date,
                "sources": [v for v in (base_rate, quote_rate) if isinstance(v, dict)],
                "received_at": received_at.isoformat(),
                "data_quality": "PASS" if same_date else "DEGRADED",
                "limitations": ["ECB rates are daily reference observations, not live FX prices.",
                                "No intraday signal, executable bid/ask, spread or broker contract data."],
                "analysis_only": True, "trade_execution": "disabled", "orders_placed": False,
                "exness_access": "not_used"}
    except Exception as exc:
        return {"symbol": symbol, "asset_class": "forex", "status": "unavailable",
                "decision": "WAIT", "data_quality": "FAIL", "error": str(exc)[:160],
                "analysis_only": True, "trade_execution": "disabled", "orders_placed": False,
                "exness_access": "not_used"}


def free_source_coverage():
    return {
        "budget": "USD 0; no paid subscriptions or API keys required for listed public endpoints",
        "crypto": {"status": "public_exchange_adapters", "symbols": sorted(CRYPTO_PAIRS),
                   "venues": ["Binance public spot", "Coinbase Exchange public spot", "Kraken public spot"],
                   "minimum_independent_sources": 2, "maximum_mid_dispersion_pct": 0.50},
        "forex": {"status": "daily_reference_only", "provider": "European Central Bank",
                  "pairs": sorted(ECB_PAIRS), "live_intraday": False},
        "historical_crypto": {
            "status": "cross_venue_reference_bars",
            "symbols": ["BTCUSD", "ETHUSD"],
            "venues": ["Binance spot", "Coinbase Exchange spot", "Kraken spot"],
            "intervals": ["1m", "5m", "15m", "1h", "4h", "1d"],
            "minimum_common_closed_bars": 60,
            "maximum_bars": 300,
            "maximum_close_dispersion_pct": 0.50,
            "note": "4h bars use Binance and Kraken; Coinbase has no native 4h candle interval.",
        },
        "equities_etfs_futures_options_commodities": {
            "status": "no_verified_universal_free_live_feed",
            "policy": "Use existing source-specific research adapters only; mark unavailable where no verified free feed exists."},
        "historical_and_macro": {"status": "separate_validation_required",
                                 "policy": "Do not mix daily macro/reference data with intraday candles."},
        "quality_policy": "No signal from a single source, stale data, conflicting venues, or missing broker cost/specification evidence.",
        "analysis_only": True, "trade_execution": "disabled", "orders_placed": False,
        "exness_access": "not_used",
    }


def read_free_reference(symbol, asset_class):
    asset_class = str(asset_class or "").strip().lower()
    symbol = str(symbol or "").strip().upper()
    if asset_class == "crypto":
        return crypto_consensus(symbol)
    if asset_class == "forex":
        return ecb_fx_reference(symbol)
    return {"symbol": symbol, "asset_class": asset_class, "status": "unsupported_free_live_source",
            "decision": "WAIT", "data_quality": "FAIL",
            "message": "No verified free public live source is configured for this asset class.",
            "trade_execution": "disabled", "orders_placed": False, "exness_access": "not_used"}
