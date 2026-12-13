"""Conservative evidence grading for multi-timeframe candidates.

Scores are evidence points, not probabilities or win-rate estimates. This module
never authorizes broker execution; missing broker verification always means WAIT.
"""
from datetime import datetime, timezone

REQUIRED_FRAMES = ("4h", "1h", "15m", "5m")
MAX_CANDLE_AGE_SECONDS = {"4h": 4 * 60 * 60 * 3, "1h": 60 * 60 * 3,
                          "15m": 15 * 60 * 3, "5m": 5 * 60 * 3}


def _parse_time(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def grade_signal_quality(mtf_payload, now=None, broker_quote_verified=False,
                         contract_spec_verified=False):
    """Grade evidence without presenting a score as a probability."""
    now = now or datetime.now(timezone.utc)
    reasons, evidence = [], []
    frames = mtf_payload.get("timeframes", {}) if isinstance(mtf_payload, dict) else {}
    if not isinstance(frames, dict) or any(key not in frames for key in REQUIRED_FRAMES):
        return _wait("INCOMPLETE_TIMEFRAMES", ["All four closed timeframes are required."], 0)

    biases = [frames[key].get("bias") for key in REQUIRED_FRAMES]
    if biases[0] not in ("bullish", "bearish") or len(set(biases)) != 1:
        return _wait("TIMEFRAME_CONFLICT", ["4h, 1h, 15m and 5m must agree directionally."], 0)

    direction = biases[0]
    points = 0
    evidence.append("All four timeframes agree: " + direction + ".")
    points += 30

    for key in REQUIRED_FRAMES:
        frame = frames[key]
        try:
            age = (now - _parse_time(frame["as_of"])).total_seconds()
            if age < -MAX_CANDLE_AGE_SECONDS[key] or age > MAX_CANDLE_AGE_SECONDS[key]:
                reasons.append(key + " candle is stale or timestamp-invalid.")
        except (KeyError, TypeError, ValueError):
            reasons.append(key + " candle timestamp is missing or invalid.")
        try:
            close, ema20, ema50, rsi, atr = (
                float(frame["close"]), float(frame["ema20"]), float(frame["ema50"]),
                float(frame["rsi14"]), float(frame["atr14"]))
            if min(close, ema20, ema50, atr) <= 0 or not 0 <= rsi <= 100:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            reasons.append(key + " indicator values are missing or invalid.")
            continue
        if direction == "bullish":
            valid = close > ema20 > ema50 and 50 <= rsi <= 70
        else:
            valid = close < ema20 < ema50 and 30 <= rsi <= 50
        if valid:
            points += 10
            evidence.append(key + " trend structure and RSI support the direction.")
        else:
            reasons.append(key + " trend or RSI confirmation is weak/overextended.")

    if reasons:
        return _wait("QUALITY_FILTER_FAILED", reasons, points, evidence, direction)

    if not broker_quote_verified:
        reasons.append("A fresh Exness bid/ask quote has not been verified by this signal request.")
    if not contract_spec_verified:
        reasons.append("The exact Exness contract specification has not been verified by this signal request.")
    if not broker_quote_verified or not contract_spec_verified:
        return _wait("BROKER_VERIFICATION_REQUIRED", reasons, points, evidence, direction)

    # This layer deliberately remains a candidate filter, not an order generator.
    return {
        "signal": "WAIT",
        "candidate_direction": direction.upper(),
        "quality_status": "HIGH_EVIDENCE_CANDIDATE",
        "evidence_score": points,
        "score_is_probability": False,
        "score_note": "Evidence points only; not a calibrated win probability or accuracy estimate.",
        "evidence": evidence,
        "reasons": ["Broker verification passed, but this endpoint does not generate executable entries or orders."],
        "trade_execution": "disabled",
        "orders_placed": False,
    }


def _wait(status, reasons, points, evidence=None, direction=None, frames=None):
    return {
        "signal": "WAIT",
        "candidate_direction": direction.upper() if direction in ("bullish", "bearish") else None,
        "quality_status": status,
        "evidence_score": points,
        "score_is_probability": False,
        "score_note": "Evidence points only; not a calibrated win probability or accuracy estimate.",
        "evidence": evidence or [],
        "reasons": reasons,
        "trade_execution": "disabled",
        "orders_placed": False,
    }
