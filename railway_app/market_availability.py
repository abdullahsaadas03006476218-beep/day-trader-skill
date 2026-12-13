"""Conservative interpretation of broker-reported instrument availability."""

def classify_broker_availability(trade_mode):
    """Classify only the broker's explicit trade_mode; never infer sessions."""
    raw = str(trade_mode or "").strip().lower()
    if raw in ("enabled", "trading_enabled", "trade"):
        return {
            "status": "BROKER reports ENABLED",
            "broker_trade_mode": raw,
            "can_be_considered_for_analysis": True,
            "session_inferred": False,
            "note": "The broker currently reports this instrument as enabled; this does not authorize or imply a trade.",
        }
    if raw in ("disabled", "trading_disabled", "close", "closed"):
        return {
            "status": "BROKER reports DISABLED",
            "broker_trade_mode": raw,
            "can_be_considered_for_analysis": False,
            "session_inferred": False,
            "note": "The broker currently reports this instrument as disabled. The reason and next opening time are not inferred.",
        }
    return {
        "status": "AVAILABILITY UNKNOWN",
        "broker_trade_mode": raw or None,
        "can_be_considered_for_analysis": False,
        "session_inferred": False,
        "note": "No recognized broker availability state was supplied; fail closed.",
    }
