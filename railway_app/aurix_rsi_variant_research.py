"""Research-only comparison of RSI and bearish pullback variants.

Production signal rules are not imported or changed here. All variants share the
same normalized candles, closed-bar timestamps, chronological OOS folds, entry
assumption, stop/target construction, and conservative exit simulation.
"""
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
import math

from railway_app.aurix_replay import (
    COST_SENSITIVITY_R, _coverage_audit, _fx_market_open, _normalize_frames,
    _parse_time, _stats,
)
from railway_app.mtf_analysis import TIMEFRAMES, _ema, _timeframe_snapshot
from railway_app.signal_quality import _reference_levels, grade_signal_quality

RESEARCH_VERSION = "AURIX_RSI_VARIANT_RESEARCH_V2"
MINIMUM_RISK_FRACTION = 1e-6


def _has_irregular_gap(gap_prefix, count, window):
    """Return True when the requested trailing candle window has a timestamp gap."""
    if count < window or count > len(gap_prefix):
        return True
    return (gap_prefix[count - 1] - gap_prefix[count - window]) > 0


def _risk_distance_is_valid(entry, stop):
    """Reject near-zero stop distances that create meaningless R multiples."""
    risk = abs(float(entry) - float(stop))
    minimum = max(abs(float(entry)) * MINIMUM_RISK_FRACTION, 1e-8)
    return math.isfinite(risk) and risk >= minimum
VARIANTS = ("CUTLER_BASELINE", "WILDER_RSI", "BEARISH_PULLBACK")


def _wilder_rsi(closes, period=14):
    """Standard Wilder RSI seeded with the first period of close-to-close moves."""
    if len(closes) <= period:
        raise ValueError("Wilder RSI requires more than period closed prices.")
    changes = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for index in range(period, len(changes)):
        avg_gain = ((period - 1) * avg_gain + gains[index]) / period
        avg_loss = ((period - 1) * avg_loss + losses[index]) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


def _with_wilder_bias(snapshot, candles):
    closes = [float(row["close"]) for row in candles]
    rsi = _wilder_rsi(closes)
    result = dict(snapshot)
    result["rsi14"] = round(rsi, 2)
    if result["close"] > result["ema20"] > result["ema50"] and rsi >= 52:
        result["bias"] = "bullish"
    elif result["close"] < result["ema20"] < result["ema50"] and rsi <= 48:
        result["bias"] = "bearish"
    else:
        result["bias"] = "neutral"
    result["rsi_method"] = "WILDER"
    return result


def _pullback_bearish(snapshot, available):
    """A fixed bearish continuation definition; all inputs are closed bars."""
    try:
        h1, h4, m15, m5 = (snapshot[key] for key in ("1h", "4h", "15m", "5m"))
        rows15, rows5 = available["15m"], available["5m"]
        if len(rows15) < 21 or len(rows5) < 2:
            return False, "PULLBACK_HISTORY_INSUFFICIENT"
        c15 = [float(row["close"]) for row in rows15]
        ema20_prev = _ema(c15[-21:-1], 20)
        prior_close_15 = c15[-2]
        current_15 = rows15[-1]
        high15, close15 = float(current_15["high"]), float(current_15["close"])
        c5 = float(rows5[-1]["close"])
        prior_low_5 = float(rows5[-2]["low"])
        # 1h establishes bearish structure; 4h may be bearish or non-opposing.
        h1_ok = h1["close"] < h1["ema20"] < h1["ema50"] and h1["rsi14"] <= 60
        h4_opposes = h4["close"] > h4["ema20"] > h4["ema50"]
        # 15m pulls back to EMA20 from below and closes back under it within a bearish EMA stack.
        m15_ok = (
            m15["ema20"] < m15["ema50"]
            and high15 >= m15["ema20"]
            and close15 < m15["ema20"]
            and prior_close_15 >= ema20_prev
            and 35 <= m15["rsi14"] <= 65
        )
        # 5m confirms renewed downside with a close below the prior closed-bar low.
        m5_ok = (
            m5["close"] < m5["ema20"] < m5["ema50"]
            and c5 < prior_low_5
            and m5["rsi14"] <= 55
        )
        if not h1_ok:
            return False, "BEARISH_1H_STRUCTURE_NOT_CONFIRMED"
        if h4_opposes:
            return False, "4H_CONTEXT_OPPOSES_BEARISH_SETUP"
        if not m15_ok:
            return False, "15M_PULLBACK_REJECTION_NOT_CONFIRMED"
        if not m5_ok:
            return False, "5M_DOWNSIDE_BREAK_NOT_CONFIRMED"
        return True, "PULLBACK_SELL_CONFIRMED"
    except (KeyError, TypeError, ValueError, IndexError):
        return False, "PULLBACK_INPUT_INVALID"


