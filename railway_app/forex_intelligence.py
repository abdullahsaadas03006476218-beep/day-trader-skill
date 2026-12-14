"""Forex chart-intelligence overlay built on the existing public-reference MTF feed.

This module is deliberately research-only. It does not access Exness, create orders,
or treat evidence points as calibrated probabilities.
"""
from datetime import datetime, timezone
import math

from railway_app.mtf_analysis import multi_timeframe_analysis

FOREX_SYMBOLS = ("EURUSD", "GBPUSD", "USDJPY", "GBPJPY")
FRAMES = ("4h", "1h", "15m", "5m")


def _finite_positive(frame, key):
    value = float(frame[key])
    if not math.isfinite(value) or value <= 0:
        raise ValueError("Invalid " + key)
    return value


def analyze_forex_opportunity(symbol="EURUSD", now=None, analysis_loader=None):
    """Return a ranked, fail-closed short-term forex research assessment."""
    symbol = str(symbol or "").strip().upper()
    if symbol not in FOREX_SYMBOLS:
        raise ValueError("Supported forex symbols: " + ", ".join(FOREX_SYMBOLS))
    loader = analysis_loader or multi_timeframe_analysis
    analysis = loader(symbol, now=now) if now is not None else loader(symbol)
    frames = analysis.get("timeframes") or {}
    missing = [key for key in FRAMES if key not in frames]
    if missing:
        return _wait(symbol, analysis, "INCOMPLETE_TIMEFRAMES",
                     ["Missing timeframe data: " + ", ".join(missing)])
    if analysis.get("timeframe_errors"):
        return _wait(symbol, analysis, "TIMEFRAME_DATA_ERRORS",
                     ["One or more timeframe feeds failed validation."])

    biases = {key: frames[key].get("bias") for key in FRAMES}
    direction = biases["1h"]
    if direction not in ("bullish", "bearish"):
        return _wait(symbol, analysis, "NO_DIRECTIONAL_EDGE",
                     ["1h trend is neutral; no directional candidate."])
    if biases["4h"] not in (direction, "neutral"):
        return _wait(symbol, analysis, "HIGHER_TIMEFRAME_CONFLICT",
                     ["4h context opposes the 1h direction."])
    if biases["15m"] != direction:
        return _wait(symbol, analysis, "SETUP_NOT_CONFIRMED",
                     ["15m has not confirmed the 1h direction."])
    if biases["5m"] != direction:
        return _wait(symbol, analysis, "ENTRY_NOT_CONFIRMED",
                     ["5m has not confirmed entry timing."])

    evidence, points, reasons = [], 0, []
    for key in FRAMES:
        frame = frames[key]
        close = _finite_positive(frame, "close")
        ema20 = _finite_positive(frame, "ema20")
        ema50 = _finite_positive(frame, "ema50")
        atr = _finite_positive(frame, "atr14")
        rsi = float(frame["rsi14"])
        if not math.isfinite(rsi) or not 0 <= rsi <= 100:
            return _wait(symbol, analysis, "INVALID_INDICATORS",
                         [key + " RSI is invalid."])
        aligned = (close > ema20 > ema50 and 50 <= rsi <= 70) if direction == "bullish" else (
            close < ema20 < ema50 and 30 <= rsi <= 50)
        if aligned:
            points += 15
            evidence.append(key + ": EMA20/EMA50 structure and RSI support " + direction + ".")
        else:
            reasons.append(key + " trend/momentum confirmation is incomplete.")
        if rsi >= 70 or rsi <= 30:
            reasons.append(key + " RSI is extended; avoid chasing momentum.")
    if reasons:
        return _wait(symbol, analysis, "QUALITY_FILTER_FAILED", reasons, evidence, points)

    entry = _finite_positive(frames["5m"], "close")
    atr = _finite_positive(frames["5m"], "atr14")
    sign = 1 if direction == "bullish" else -1
    stop = entry - sign * 1.5 * atr
    target1 = entry + sign * 1.5 * atr
    target2 = entry + sign * 2.25 * atr
    # ATR-derived references are illustrative public-price levels, not executable quotes.
    return {
        "status": "RESEARCH_CANDIDATE",
        "symbol": symbol,
        "decision": "BUY_WATCH" if direction == "bullish" else "SELL_WATCH",
        "confirmed_entry": False,
        "candidate_direction": direction.upper(),
        "evidence_score": points,
        "score_max": 60,
        "score_is_probability": False,
        "score_note": "Evidence points, not a win probability or expected accuracy.",
        "timeframe_biases": biases,
        "evidence": evidence,
        "entry_reference": round(entry, 6),
        "stop_loss_reference": round(stop, 6),
        "take_profit_1_reference": round(target1, 6),
        "take_profit_2_reference": round(target2, 6),
        "risk_reward": {"tp1": 1.0, "tp2": 1.5},
        "levels_method": "5m closed-candle reference close; 1.5x ATR stop; 1R and 1.5R targets.",
        "data_providers": analysis.get("providers", {}),
        "as_of": analysis.get("as_of"),
        "limitations": [
            "Yahoo/public candles are indicative references, not broker bid/ask quotes.",
            "No consolidated spot-FX volume or global order book is available from this feed.",
            "Economic-calendar and currency-strength confirmation are not included in this release.",
            "No broker quote, spread, contract specification, fees or slippage verification is performed.",
            "A watch candidate is not an instruction to enter; wait for live broker-price confirmation."
        ],
        "analysis_only": True,
        "broker_access": "not_used",
        "exness_access": "not_used",
        "trade_execution": "disabled",
        "orders_placed": False,
    }


def _wait(symbol, analysis, status, reasons, evidence=None, points=0):
    return {
        "status": status, "symbol": symbol, "decision": "WAIT",
        "confirmed_entry": False, "candidate_direction": None,
        "evidence_score": points, "score_max": 60,
        "score_is_probability": False,
        "timeframe_biases": {key: (analysis.get("timeframes") or {}).get(key, {}).get("bias")
                             for key in FRAMES},
        "evidence": evidence or [], "reasons": reasons,
        "timeframe_errors": analysis.get("timeframe_errors", {}),
        "data_providers": analysis.get("providers", {}),
        "as_of": analysis.get("as_of"),
        "analysis_only": True, "broker_access": "not_used",
        "exness_access": "not_used", "trade_execution": "disabled",
        "orders_placed": False,
    }
