"""Fail-closed copy-trading intelligence. No broker execution or platform scraping."""
from datetime import datetime, timezone

MAX_SIGNAL_AGE_SECONDS = 180
MIN_TRACK_RECORD_DAYS = 90
MIN_CLOSED_TRADES = 100
MIN_PROFIT_FACTOR = 1.20
MAX_DRAWDOWN_PCT = 15.0
MAX_RISK_PER_TRADE_PCT = 1.0
MIN_PROVIDER_SCORE = 65
MIN_CONSENSUS_PROVIDERS = 2


def _number(value, name):
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ValueError("%s must be numeric" % name)
    if result != result or result in (float("inf"), float("-inf")):
        raise ValueError("%s must be finite" % name)
    return result


def _timestamp(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp is required")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def assess_provider(provider):
    """Score a provider only when independently supplied performance facts pass gates."""
    if not isinstance(provider, dict):
        raise ValueError("each provider must be an object")
    required = ("provider_id", "verified_live", "track_record_days", "closed_trades",
                "profit_factor", "max_drawdown_pct", "avg_r_multiple",
                "max_risk_per_trade_pct", "martingale", "grid")
    missing = [key for key in required if key not in provider]
    if missing:
        return {"provider_id": str(provider.get("provider_id", "unknown")),
                "metrics_passed": False, "verification_status": "not_independently_verified", "score": 0, "reasons": ["Missing fields: " + ", ".join(missing)]}
    pid = str(provider["provider_id"]).strip()
    if not pid:
        raise ValueError("provider_id cannot be empty")
    reasons = []
    days = _number(provider["track_record_days"], "track_record_days")
    trades = _number(provider["closed_trades"], "closed_trades")
    pf = _number(provider["profit_factor"], "profit_factor")
    dd = _number(provider["max_drawdown_pct"], "max_drawdown_pct")
    avg_r = _number(provider["avg_r_multiple"], "avg_r_multiple")
    risk = _number(provider["max_risk_per_trade_pct"], "max_risk_per_trade_pct")
    if provider["verified_live"] is not True:
        reasons.append("Live track record is not independently verified.")
    if days < MIN_TRACK_RECORD_DAYS:
        reasons.append("Track record is shorter than 90 days.")
    if trades < MIN_CLOSED_TRADES:
        reasons.append("Fewer than 100 closed trades.")
    if pf < MIN_PROFIT_FACTOR:
        reasons.append("Profit factor is below 1.20.")
    if dd < 0 or dd > MAX_DRAWDOWN_PCT:
        reasons.append("Maximum drawdown is invalid or exceeds 15%.")
    if avg_r <= 0:
        reasons.append("Average R multiple is not positive.")
    if risk <= 0 or risk > MAX_RISK_PER_TRADE_PCT:
        reasons.append("Per-trade risk is invalid or exceeds 1%.")
    if provider["martingale"] is True:
        reasons.append("Martingale sizing detected.")
    if provider["grid"] is True:
        reasons.append("Grid strategy detected.")
    if any(type(provider[k]) is not bool for k in ("verified_live", "martingale", "grid")):
        reasons.append("Boolean verification and strategy flags must be explicit.")
    score = 0
    if not reasons:
        score = 35
        score += min(20, max(0, (pf - 1.0) * 20))
        score += min(15, max(0, (MAX_DRAWDOWN_PCT - dd) * 1.0))
        score += min(10, max(0, avg_r * 10))
        score += min(10, max(0, (days - 90) / 30))
        score += min(10, max(0, (trades - 100) / 50))
        score = round(min(100, score), 2)
    eligible = not reasons and score >= MIN_PROVIDER_SCORE
    if not eligible and not reasons:
        reasons.append("Provider score is below the eligibility threshold.")
    return {"provider_id": pid, "metrics_passed": eligible, "verification_status": "not_independently_verified", "score": score, "reasons": reasons,
            "metrics": {"track_record_days": days, "closed_trades": int(trades),
                        "profit_factor": pf, "max_drawdown_pct": dd,
                        "avg_r_multiple": avg_r, "max_risk_per_trade_pct": risk}}


def evaluate_copy_consensus(payload, now=None):
    """Evaluate supplied provider stats and recent signals; never sends or copies orders."""
    if not isinstance(payload, dict):
        raise ValueError("request body must be a JSON object")
    providers = payload.get("providers", [])
    signals = payload.get("signals", [])
    if not isinstance(providers, list) or not isinstance(signals, list):
        raise ValueError("providers and signals must be arrays")
    if len(providers) > 100 or len(signals) > 500:
        raise ValueError("request exceeds provider or signal limit")
    assessed = [assess_provider(item) for item in providers]
    eligible = {item["provider_id"]: item for item in assessed if item["metrics_passed"]}
    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    groups = {}
    rejected = []
    for signal in signals:
        if not isinstance(signal, dict):
            rejected.append("A signal was not an object.")
            continue
        pid = str(signal.get("provider_id", "")).strip()
        symbol = str(signal.get("symbol", "")).upper().strip()
        side = str(signal.get("side", "")).upper().strip()
        if pid not in eligible:
            rejected.append("Signal from an ineligible or unknown provider was ignored.")
            continue
        if not symbol or side not in ("BUY", "SELL"):
            rejected.append("Signal with invalid symbol or side was ignored.")
            continue
        try:
            stamp = _timestamp(signal.get("timestamp"))
            age = (clock.astimezone(timezone.utc) - stamp).total_seconds()
        except (ValueError, TypeError):
            rejected.append("Signal with invalid timestamp was ignored.")
            continue
        if age < -30 or age > MAX_SIGNAL_AGE_SECONDS:
            rejected.append("Stale or future-dated signal was ignored.")
            continue
        try:
            entry = _number(signal.get("entry"), "entry")
            stop = _number(signal.get("stop_loss"), "stop_loss")
            target = _number(signal.get("take_profit"), "take_profit")
        except ValueError:
            rejected.append("Signal with missing or invalid entry/stop/target was ignored.")
            continue
        if entry <= 0 or stop <= 0 or target <= 0:
            rejected.append("Signal with non-positive prices was ignored.")
            continue
        valid_geometry = (side == "BUY" and stop < entry < target) or (side == "SELL" and target < entry < stop)
        if not valid_geometry:
            rejected.append("Signal with inconsistent stop/target geometry was ignored.")
            continue
        risk_distance = abs(entry - stop)
        reward_distance = abs(target - entry)
        rr = reward_distance / risk_distance
        if rr < 1.5:
            rejected.append("Signal below 1.5 reward-to-risk was ignored.")
            continue
        key = (symbol, side)
        groups.setdefault(key, {})[pid] = {"provider_id": pid, "entry": entry,
                                           "stop_loss": stop, "take_profit": target,
                                           "reward_to_risk": round(rr, 3), "age_seconds": round(age, 1)}
    ranked = sorted(
        [{"symbol": key[0], "side": key[1], "provider_count": len(items),
          "providers": list(items.values()),
          "average_provider_score": round(sum(eligible[x]["score"] for x in items) / len(items), 2)}
         for key, items in groups.items()],
        key=lambda item: (item["provider_count"], item["average_provider_score"]), reverse=True)
    winner = ranked[0] if ranked else None
    candidate_direction = None
    if winner and winner["provider_count"] >= MIN_CONSENSUS_PROVIDERS:
        conflicting = any(item["symbol"] == winner["symbol"] and item["side"] != winner["side"]
                          and item["provider_count"] >= MIN_CONSENSUS_PROVIDERS for item in ranked)
        if not conflicting:
            candidate_direction = winner["side"]
        reason = ("Conflicting provider directions." if conflicting else
                  "Provider consensus is only a research candidate. Platform identity and performance are not independently verified by a live adapter.")
    else:
        reason = "Insufficient fresh agreement from at least two metrics-qualified providers."
    return {"decision": "WAIT", "candidate_direction": candidate_direction,
            "copy_signal_status": "RESEARCH_ONLY_SOURCE_NOT_VERIFIED",
            "consensus": winner, "provider_assessments": assessed,
            "rejected_signal_reasons": rejected[:30],
            "minimum_consensus_providers": MIN_CONSENSUS_PROVIDERS,
            "signal_execution": "disabled", "trade_execution": "disabled",
            "orders_placed": False, "exness_access": "not_used",
            "warning": reason + " No copy signal is approved; historical performance is not a win probability."}