def _decision(variant, snapshot, available, decision_time):
    if variant == "BEARISH_PULLBACK":
        passed, reason = _pullback_bearish(snapshot, available)
        if not passed:
            return None, reason
        levels = _reference_levels("bearish", snapshot)
        return (("SELL", levels), "PULLBACK_SELL_CONFIRMED") if levels else (None, "REFERENCE_LEVELS_UNAVAILABLE")
    quality = grade_signal_quality(
        {"timeframes": snapshot}, now=decision_time,
        broker_quote_verified=False, contract_spec_verified=False,
    )
    if quality.get("quality_status") != "BROKER_VERIFICATION_REQUIRED":
        return None, quality.get("quality_status", "QUALITY_REJECTED")
    side, levels = quality.get("candidate_signal"), quality.get("reference_levels")
    if side not in ("BUY", "SELL") or not levels:
        return None, "CANDIDATE_LEVELS_UNAVAILABLE"
    return (side, levels), "TECHNICAL_FILTERS_PASSED"


def _simulate_variant(frames, five_minute, start, end, *, symbol, max_hold_bars, variant):
    trades, reasons = [], {}
    counts = {"bars_considered": 0, "data_quality_rejections": 0,
              "qualified_candidates": 0, "wait_or_no_candidate": 0,
              "bars_skipped_while_position_open": 0,
              "bars_skipped_outside_fx_session": 0}
    next_signal_index = start
    # Build closed-candle indexes once. The previous implementation rescanned
    # every historical candle for every 5m decision across all three variants,
    # producing quadratic work as the OOS window grew.
    close_times = {}
    gap_prefix = {}
    interval_seconds = dict(TIMEFRAMES)
    for interval, seconds in TIMEFRAMES:
        stamps = [_parse_time(row["time"]) for row in frames[interval]]
        close_times[interval] = [
            stamp + timedelta(seconds=seconds) for stamp in stamps
        ]
        prefix = [0]
        for pos in range(1, len(stamps)):
            irregular = (stamps[pos] - stamps[pos - 1]).total_seconds() != seconds
            prefix.append(prefix[-1] + int(irregular))
        gap_prefix[interval] = prefix

    for index in range(start, end - 1):
        if index < next_signal_index:
            counts["bars_skipped_while_position_open"] += 1
            continue
        signal_bar = five_minute[index]
        decision_time = _parse_time(signal_bar["time"]) + timedelta(minutes=5)
        if symbol in ("EURUSD", "GBPUSD", "USDJPY", "GBPJPY") and not _fx_market_open(decision_time):
            counts["bars_skipped_outside_fx_session"] += 1
            continue
        counts["bars_considered"] += 1
        snapshot, available, errors = {}, {}, {}
        for interval, seconds in TIMEFRAMES:
            frame = frames[interval]
            count = bisect_right(close_times[interval], decision_time)
            if count < 60:
                errors[interval] = "At least 60 confirmed closed candles are required."
                continue
            # The indicators only consume the latest 50 bars. Keep a 60-bar
            # validation window while preserving the original full-history
            # continuity rejection for crypto via the prefix counter.
            first = max(0, count - 60)
            rows = frame[first:count]
            available[interval] = rows
            try:
                if symbol in ("BTCUSD", "ETHUSD") and _has_irregular_gap(gap_prefix[interval], count, 60):
                    raise ValueError("Continuous crypto timeframe contains missing or irregular candle intervals.")
                snap = _timeframe_snapshot(rows, seconds, decision_time,
                                           require_continuity=False)
                if variant == "WILDER_RSI":
                    snap = _with_wilder_bias(snap, rows)
                snapshot[interval] = snap
            except (KeyError, TypeError, ValueError) as exc:
                errors[interval] = str(exc)[:160]
        if errors or len(snapshot) != 4:
            counts["data_quality_rejections"] += 1
            counts["wait_or_no_candidate"] += 1
            for interval, message in errors.items():
                key = interval + ": " + message
                reasons[key] = reasons.get(key, 0) + 1
            continue
        candidate, reason = _decision(variant, snapshot, available, decision_time)
        if candidate is None:
            counts["wait_or_no_candidate"] += 1
            reasons[reason] = reasons.get(reason, 0) + 1
            continue
        side, levels = candidate
        counts["qualified_candidates"] += 1
        entry_index = index + 1
        if entry_index >= end:
            continue
        entry = float(five_minute[entry_index]["open"])
        stop = float(levels["stop_loss_reference"])
        target = float(levels["take_profit_reference"])
        risk = abs(entry - stop)
        if not _risk_distance_is_valid(entry, stop):
            counts["wait_or_no_candidate"] += 1
            reasons["RISK_DISTANCE_BELOW_MINIMUM"] = reasons.get("RISK_DISTANCE_BELOW_MINIMUM", 0) + 1
            continue
        last_index = min(end - 1, entry_index + max_hold_bars - 1)
        exit_price = exit_reason = exit_index = None
        for j in range(entry_index, last_index + 1):
            bar = five_minute[j]
            o, h, l = float(bar["open"]), float(bar["high"]), float(bar["low"])
            if side == "BUY":
                if l <= stop:
                    exit_price, exit_reason = (min(o, stop) if o < stop else stop), "stop"
                elif h >= target:
                    exit_price, exit_reason = target, "target"
            else:
                if h >= stop:
                    exit_price, exit_reason = (max(o, stop) if o > stop else stop), "stop"
                elif l <= target:
                    exit_price, exit_reason = target, "target"
            if exit_reason:
                exit_index = j
                break
        if exit_price is None:
            exit_index, exit_price, exit_reason = last_index, float(five_minute[last_index]["close"]), "time_or_fold_end"
        direction = 1.0 if side == "BUY" else -1.0
        trades.append({
            "variant": variant, "symbol": symbol, "side": side,
            "signal_time": signal_bar["time"], "entry_time": five_minute[entry_index]["time"],
            "exit_time": five_minute[exit_index]["time"],
            "entry_reference": round(entry, 8), "stop_reference": round(stop, 8),
            "target_reference": round(target, 8), "exit_reference": round(exit_price, 8),
            "exit_reason": exit_reason, "gross_r": round(direction * (exit_price - entry) / risk, 6),
            "costs_included": False, "broker_quote_verified": False,
        })
        next_signal_index = exit_index + 1
    return trades, counts, reasons


