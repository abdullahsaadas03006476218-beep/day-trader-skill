"""Fail-closed quality classification for public market reference feeds.

This does not validate broker quotes, contract specifications, or trade risk.
"""
MAX_BTC_REFERENCE_DISPERSION_PERCENT = 0.25
MIN_BTC_SPOT_SOURCES = 2


def assess_public_feed_quality(symbol, payload):
    symbol = str(symbol or "").strip().upper()
    if symbol not in ("BTCUSD", "XAUUSD", "EURUSD", "USDJPY", "GBPJPY"):
        raise ValueError("Use BTCUSD, XAUUSD, EURUSD, USDJPY or GBPJPY.")
    if not isinstance(payload, dict) or payload.get("symbol") != symbol:
        return {
            "symbol": symbol,
            "quality": "UNAVAILABLE",
            "usable_for_reference_context": False,
            "trade_decision": "NO TRADE",
            "reasons": ["Missing or mismatched market-data payload."],
            "broker_quote_verified": False,
            "trade_execution": "disabled",
        }

    if symbol != "BTCUSD":
        return {
            "symbol": symbol,
            "quality": "LIMITED_REFERENCE",
            "usable_for_reference_context": bool(payload.get("available_reference")),
            "trade_decision": "NO TRADE",
            "reasons": [
                "Only a single public Yahoo reference adapter is available; independent cross-source validation is absent.",
                "Public reference data is not a verified Exness bid/ask quote.",
            ],
            "broker_quote_verified": False,
            "trade_execution": "disabled",
        }

    sources = payload.get("sources", [])
    spot_names = {
        "Binance spot BTCUSDT",
        "Coinbase BTC-USD",
        "Kraken XBTUSD",
    }
    available = [
        item for item in sources
        if isinstance(item, dict)
        and item.get("source") in spot_names
        and item.get("status") == "ok"
        and isinstance(item.get("data"), dict)
    ]
    dispersion = None
    cross = payload.get("cross_exchange_check")
    if isinstance(cross, dict):
        try:
            dispersion = float(cross["max_spread_percent"])
        except (KeyError, TypeError, ValueError):
            dispersion = None

    reasons = []
    if len(available) < MIN_BTC_SPOT_SOURCES:
        reasons.append("Fewer than two independent BTC spot references are available.")
    if dispersion is None:
        reasons.append("Cross-exchange price dispersion could not be calculated.")
    elif dispersion > MAX_BTC_REFERENCE_DISPERSION_PERCENT:
        reasons.append("Cross-exchange price dispersion exceeds the 0.25% quality threshold.")

    passed = not reasons
    return {
        "symbol": symbol,
        "quality": "REFERENCE_OK" if passed else "DEGRADED",
        "usable_for_reference_context": passed,
        "available_spot_sources": len(available),
        "max_reference_dispersion_percent": dispersion,
        "dispersion_threshold_percent": MAX_BTC_REFERENCE_DISPERSION_PERCENT,
        "trade_decision": "NO TRADE",
        "reasons": reasons or [
            "Independent public spot references agree within the configured threshold.",
            "This is reference-feed quality only, not broker verification or a trade signal.",
        ],
        "broker_quote_verified": False,
        "contract_spec_verified": False,
        "trade_execution": "disabled",
    }
