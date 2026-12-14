"""Read-only dynamic instrument discovery from the public BiQuote catalogue.

The catalogue is a discovery source, not a broker contract list or proof of a
tradeable instrument. No order, account, or broker-write APIs are used.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE_URL = "https://biquote.io/api"
TIMEOUT_SECONDS = 12
MAX_RESULTS = 500
TYPE_MAP = {
    "forex": "forex",
    "stock": "equities",
    "crypto": "crypto",
    "index": "indices",
    "commodity": "commodities",
    "commodities": "commodities",
    "etf": "etfs",
    "future": "futures",
    "futures": "futures",
    "option": "options",
    "bond": "rates_bonds",
}
SYMBOL_RE = re.compile(r"^[A-Z0-9._:/-]{1,40}$")


def _get_json(url):
    request = urllib.request.Request(
        url, headers={"User-Agent": "day-trader-market-universe/1.0",
                      "Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def _rows(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("items", "symbols", "data", "results"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    raise RuntimeError("Instrument catalogue returned an unrecognized response shape.")


def discover_instruments(asset_class=None, query=None, limit=100):
    """Discover instruments with recent catalogue activity; never implies tradeability."""
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        raise ValueError("limit must be an integer")
    if not 1 <= limit <= MAX_RESULTS:
        raise ValueError("limit must be between 1 and 500")

    wanted = str(asset_class or "").strip().lower().replace("-", "_")
    aliases = {"stocks": "equities", "stock": "equities", "fx": "forex",
               "indices": "indices", "index": "indices", "commodity": "commodities",
               "digital_assets": "crypto"}
    wanted = aliases.get(wanted, wanted)
    allowed = {"forex", "equities", "crypto", "indices", "commodities",
               "etfs", "futures", "options", "rates_bonds"}
    if wanted and wanted not in allowed:
        raise ValueError("Unsupported asset_class filter")

    search = str(query or "").strip()
    if len(search) > 80:
        raise ValueError("query must be 80 characters or fewer")
    if search:
        params = urllib.parse.urlencode({"q": search, "limit": min(limit, 200)})
        url = BASE_URL + "/symbols/search?" + params
    else:
        params = urllib.parse.urlencode({"quotedWithinDays": 7})
        url = BASE_URL + "/symbols?" + params

    try:
        raw = _rows(_get_json(url))
    except Exception as exc:
        return {
            "status": "UNAVAILABLE", "instruments": [], "count": 0,
            "provider": "BiQuote public instrument catalogue",
            "error": (type(exc).__name__ + ": " + str(exc))[:180],
            "decision": "WAIT", "analysis_only": True,
            "trade_execution": "disabled", "orders_placed": False,
            "exness_access": "not_used",
        }

    instruments = []
    seen = set()
    for row in raw:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("name") or row.get("symbol") or "").strip().upper()
        if not SYMBOL_RE.fullmatch(symbol) or symbol in seen:
            continue
        raw_type = str(row.get("type") or "").strip().lower()
        canonical = TYPE_MAP.get(raw_type, "other")
        if wanted and canonical != wanted:
            continue
        seen.add(symbol)
        instruments.append({
            "symbol": symbol,
            "description": str(row.get("description") or "")[:160],
            "asset_class": canonical,
            "exchange": str(row.get("exchange") or "")[:80],
            "catalogue_source": str(row.get("source") or "")[:40],
        })
        if len(instruments) >= limit:
            break

    return {
        "status": "OK" if instruments else "EMPTY",
        "provider": "BiQuote public instrument catalogue",
        "catalogue_as_of": datetime.now(timezone.utc).isoformat(),
        "requested_asset_class": wanted or None,
        "query": search or None,
        "count": len(instruments),
        "instruments": instruments,
        "catalogue_note": (
            "Discovery only. A listed symbol may be inactive, delayed, unavailable "
            "on the user's broker, or have different contract specifications. "
            "Verify live quote freshness, venue, contract terms and costs separately."
        ),
        "analysis_only": True,
        "trade_execution": "disabled",
        "orders_placed": False,
        "exness_access": "not_used",
    }