def run_aurix_rsi_variant_research(candles_by_timeframe, *, symbol, as_of=None,
                                   folds=4, initial_train_fraction=0.50,
                                   max_hold_bars=24):
    """Compare fixed variants on identical chronological OOS partitions."""
    symbol = str(symbol or "").strip().upper()
    if symbol not in ("BTCUSD", "ETHUSD", "XAUUSD", "XAUUSDT", "EURUSD", "GBPUSD", "USDJPY", "GBPJPY"):
        raise ValueError("Unsupported AURIX research symbol.")
    if isinstance(folds, bool) or not isinstance(folds, int) or not 2 <= folds <= 6:
        raise ValueError("folds must be an integer from 2 to 6.")
    fraction = float(initial_train_fraction)
    if not math.isfinite(fraction) or not 0.5 <= fraction <= 0.8:
        raise ValueError("initial_train_fraction must be between 0.5 and 0.8.")
    if isinstance(max_hold_bars, bool) or not isinstance(max_hold_bars, int) or not 1 <= max_hold_bars <= 288:
        raise ValueError("max_hold_bars must be an integer from 1 to 288.")
    as_of = as_of or datetime.now(timezone.utc)
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware.")
    frames = _normalize_frames(candles_by_timeframe, as_of.astimezone(timezone.utc))
    five = frames["5m"]
    if len(five) < 160:
        raise ValueError("At least 160 confirmed 5m candles are required.")
    first_test = max(60, int(len(five) * fraction))
    remaining = len(five) - first_test
    if remaining < folds * 10:
        raise ValueError("Insufficient 5m candles for at least 10 test bars per fold.")
    bounds = [first_test] + [first_test + remaining * i // folds for i in range(1, folds + 1)]
    results = {}
    for variant in VARIANTS:
        fold_reports, all_trades = [], []
        for fold_index in range(folds):
            start, end = bounds[fold_index], bounds[fold_index + 1]
            trades, counts, reasons = _simulate_variant(
                frames, five, start, end, symbol=symbol,
                max_hold_bars=max_hold_bars, variant=variant,
            )
            all_trades.extend(trades)
            fold_reports.append({
                "fold": fold_index + 1, "oos_bars": end - start,
                "oos_start": five[start]["time"], "oos_end": five[end - 1]["time"],
                "counts": counts, "rejection_reasons": reasons,
                "gross_oos": _stats(trades, 0.0),
                "cost_sensitivity": {str(cost): _stats(trades, cost) for cost in COST_SENSITIVITY_R},
                "trades": trades,
            })
        results[variant] = {
            "folds": fold_reports, "closed_oos_trades": len(all_trades),
            "aggregate_gross": _stats(all_trades, 0.0),
            "aggregate_cost_sensitivity": {
                str(cost): _stats(all_trades, cost) for cost in COST_SENSITIVITY_R
            },
            "qualified_candidates": sum(f["counts"]["qualified_candidates"] for f in fold_reports),
            "data_quality_rejections": sum(f["counts"]["data_quality_rejections"] for f in fold_reports),
            "sample_status": "INSUFFICIENT_FOR_EDGE_CLAIM" if len(all_trades) < 100 else "INITIAL_RESEARCH_SAMPLE_ONLY",
        }
    return {
        "status": "AURIX_RSI_VARIANT_RESEARCH_COMPLETE",
        "research_version": RESEARCH_VERSION,
        "symbol": symbol,
        "variants": results,
        "comparison_controls": {
            "same_normalized_candles": True, "same_oos_fold_boundaries": True,
            "same_closed_bar_decision_timestamps": True, "same_next_5m_open_entry": True,
            "same_atr_1_5_stop_and_1_5r_target": True,
            "same_max_hold_bars": max_hold_bars,
            "same_non_overlapping_trade_policy": True,
            "same_stop_first_intrabar_collision_policy": True,
            "folds": folds, "initial_train_fraction": fraction,
            "fold_boundaries": [
                {"fold": i + 1, "oos_start": five[bounds[i]]["time"],
                 "oos_end": five[bounds[i + 1] - 1]["time"],
                 "oos_bars": bounds[i + 1] - bounds[i]}
                for i in range(folds)
            ],
        },
        "methodology": {
            "CUTLER_BASELINE": "Unmodified production RSI and grade_signal_quality rules.",
            "WILDER_RSI": "Wilder-smoothed RSI replaces only the RSI calculation; existing EMA structure, RSI thresholds and quality gates remain.",
            "BEARISH_PULLBACK": "Research-only SELL setup: bearish 1h EMA structure, non-opposing 4h context, 15m pullback that retests EMA20 and closes back below it within a bearish EMA20<EMA50 stack, and 5m close below the prior closed 5m low with bearish EMA structure.",
            "costs": "Sensitivity reserves of 0, 0.05, 0.10 and 0.20R per round trip; these are not broker cost estimates.",
            "selection": "No parameter optimization or selection on OOS folds.",
        },
        "data_source": "public_reference_ohlc_mid_only",
        "timeframe_coverage_audit": _coverage_audit(frames, five, first_test, len(five)),
        "production_rules_changed": False,
        "production_strategy_version": "AURIX_MTF_CANDIDATE_V1",
        "research_only": True, "decision": "NO TRADE",
        "trade_execution": "disabled", "orders_placed": False,
        "limitations": [
            "Public reference OHLC is not verified broker bid/ask execution data.",
            "Spread, commission, financing, swap and slippage are not validated.",
            "Results are hypothetical and may not generalize across market regimes.",
            "Small samples cannot establish a reliable edge; report confidence intervals and sample adequacy.",
            "No broker account, credentials, order API or execution interface is accessed.",
        ],
    }
