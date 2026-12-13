"""Read-only broker readiness diagnostics; never treats manual data as verified."""
from datetime import datetime, timezone

SUPPORTED = ("BTCUSD", "XAUUSD", "EURUSD", "USDJPY", "GBPJPY")


def broker_readiness_diagnostics(symbol):
    symbol = str(symbol or "").strip().upper()
    if symbol not in SUPPORTED:
        raise ValueError("Use BTCUSD, XAUUSD, EURUSD, USDJPY or GBPJPY.")

    required = [
        {"field": "bid", "purpose": "Current executable broker bid"},
        {"field": "ask", "purpose": "Current executable broker ask"},
        {"field": "quote_timestamp", "purpose": "Prove quote freshness"},
        {"field": "quote_source", "purpose": "Identify Exness account/instrument source"},
        {"field": "contract_size", "purpose": "Broker's exact contract multiplier"},
        {"field": "min_volume", "purpose": "Broker minimum order volume"},
        {"field": "volume_step", "purpose": "Broker volume increment"},
        {"field": "tick_size", "purpose": "Minimum price increment"},
        {"field": "tick_value_or_pnl_rule", "purpose": "Exact USD P/L convention"},
        {"field": "trading_status", "purpose": "Confirm instrument is currently tradable"},
        {"field": "commission_and_fee_schedule", "purpose": "Round-trip cost calculation"},
    ]
    return {
        "symbol": symbol,
        "status": "NOT_READY",
        "decision": "NO TRADE",
        "missing_or_unverified": required,
        "required_quote_checks": [
            "bid and ask are positive finite numbers with ask >= bid",
            "quote timestamp is timezone-aware and within the configured freshness window",
            "quote is explicitly sourced from the user's Exness account/instrument, not a public spot feed",
        ],
        "required_contract_checks": [
            "contract and P/L conventions match the exact Exness symbol",
            "minimum volume and volume step are confirmed from current broker metadata",
            "instrument trading status is enabled at the time of review",
        ],
        "safe_data_paths": [
            "Use a supported read-only Exness connection directly inside the same Railway service, if the broker provides one and the user explicitly configures it.",
            "Otherwise inspect the current quote and instrument specification in Exness and treat any manually supplied snapshot as operator-attested diagnostic data only.",
        ],
        "manual_snapshot_policy": "Manually entered or pasted values are never marked broker_verified and cannot unlock a trade.",
        "risk_policy": {"max_planned_loss_usd": 0.50, "manual_only": True},
        "broker_quote_verified": False,
        "contract_spec_verified": False,
        "trade_execution": "disabled",
        "orders_placed": False,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
