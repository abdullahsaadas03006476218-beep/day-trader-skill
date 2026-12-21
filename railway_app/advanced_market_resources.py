"""Advanced public market intelligence for AB ALVI ULTIMATE.

Read-only research adapter. Uses public Binance Spot/Futures endpoints for BTCUSDT
derivatives and order-book context, plus FRED public CSV observations and Yahoo's
GC=F futures reference for gold macro context. Never connects to a broker or trades.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

UA = "AB-ALVI-ULTIMATE/1.0 (read-only market research)"
BINANCE_SPOT = "https://api.binance.com"
BINANCE_FUTURES = "https://fapi.binance.com"
FRED_GRAPH = "https://fred.stlouisfed.org/graph/fredgraph.csv"
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/GC=F"


def _get_json(url: str, timeout: int = 12):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _get_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read().decode("utf-8")


def _safe_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite numeric value")
    return number


def _binance_endpoint(path: str, params: dict | None = None, futures: bool = False):
    base = BINANCE_FUTURES if futures else BINANCE_SPOT
    query = urllib.parse.urlencode(params or {})
    return _get_json(base + path + (("?" + query) if query else ""))


def btc_derivatives(symbol: str = "BTCUSDT") -> dict:
    """Collect independent public derivatives and liquidity observations."""
    if symbol != "BTCUSDT":
        raise ValueError("Only BTCUSDT is enabled for this adapter.")
    results = {}
    failures = {}
    calls = {
        "open_interest": ("/fapi/v1/openInterest", {"symbol": symbol}, True),
        "premium_index": ("/fapi/v1/premiumIndex", {"symbol": symbol}, True),
        "funding_history": ("/fapi/v1/fundingRate", {"symbol": symbol, "limit": 3}, True),
        "global_long_short": ("/futures/data/globalLongShortAccountRatio",
                              {"symbol": symbol, "period": "5m", "limit": 3}, True),
        "taker_buy_sell": ("/futures/data/takerlongshortRatio",
                           {"symbol": symbol, "period": "5m", "limit": 3}, True),
        "spot_order_book": ("/api/v3/depth", {"symbol": symbol, "limit": 100}, False),
    }
    for name, (path, params, is_futures) in calls.items():
        try:
            results[name] = _binance_endpoint(path, params, is_futures)
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError, KeyError) as exc:
            failures[name] = type(exc).__name__ + ": " + str(exc)[:160]

    normalized = {"symbol": symbol, "source": "Binance public Spot + USD-M Futures",
                 "as_of_utc": datetime.now(timezone.utc).isoformat(),
                 "metrics": {}, "source_failures": failures}
    oi = results.get("open_interest")
    if isinstance(oi, dict) and "openInterest" in oi:
        normalized["metrics"]["open_interest_contracts"] = _safe_float(oi["openInterest"])
        normalized["metrics"]["open_interest_timestamp_ms"] = oi.get("time")
    premium = results.get("premium_index")
    if isinstance(premium, dict):
        for key, out in (("markPrice", "mark_price"), ("indexPrice", "index_price"),
                         ("lastFundingRate", "current_funding_rate"),
                         ("nextFundingTime", "next_funding_time_ms")):
            if premium.get(key) is not None:
                normalized["metrics"][out] = _safe_float(premium[key]) if key not in ("nextFundingTime",) else int(premium[key])
    history = results.get("funding_history")
    if isinstance(history, list) and history:
        normalized["metrics"]["recent_funding_history"] = [
            {"funding_rate": _safe_float(x["fundingRate"]), "funding_time_ms": int(x["fundingTime"])}
            for x in history if "fundingRate" in x and "fundingTime" in x
        ]
    for source, output in (("global_long_short", "global_long_short_ratio"),
                           ("taker_buy_sell", "taker_buy_sell_ratio")):
        rows = results.get(source)
        if isinstance(rows, list) and rows:
            normalized["metrics"][output] = [
                {k: _safe_float(row[k]) for k in row if k in ("longShortRatio", "buySellRatio", "buyVol", "sellVol")}
                | {"timestamp_ms": int(row["timestamp"])}
                for row in rows if "timestamp" in row
            ]
    book = results.get("spot_order_book")
    if isinstance(book, dict) and isinstance(book.get("bids"), list) and isinstance(book.get("asks"), list):
        bids = sum(_safe_float(x[1]) for x in book["bids"][:20])
        asks = sum(_safe_float(x[1]) for x in book["asks"][:20])
        total = bids + asks
        normalized["metrics"]["spot_depth_top20_base_qty"] = {"bid": bids, "ask": asks}
        normalized["metrics"]["spot_depth_imbalance"] = round((bids - asks) / total, 6) if total else None
        normalized["metrics"]["spot_order_book_last_update_id"] = book.get("lastUpdateId")
    normalized["quality"] = "PARTIAL" if failures else "PASS"
    normalized["interpretation_note"] = (
        "These are exchange-specific observations, not a directional signal. "
        "Do not infer price direction from a single metric; align with closed candles, "
        "cross-venue data, spread, volatility and news."
    )
    normalized["trade_execution"] = "disabled"
    normalized["orders_placed"] = False
    return normalized


def fred_latest(series_id: str) -> dict:
    """Read latest non-missing FRED observation from its public graph CSV."""
    url = FRED_GRAPH + "?" + urllib.parse.urlencode({"id": series_id})
    rows = list(csv.DictReader(io.StringIO(_get_text(url))))
    for row in reversed(rows):
        value = (row.get(series_id) or "").strip()
        if value and value != ".":
            return {"series": series_id, "date": row.get("observation_date"),
                    "value": _safe_float(value), "source": "FRED public graph CSV"}
    raise RuntimeError("No usable FRED observations for " + series_id)


def gold_macro_context() -> dict:
    """Gold context only: futures reference + dollar and Treasury yield backdrop."""
    context = {"instrument": "XAUUSD", "gold_futures_reference": "COMEX GC=F",
               "macro": {}, "source_failures": {}, "note":
               "GC=F is a COMEX futures reference, not an Exness XAUUSD quote. "
               "FRED yields and broad dollar index are context, not gold entry prices."}
    try:
        payload = _get_json(YAHOO_CHART + "?range=5d&interval=1d")
        result = payload["chart"]["result"][0]
        quote = result["indicators"]["quote"][0]
        idx = next(i for i in range(len(result["timestamp"]) - 1, -1, -1)
                   if quote["close"][i] is not None)
        context["gold_futures_reference"] = {
            "symbol": "GC=F", "close": _safe_float(quote["close"][idx]),
            "timestamp_utc": datetime.fromtimestamp(result["timestamp"][idx], timezone.utc).isoformat(),
            "provider": "Yahoo Finance COMEX gold futures reference"
        }
    except Exception as exc:
        context["source_failures"]["GC=F"] = type(exc).__name__ + ": " + str(exc)[:160]
    for series in ("DGS10", "DFII10", "DTWEXBGS"):
        try:
            context["macro"][series] = fred_latest(series)
        except Exception as exc:
            context["source_failures"][series] = type(exc).__name__ + ": " + str(exc)[:160]
    context["quality"] = "PASS" if len(context["macro"]) == 3 and "GC=F" not in context["source_failures"] else "PARTIAL"
    context["trade_execution"] = "disabled"
    context["orders_placed"] = False
    return context


def build_report(symbol: str = "BTCUSDT") -> dict:
    report = {"system": "AB ALVI ULTIMATE", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
              "btc_derivatives": None, "gold_macro_context": None,
              "safety": {"analysis_only": True, "exness_access": "not_used",
                         "orders_placed": False, "max_planned_loss_usd": 0.50}}
    if symbol == "BTCUSDT":
        report["btc_derivatives"] = btc_derivatives(symbol)
    elif symbol == "XAUUSD":
        report["gold_macro_context"] = gold_macro_context()
    else:
        raise ValueError("Choose BTCUSDT or XAUUSD.")
    return report


def main():
    parser = argparse.ArgumentParser(description="AB ALVI ULTIMATE advanced read-only market resources")
    parser.add_argument("--symbol", choices=("BTCUSDT", "XAUUSD"), default="BTCUSDT")
    parser.add_argument("--pretty", action="store_true")
    args = parser.parse_args()
    try:
        report = build_report(args.symbol)
        print(json.dumps(report, indent=2 if args.pretty else None, sort_keys=True))
    except Exception as exc:
        print(json.dumps({"status": "BLOCKED", "error": type(exc).__name__ + ": " + str(exc),
                          "trade_execution": "disabled", "orders_placed": False}))
        raise SystemExit(2)


if __name__ == "__main__":
    main()
