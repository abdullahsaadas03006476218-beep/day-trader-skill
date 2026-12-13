"""Read-only multi-asset provider adapters for the Railway analysis service.

Only explicitly configured API keys are used. No broker endpoints, order APIs,
credentials, or execution methods exist in this module.
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from railway_app.universal_market_registry import (
    ASSET_CLASSES, PROVIDER_CANDIDATES, normalise_asset_class,
)

TIMEOUT_SECONDS = 8
USER_AGENT = "day-trader-market-intelligence/1.0"


def _get_json(url):
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def provider_status():
    """Return provider readiness without exposing credentials or their values."""
    requirements = {
        "twelve_data": "TWELVE_DATA_API_KEY",
        "finnhub": "FINNHUB_API_KEY",
        "databento": "DATABENTO_API_KEY",
        "fred_alfred": "FRED_API_KEY",
        "cme_market_data": "CME_MARKET_DATA_API_KEY",
    }
    result = {}
    for name, metadata in PROVIDER_CANDIDATES.items():
        variable = requirements.get(name)
        configured = bool(variable and os.environ.get(variable, "").strip())
        result[name] = {
            "role": metadata["role"],
            "asset_classes": list(metadata["asset_classes"]),
            "status": "configured_read_only" if configured else "not_configured",
            "required_variable": variable,
            "credential_value_exposed": False,
            "write_access": False,
        }
    result["cftc_cot"] = {
        "role": "public_positioning_reports",
        "asset_classes": ["futures", "commodities", "forex"],
        "status": "public_source_adapter_pending",
        "required_variable": None,
        "credential_value_exposed": False,
        "write_access": False,
    }
    result["tradingview_webhooks"] = {
        "role": "user_authorized_alert_ingestion",
        "asset_classes": list(ASSET_CLASSES),
        "status": "webhook_adapter_pending",
        "required_variable": None,
        "credential_value_exposed": False,
        "write_access": False,
    }
    return result


def coverage_report():
    statuses = provider_status()
    return {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "asset_classes": [
            {
                "asset_class": key,
                "label": value["label"],
                "examples": list(value["examples"]),
                "data_needs": list(value["data_needs"]),
                "provider_candidates": [
                    name for name, meta in PROVIDER_CANDIDATES.items()
                    if key in meta["asset_classes"]
                ],
            }
            for key, value in ASSET_CLASSES.items()
        ],
        "providers": statuses,
        "coverage_note": (
            "This is the supported target universe, not a claim that every "
            "instrument or exchange has a live feed. Only configured adapters "
            "can return observations; exchange entitlements and licensing apply."
        ),
        "analysis_only": True,
        "trade_execution": "disabled",
        "orders_placed": False,
        "exness_access": "not_used",
        "ctrader_dependency": False,
    }


def _twelve_data_quote(symbol):
    key = os.environ.get("TWELVE_DATA_API_KEY", "").strip()
    if not key:
        return None
    query = urllib.parse.urlencode({"symbol": symbol, "apikey": key})
    payload = _get_json("https://api.twelvedata.com/quote?" + query)
    if payload.get("status") == "error" or payload.get("code"):
        raise RuntimeError(str(payload.get("message", "Twelve Data quote unavailable"))[:160])
    price = payload.get("close") or payload.get("price")
    if price is None:
        raise RuntimeError("Twelve Data returned no quote price")
    return {
        "provider": "twelve_data",
        "symbol": symbol,
        "price": float(price),
        "open": _float_or_none(payload.get("open")),
        "high": _float_or_none(payload.get("high")),
        "low": _float_or_none(payload.get("low")),
        "previous_close": _float_or_none(payload.get("previous_close")),
        "volume": _float_or_none(payload.get("volume")),
        "currency": payload.get("currency"),
        "exchange": payload.get("exchange"),
        "timestamp": payload.get("datetime"),
    }


def _finnhub_quote(symbol, asset_class):
    key = os.environ.get("FINNHUB_API_KEY", "").strip()
    if not key or asset_class not in ("equities", "indices"):
        return None
    query = urllib.parse.urlencode({"symbol": symbol, "token": key})
    payload = _get_json("https://finnhub.io/api/v1/quote?" + query)
    price = payload.get("c")
    if price is None or float(price) <= 0:
        raise RuntimeError("Finnhub returned no current quote")
    return {
        "provider": "finnhub",
        "symbol": symbol,
        "price": float(price),
        "open": _float_or_none(payload.get("o")),
        "high": _float_or_none(payload.get("h")),
        "low": _float_or_none(payload.get("l")),
        "previous_close": _float_or_none(payload.get("pc")),
        "timestamp": payload.get("t"),
    }


def _float_or_none(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def read_quote(symbol, asset_class):
    """Fetch one read-only quote from configured compatible providers."""
    symbol = str(symbol).strip().upper()
    if not symbol or len(symbol) > 40 or any(c in symbol for c in "?&#"):
        raise ValueError("A valid symbol is required")
    asset_class = normalise_asset_class(asset_class)
    attempts = []
    adapters = (
        ("twelve_data", lambda: _twelve_data_quote(symbol)),
        ("finnhub", lambda: _finnhub_quote(symbol, asset_class)),
    )
    for name, adapter in adapters:
        try:
            observation = adapter()
            if observation is not None:
                return {
                    "status": "ok",
                    "asset_class": asset_class,
                    "observation": observation,
                    "as_of": datetime.now(timezone.utc).isoformat(),
                    "source_count": 1,
                    "data_quality": "single_provider_reference",
                    "analysis_only": True,
                    "trade_execution": "disabled",
                    "orders_placed": False,
                    "exness_access": "not_used",
                }
        except Exception as exc:
            attempts.append({"provider": name, "status": "unavailable",
                             "error": str(exc)[:160]})
    return {
        "status": "not_configured" if not attempts else "unavailable",
        "symbol": symbol,
        "asset_class": asset_class,
        "providers_checked": attempts,
        "message": "No configured compatible market-data provider returned a quote.",
        "decision": "WAIT",
        "trade_execution": "disabled",
        "orders_placed": False,
        "exness_access": "not_used",
    }
