"""Research-only confluence layer for Kronos forecasts and public 5m candles.

Scores are transparent evidence points, never win probabilities or trade signals.
This module has no broker or execution dependencies and always returns WAIT.
"""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
import math
from statistics import median

MIN_BARS = 60
MIN_MOVE_PCT = 0.005


def _finite(value, label):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(label + " must be numeric.")
    if not math.isfinite(number):
        raise ValueError(label + " must be finite.")
    return number


def _stamp(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Candle timestamps must include a timezone.")
    return parsed.astimezone(timezone.utc)


def assess_research_confluence(candles, forecast, now=None):
    """Combine candle trend, Kronos direction, forecast envelope and volatility."""
    if not isinstance(candles, list) or len(candles) < MIN_BARS:
        return _wait("INSUFFICIENT_HISTORY", ["At least 60 closed 5m candles are required."])
    if not isinstance(forecast, dict) or forecast.get("status") != "FORECAST_ONLY":
        return _wait("FORECAST_UNAVAILABLE", ["A validated Kronos forecast is required."])

    normalized = []
    previous = None
    try:
        for row in candles:
            if not isinstance(row, dict):
                raise ValueError("Each candle must be an object.")
            stamp = _stamp(row.get("time"))
            values = {key: _finite(row.get(key), key) for key in ("open", "high", "low", "close")}
            if min(values.values()) <= 0:
                raise ValueError("OHLC values must be positive.")
            if values["high"] < max(values["open"], values["close"], values["low"]):
                raise ValueError("Candle high bound is invalid.")
            if values["low"] > min(values["open"], values["close"]):
                raise ValueError("Candle low bound is invalid.")
            if int(stamp.timestamp()) % 300:
                raise ValueError("Candle timestamps must align to 5m boundaries.")
            if previous is not None and stamp <= previous:
                raise ValueError("Candles must be strictly chronological.")
            if stamp + timedelta(minutes=5) > (now or datetime.now(timezone.utc)):
                raise ValueError("The final candle is not confirmed closed.")
            previous = stamp
            normalized.append({**values, "time": stamp})
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        return _wait("INVALID_INPUT", [str(exc)[:180]])

    closes = [row["close"] for row in normalized]
    last = closes[-1]
    momentum_12 = (last / closes[-13] - 1.0) * 100.0
    momentum_48 = (last / closes[-49] - 1.0) * 100.0
    ranges = []
    previous_close = None
    for row in normalized:
        true_range = max(
            row["high"] - row["low"],
            abs(row["high"] - previous_close) if previous_close is not None else 0.0,
            abs(row["low"] - previous_close) if previous_close is not None else 0.0,
        )
        ranges.append(true_range)
        previous_close = row["close"]
    atr_14 = sum(ranges[-14:]) / 14.0
    atr_pct = atr_14 / last * 100.0
    rolling_atr_pct = [
        (sum(ranges[index - 13:index + 1]) / 14.0) / closes[index] * 100.0
        for index in range(max(13, len(closes) - 30), len(closes))
    ]
    baseline_atr = median(rolling_atr_pct) if rolling_atr_pct else atr_pct
    volatility_ratio = atr_pct / baseline_atr if baseline_atr > 0 else None
    if volatility_ratio is None:
        volatility_regime = "UNKNOWN"
    elif volatility_ratio >= 1.5:
        volatility_regime = "ELEVATED"
    elif volatility_ratio <= 0.7:
        volatility_regime = "QUIET"
    else:
        volatility_regime = "NORMAL"

    observed = _finite(forecast.get("last_observed_close"), "last_observed_close")
    projected = _finite(forecast.get("forecast_close"), "forecast_close")
    if observed <= 0 or abs(observed - last) / last > 0.002:
        return _wait("FORECAST_INPUT_MISMATCH", ["Kronos observed close does not match the latest input candle."])
    forecast_return = (projected / observed - 1.0) * 100.0
    envelope_high = _finite(forecast.get("forecast_high_envelope"), "forecast_high_envelope")
    envelope_low = _finite(forecast.get("forecast_low_envelope"), "forecast_low_envelope")
    if envelope_low <= 0 or envelope_high < envelope_low:
        return _wait("INVALID_FORECAST_ENVELOPE", ["Kronos forecast envelope is invalid."])
    envelope_width_pct = (envelope_high - envelope_low) / observed * 100.0

    trend_sign = 1 if momentum_12 > MIN_MOVE_PCT and momentum_48 > MIN_MOVE_PCT else (
        -1 if momentum_12 < -MIN_MOVE_PCT and momentum_48 < -MIN_MOVE_PCT else 0
    )
    forecast_sign = 1 if forecast_return > MIN_MOVE_PCT else (
        -1 if forecast_return < -MIN_MOVE_PCT else 0
    )
    points = 25  # Validated, closed, correctly ordered OHLC history and matching model input.
    evidence = ["Closed 5m OHLC history passed structural validation.",
                "Kronos forecast close matches the latest observed input close."]
    reasons = []
    if trend_sign:
        points += 20
        evidence.append("12-bar and 48-bar momentum agree directionally.")
    else:
        reasons.append("Short- and medium-lookback momentum is mixed or too small.")
    if forecast_sign and forecast_sign == trend_sign:
        points += 25
        evidence.append("Kronos projected direction agrees with both momentum lookbacks.")
    else:
        reasons.append("Kronos projection does not confirm the two-lookback momentum direction.")
    if envelope_width_pct > 0 and envelope_width_pct <= max(0.05, atr_pct * 8.0):
        points += 15
        evidence.append("Forecast high/low envelope is within the broad ATR sanity bound.")
    else:
        reasons.append("Forecast envelope is unusually wide or degenerate relative to recent range.")
    if trend_sign and abs(momentum_12) >= 0.05:
        points += 15
        evidence.append("Directional momentum clears the minimum movement filter.")
    else:
        reasons.append("Directional movement is not strong enough for a higher evidence grade.")

    direction = "UPWARD_PROJECTION" if trend_sign > 0 and forecast_sign > 0 else (
        "DOWNWARD_PROJECTION" if trend_sign < 0 and forecast_sign < 0 else None
    )
    grade = "HIGH_CONFLUENCE_RESEARCH" if points >= 85 and direction else (
        "MODERATE_CONFLUENCE_RESEARCH" if points >= 65 and direction else "LOW_CONFLUENCE_RESEARCH"
    )
    return {
        "status": "ASSESSED",
        "research_confluence_score": points,
        "score_type": "EVIDENCE_POINTS_NOT_PROBABILITY",
        "grade": grade,
        "candidate_projection": direction,
        "decision": "WAIT",
        "momentum_12_bars_pct": round(momentum_12, 6),
        "momentum_48_bars_pct": round(momentum_48, 6),
        "kronos_forecast_return_pct": round(forecast_return, 6),
        "forecast_envelope_width_pct": round(envelope_width_pct, 6),
        "atr_14_pct": round(atr_pct, 6),
        "volatility_regime": volatility_regime,
        "volatility_vs_recent_median": round(volatility_ratio, 4) if volatility_ratio is not None else None,
        "evidence": evidence,
        "reasons": reasons,
        "calibration_status": "NOT_CALIBRATED_REQUIRES_SHADOW_OUTCOMES",
        "trade_execution": "disabled",
        "orders_placed": False,
        "broker_access": "not_used",
        "forecast_used_for_signal": False,
    }


def _wait(status, reasons):
    return {
        "status": status, "research_confluence_score": 0,
        "score_type": "EVIDENCE_POINTS_NOT_PROBABILITY",
        "grade": "UNRATED", "candidate_projection": None,
        "decision": "WAIT", "evidence": [], "reasons": reasons,
        "calibration_status": "NOT_CALIBRATED_REQUIRES_SHADOW_OUTCOMES",
        "trade_execution": "disabled", "orders_placed": False,
        "broker_access": "not_used", "forecast_used_for_signal": False,
    }
