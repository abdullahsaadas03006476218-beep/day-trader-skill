"""Canonical asset taxonomy for the analysis-only market intelligence layer.

Metadata only: no market-data fetches, broker connections, credentials, or execution.
"""
from __future__ import annotations

from typing import Any

ASSET_CLASSES: dict[str, dict[str, Any]] = {
    "equities": {"label": "Listed equities", "examples": ["AAPL", "MSFT"], "data_needs": ["quotes", "ohlcv", "corporate_actions", "fundamentals", "news"]},
    "etfs": {"label": "Exchange-traded funds", "examples": ["SPY", "QQQ"], "data_needs": ["quotes", "ohlcv", "holdings", "fundamentals"]},
    "forex": {"label": "Foreign exchange", "examples": ["EURUSD", "USDJPY"], "data_needs": ["bid_ask", "ohlcv", "sessions", "rates"]},
    "commodities": {"label": "Commodities", "examples": ["XAUUSD", "WTI"], "data_needs": ["spot_reference", "ohlcv", "futures_curve", "positioning"]},
    "futures": {"label": "Exchange-traded futures", "examples": ["ES", "NQ", "GC", "CL"], "data_needs": ["contract_specs", "ohlcv", "order_book", "expiry_roll"]},
    "options": {"label": "Listed options", "examples": ["equity_options", "index_options", "futures_options"], "data_needs": ["chains", "implied_volatility", "greeks", "open_interest"]},
    "crypto": {"label": "Digital assets", "examples": ["BTCUSD", "ETHUSD"], "data_needs": ["venue_quotes", "ohlcv", "funding", "open_interest"]},
    "indices": {"label": "Market indices", "examples": ["SPX", "NDX", "DXY"], "data_needs": ["index_level", "ohlcv", "constituents"]},
    "rates_bonds": {"label": "Rates and fixed income", "examples": ["UST2Y", "UST10Y"], "data_needs": ["yield_curve", "macro_releases", "bond_reference"]},
}

PROVIDER_CANDIDATES: dict[str, dict[str, Any]] = {
    "twelve_data": {"role": "broad_market_candidate", "asset_classes": ["equities", "etfs", "forex", "crypto"], "status": "not_connected"},
    "finnhub": {"role": "equities_quote_candidate", "asset_classes": ["equities"], "status": "not_connected"},
    "databento": {"role": "institutional_venue_data_candidate", "asset_classes": ["equities", "futures", "options", "indices"], "status": "not_connected"},
    "cme_market_data": {"role": "official_exchange_data_candidate", "asset_classes": ["futures", "options", "indices"], "status": "not_connected"},
    "fred_alfred": {"role": "macro_and_rates_reference", "asset_classes": ["rates_bonds", "forex", "equities", "commodities"], "status": "not_connected"},
    "cftc_cot": {"role": "public_positioning_reports", "asset_classes": ["futures", "commodities", "forex"], "status": "not_connected"},
    "tradingview_webhooks": {"role": "user_authorized_alert_ingestion", "asset_classes": list(ASSET_CLASSES), "status": "not_connected"},
    "biquote_catalog": {"role": "dynamic_instrument_discovery_only", "asset_classes": ["forex", "equities", "crypto", "indices", "commodities"], "status": "catalogue_adapter_added"},
    "trading_economics": {"role": "macro_calendar_news_and_indicators_candidate", "asset_classes": ["forex", "equities", "commodities", "indices", "rates_bonds"], "status": "not_connected"},
    "itick": {"role": "multi_asset_quotes_bars_depth_and_news_candidate", "asset_classes": ["equities", "forex", "indices", "crypto", "futures", "etfs"], "status": "not_connected"},
    "siftingio": {"role": "cross_market_data_and_us_fundamentals_candidate", "asset_classes": ["equities", "forex", "crypto", "commodities"], "status": "not_connected"},
}

ANALYSIS_ONLY_POLICY = {
    "enabled": True,
    "decision_labels": ["BUY", "SELL", "WAIT"],
    "execution": "DISABLED",
    "order_submission": False,
    "copy_execution": False,
    "broker_write_access": False,
    "exness_integration": "OUT_OF_SCOPE_UNTOUCHED",
    "ctrader_dependency": False,
}


def normalise_asset_class(value: str) -> str:
    """Return a canonical asset class or raise ValueError for unknown input."""
    key = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "stock": "equities", "stocks": "equities", "share": "equities",
        "fx": "forex", "currencies": "forex", "currency": "forex",
        "fund": "etfs", "funds": "etfs", "commodity": "commodities",
        "future": "futures", "option": "options", "digital_assets": "crypto",
        "cryptocurrency": "crypto", "index": "indices", "bonds": "rates_bonds",
        "fixed_income": "rates_bonds", "interest_rates": "rates_bonds",
    }
    canonical = aliases.get(key, key)
    if canonical not in ASSET_CLASSES:
        raise ValueError(f"Unsupported asset class: {value}")
    return canonical


def describe_coverage(asset_class: str) -> dict[str, Any]:
    """Describe intended coverage without implying a feed is connected."""
    canonical = normalise_asset_class(asset_class)
    item = ASSET_CLASSES[canonical]
    candidates = [
        name for name, provider in PROVIDER_CANDIDATES.items()
        if canonical in provider["asset_classes"]
    ]
    return {
        "asset_class": canonical,
        "label": item["label"],
        "examples": list(item["examples"]),
        "data_needs": list(item["data_needs"]),
        "provider_candidates": candidates,
        "feed_status": "not_connected",
        "analysis_only": True,
        "execution": "DISABLED",
    }
