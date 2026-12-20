"""Conservative evidence grading for multi-timeframe candidates.

Scores are evidence points, not probabilities or win-rate estimates. This module
never authorizes broker execution; missing broker verification always means WAIT.
"""
from datetime import datetime, timezone
import math

REQUIRED_FRAMES = ("4h", "1h", "15m", "5m")
# A closed candle can age by one interval before its successor closes.
# Allow one additional interval for transport/refresh jitter, not three.
MAX_CANDLE_AGE_SECONDS = {"4h": 4 * 60 * 60 + 60, "1h": 60 * 60 + 60,
                          "15m": 15 * 60 + 60, "5m": 5 * 60 + 60}


def _parse_time(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Candle timestamps must include an explicit timezone.")
    return parsed.astimezone(timezone.utc)


def grade_signal_quality(mtf_payload, now=None, broker_quote_verified=False,
                         contract_spec_verified=False):
    """Grade evidence without presenting a score as a probability."""
    now = now or datetime.now(timezone.utc)
    reasons, evidence = [], []
    frames = mtf_payload.get("timeframes", {}) if isinstance(mtf_payload, dict) else {}
    if not isinstance(frames, dict) or any(key not in frames for key in REQUIRED_FRAMES):
        return _wait("INCOMPLETE_TIMEFRAMES", ["All four closed timeframes are required."], 0)

    biases = {key: frames[key].get("bias") for key in REQUIRED_FRAMES}
    direction = biases["1h"]
    if direction not in ("bullish", "bearish"):
        return _wait("TIMEFRAME_CONFLICT", ["1h must establish a bullish or bearish direction."], 0)
    if biases["4h"] not in (direction, "neutral"):
        return _wait("TIMEFRAME_CONFLICT", ["4h context opposes the 1h direction."], 0, direction=direction, frames=frames)
    if biases["15m"] != direction:
        return _wait("SETUP_NOT_CONFIRMED", ["15m has not confirmed the 1h directional setup."], 0, direction=direction, frames=frames)
    if biases["5m"] != direction:
        return _wait("ENTRY_NOT_CONFIRMED", ["5m has not confirmed entry timing."], 0, direction=direction, frames=frames)

    points = 30
    evidence.append("1h establishes " + direction + " direction; 4h is " + biases["4h"] + ".")
    evidence.append("15m setup and 5m entry timing confirm the direction.")

    for key in REQUIRED_FRAMES:
        frame = frames[key]
        try:
            age = (now - _parse_time(frame["as_of"])).total_seconds()
            if age < -60 or age > MAX_CANDLE_AGE_SECONDS[key]:
                reasons.append(key + " candle is stale, future-dated or timestamp-invalid.")
        except (KeyError, TypeError, ValueError):
            reasons.append(key + " candle timestamp is missing or invalid.")
        try:
            close, ema20, ema50, rsi, atr = (
                float(frame["close"]), float(frame["ema20"]), float(frame["ema50"]),
                float(frame["rsi14"]), float(frame["atr14"]))
            adx = float(frame["adx14"])
            plus_di = float(frame["plus_di14"])
            minus_di = float(frame["minus_di14"])
            if min(close, ema20, ema50, atr) <= 0 or not 0 <= rsi <= 100:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            reasons.append(key + " indicator values are missing or invalid.")
            continue
        if key == "4h" and biases[key] == "neutral":
            # Neutral higher-timeframe context is acceptable, but an opposing
            # 4h trend is not. Still validate the candle and indicator payload.
            points += 5
            evidence.append("4h context is neutral; no higher-timeframe opposition.")
            continue
        if direction == "bullish":
            ema_valid = close > ema20 > ema50
            rsi_low, rsi_high = 50.0, 70.0
        else:
            ema_valid = close < ema20 < ema50
            rsi_low, rsi_high = 30.0, 50.0
        rsi_valid = rsi_low <= rsi <= rsi_high
        if not ema_valid:
            reasons.append(key + " EMA structure failed: expected close/EMA20/EMA50 ordering for " + direction + ".")
        if rsi < rsi_low:
            reasons.append(key + " RSI below directional band: " + str(round(rsi, 2)) +
                           " is below " + str(int(rsi_low)) + " (weak/oversold).")
        elif rsi > rsi_high:
            reasons.append(key + " RSI above directional band: " + str(round(rsi, 2)) +
                           " is above " + str(int(rsi_high)) + " (overextended).")
        di_valid = plus_di > minus_di if direction == "bullish" else minus_di > plus_di
        adx_floor = 18.0 if key in ("4h", "1h") else 15.0
        adx_valid = adx >= adx_floor and di_valid
        if not adx_valid:
            reasons.append(key + " ADX/DI confirmation failed: ADX " + str(round(adx, 2)) +
                           " (minimum " + str(int(adx_floor)) + ") and directional DI must agree.")
        if ema_valid and rsi_valid and adx_valid:
            points += 10
            evidence.append(key + " EMA, RSI and ADX/DI support the direction.")

    if reasons:
        valid_reference_data = not any(
            ("stale" in reason.lower() or "timestamp" in reason.lower()
             or "missing or invalid" in reason.lower())
            for reason in reasons
        )
        return _wait("QUALITY_FILTER_FAILED", reasons, points, evidence,
                     direction if valid_reference_data else None,
                     frames if valid_reference_data else None)

    if not broker_quote_verified:
        reasons.append("A fresh Exness bid/ask quote has not been verified by this signal request.")
    if not contract_spec_verified:
        reasons.append("The exact Exness contract specification has not been verified by this signal request.")
    if not broker_quote_verified or not contract_spec_verified:
        return _wait("BROKER_VERIFICATION_REQUIRED", reasons, points, evidence, direction, frames)

    # This layer deliberately remains a candidate filter, not an order generator.
    return {
        "signal": "WAIT",
        "candidate_direction": direction.upper(),
        "quality_status": "HIGH_EVIDENCE_CANDIDATE",
        "evidence_score": points,
        "score_is_probability": False,
        "score_note": "Evidence points only; not a calibrated win probability or accuracy estimate.",
        "candidate_signal": "BUY" if direction == "bullish" else "SELL",
        "reference_levels": _reference_levels(direction, frames),
        "evidence": evidence,
        "reasons": ["Broker verification passed, but this endpoint does not generate executable entries or orders."],
        "trade_execution": "disabled",
        "orders_placed": False,
    }


def _reference_levels(direction, frames):
    """Indicative levels from the latest closed public-reference 5m candle only."""
    if direction not in ("bullish", "bearish") or not isinstance(frames, dict):
        return None
    frame = frames.get("5m") or {}
    try:
        entry, atr = float(frame["close"]), float(frame["atr14"])
        if not (entry > 0 and atr > 0 and math.isfinite(entry) and math.isfinite(atr)):
            return None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    distance = atr * 1.5
    sign = 1.0 if direction == "bullish" else -1.0
    return {
        "candidate": direction.upper(),
        "entry_reference": round(entry, 8),
        "stop_loss_reference": round(entry - sign * distance, 8),
        "take_profit_1_reference": round(entry + sign * distance, 8),
        "take_profit_2_reference": round(entry + sign * distance * 1.5, 8),
        "take_profit_3_reference": round(entry + sign * distance * 2.0, 8),
        "take_profit_reference": round(entry + sign * distance * 1.5, 8),
        "risk_reward": {"tp1": 1.0, "tp2": 1.5, "tp3": 2.0},
        "method": "latest closed 5m reference close; 1.5x ATR stop; targets at 1R, 1.5R and 2R",
        "source": "public_reference_candles",
        "as_of": frame.get("as_of"),
        "status": "RESEARCH_ONLY_NOT_EXECUTABLE",
        "warning": "Not an Exness quote or executable price. Verify current broker bid/ask, contract size, spread, fees and slippage independently before any decision."
    }

def _wait(status, reasons, points, evidence=None, direction=None, frames=None):
    candidate = direction.upper() if direction in ("bullish", "bearish") else None
    return {
        "signal": "WAIT",
        "candidate_direction": candidate,
        "candidate_signal": "WAIT",
        "reference_levels": _reference_levels(direction, frames or {}),
        "quality_status": status,
        "evidence_score": points,
        "score_is_probability": False,
        "score_note": "Evidence points only; not a calibrated win probability or accuracy estimate.",
        "evidence": evidence or [],
        "reasons": reasons,
        "trade_execution": "disabled",
        "orders_placed": False,
    }
