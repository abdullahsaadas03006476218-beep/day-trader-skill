"""Exact-rule AURIX four-timeframe historical replay. Research only; no broker access."""
from datetime import datetime, timedelta, timezone
from bisect import bisect_right
from zoneinfo import ZoneInfo
import math
from railway_app.mtf_analysis import TIMEFRAMES, _parse_time, _timeframe_snapshot
from railway_app.signal_quality import grade_signal_quality
from railway_app.backtest import _wilson_win_rate_interval

STRATEGY_VERSION = "AURIX_MTF_CANDIDATE_V1"
COST_SENSITIVITY_R = (0.0, 0.05, 0.10, 0.20)


_FX_SYMBOLS = frozenset(("EURUSD", "GBPUSD", "USDJPY", "GBPJPY"))
_NEW_YORK = ZoneInfo("America/New_York")


def _fx_market_open(decision_time):
    """True during the conventional FX week: Sunday 17:00 to Friday 17:00 New York."""
    local = decision_time.astimezone(_NEW_YORK)
    weekday, minute = local.weekday(), local.hour * 60 + local.minute
    if weekday == 5:  # Saturday
        return False
    if weekday == 6:  # Sunday opens at 17:00 New York
        return minute >= 17 * 60
    if weekday == 4:  # Friday closes at 17:00 New York
        return minute < 17 * 60
    return True


def _is_fx_session_closed(symbol, decision_time):
    return symbol in _FX_SYMBOLS and not _fx_market_open(decision_time)


def _normalize_frames(candles_by_timeframe, as_of):
    if not isinstance(candles_by_timeframe, dict):
        raise ValueError("candles_by_timeframe must contain 4h, 1h, 15m and 5m arrays.")
    normalized = {}
    for interval, seconds in TIMEFRAMES:
        rows = candles_by_timeframe.get(interval)
        if not isinstance(rows, list):
            raise ValueError("Missing historical " + interval + " candles.")
        clean, previous = [], None
        for row in rows:
            try:
                stamp = _parse_time(row["time"])
                values = {key: float(row[key]) for key in ("open", "high", "low", "close")}
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise ValueError("Invalid " + interval + " candle timestamp or OHLC.") from exc
            if not all(math.isfinite(v) and v > 0 for v in values.values()):
                raise ValueError(interval + " OHLC values must be finite and positive.")
            if values["high"] < max(values["open"], values["close"], values["low"]) or values["low"] > min(values["open"], values["close"]):
                raise ValueError("Invalid " + interval + " OHLC candle.")
            if previous is not None and stamp <= previous:
                raise ValueError(interval + " candles must be strictly chronological.")
            previous = stamp
            if stamp + timedelta(seconds=seconds) <= as_of:
                clean.append({"time": stamp.isoformat(), **values})
        if len(clean) < 60:
            raise ValueError(interval + " has fewer than 60 confirmed closed candles.")
        normalized[interval] = clean
    return normalized


def _bump(counter, key):
    counter[key] = counter.get(key, 0) + 1


def _has_irregular_gap(gap_prefix, end_index, window_size=60):
    """Check gaps only inside the closed-candle window used by indicators."""
    if end_index <= 1:
        return False
    first_index = max(0, end_index - window_size)
    return gap_prefix[end_index - 1] > gap_prefix[first_index]


def _merge_diagnostics(fold_results):
    merged = {
        "quality_status_counts": {},
        "rejection_reason_counts": {},
        "bias_combinations": {},
        "data_quality_errors": {},
        "qualification_funnel": {},
    }
    for fold in fold_results:
        diagnostics = fold["diagnostics"]
        for category in merged:
            for key, value in diagnostics[category].items():
                if isinstance(value, dict):
                    target = merged[category].setdefault(key, {})
                    for sub_key, sub_value in value.items():
                        target[sub_key] = target.get(sub_key, 0) + sub_value
                else:
                    merged[category][key] = merged[category].get(key, 0) + value
    return merged


def _stats(trades, cost_r):
    net = [item["gross_r"] - cost_r for item in trades]
    wins, losses = [v for v in net if v > 0], [v for v in net if v < 0]
    equity = peak = drawdown = 0.0
    for value in net:
        equity += value
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    gp, gl = sum(wins), abs(sum(losses))
    return {
        "trades": len(net), "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round(100 * len(wins) / len(net), 2) if net else 0.0,
        "win_rate_95_ci_pct": _wilson_win_rate_interval(len(wins), len(net)),
        "expectancy_net_r": round(sum(net) / len(net), 6) if net else None,
        "profit_factor": round(gp / gl, 4) if gl else (None if not gp else "infinite"),
        "max_drawdown_r": round(drawdown, 6),
        "round_trip_cost_reserve_r": cost_r,
    }


def _coverage_audit(frames, five_minute, start, end):
    """Describe timeframe coverage over the OOS window without filling missing bars."""
    oos_start = _parse_time(five_minute[start]["time"])
    oos_end = _parse_time(five_minute[end - 1]["time"]) + timedelta(minutes=5)
    result = {}
    for interval, seconds in TIMEFRAMES:
        rows = frames[interval]
        stamps = [_parse_time(row["time"]) for row in rows]
        gaps = [
            (stamps[i] - stamps[i - 1]).total_seconds()
            for i in range(1, len(stamps))
            if (stamps[i] - stamps[i - 1]).total_seconds() > seconds
        ]
        in_window = [
            stamp for stamp in stamps
            if stamp + timedelta(seconds=seconds) > oos_start and stamp < oos_end
        ]
        latest_close = stamps[-1] + timedelta(seconds=seconds)
        result[interval] = {
            "interval_seconds": seconds,
            "first_open": stamps[0].isoformat(),
            "last_open": stamps[-1].isoformat(),
            "last_close": latest_close.isoformat(),
            "candles_overlapping_oos_window": len(in_window),
            "oos_window_start": oos_start.isoformat(),
            "oos_window_end": oos_end.isoformat(),
            "largest_gap_seconds": int(max(gaps)) if gaps else 0,
            "gaps_longer_than_one_interval": len(gaps),
            "gap_classification": "observed_gap_not_assumed_market_outage",
        }
    return result


def _simulate_fold(frames, five_minute, start, end, *, symbol, max_hold_bars):
    trades = []
    counts = {"bars_considered": 0, "wait_or_no_candidate": 0,
              "data_quality_rejections": 0, "qualified_candidates": 0,
              "entries_skipped_at_fold_end": 0, "bars_skipped_while_position_open": 0,
              "bars_skipped_outside_fx_session": 0}
    diagnostics = {
        "quality_status_counts": {},
        "rejection_reason_counts": {},
        "bias_combinations": {},
        "data_quality_errors": {},
        "qualification_funnel": {
            "valid_snapshots": 0,
            "one_hour_direction_established": 0,
            "four_hour_context_accepted": 0,
            "fifteen_minute_setup_confirmed": 0,
            "five_minute_entry_confirmed": 0,
            "technical_quality_passed": 0,
        },
    }
    next_signal_index = start
    crypto = symbol in ("BTCUSD", "ETHUSD")
    # Index closed-candle times once. Repeated full-frame filtering made replay
    # quadratic in history length and prevented longer chronological tests.
    close_times = {}
    crypto_gap_prefix = {}
    for interval, seconds in TIMEFRAMES:
        stamps = [_parse_time(c["time"]) for c in frames[interval]]
        close_times[interval] = [
            stamp + timedelta(seconds=seconds) for stamp in stamps
        ]
        prefix = [0]
        for index in range(1, len(stamps)):
            is_gap = (stamps[index] - stamps[index - 1]).total_seconds() != seconds
            prefix.append(prefix[-1] + int(is_gap))
        crypto_gap_prefix[interval] = prefix
    for signal_index in range(start, end - 1):
        if signal_index < next_signal_index:
            counts["bars_skipped_while_position_open"] += 1
            continue
        signal_bar = five_minute[signal_index]
        decision_time = _parse_time(signal_bar["time"]) + timedelta(minutes=5)
        if _is_fx_session_closed(symbol, decision_time):
            counts["bars_skipped_outside_fx_session"] += 1
            continue
        counts["bars_considered"] += 1
        snapshot, errors = {}, {}
        for interval, seconds in TIMEFRAMES:
            end_index = bisect_right(close_times[interval], decision_time)
            if crypto and _has_irregular_gap(crypto_gap_prefix[interval], end_index, 60):
                errors[interval] = "Continuous crypto timeframe contains missing or irregular candle intervals."
                continue
            # Snapshot indicators only need the latest 60 closed bars. The
            # complete normalized frame remains available to the coverage audit.
            available = frames[interval][max(0, end_index - 60):end_index]
            try:
                snapshot[interval] = _timeframe_snapshot(
                    available, seconds, decision_time, require_continuity=crypto)
            except (KeyError, TypeError, ValueError) as exc:
                errors[interval] = str(exc)[:160]
        if errors or len(snapshot) != 4:
            counts["data_quality_rejections"] += 1
            counts["wait_or_no_candidate"] += 1
            if errors:
                for interval, message in errors.items():
                    _bump(diagnostics["data_quality_errors"], interval + ": " + message)
            else:
                _bump(diagnostics["data_quality_errors"], "unknown: incomplete_snapshot")
            continue
        bias_key = "|".join(interval + "=" + snapshot[interval]["bias"]
                            for interval, _ in TIMEFRAMES)
        _bump(diagnostics["bias_combinations"], bias_key)
        funnel = diagnostics["qualification_funnel"]
        funnel["valid_snapshots"] += 1
        direction = snapshot["1h"]["bias"]
        if direction in ("bullish", "bearish"):
            funnel["one_hour_direction_established"] += 1
            if snapshot["4h"]["bias"] in (direction, "neutral"):
                funnel["four_hour_context_accepted"] += 1
                if snapshot["15m"]["bias"] == direction:
                    funnel["fifteen_minute_setup_confirmed"] += 1
                    if snapshot["5m"]["bias"] == direction:
                        funnel["five_minute_entry_confirmed"] += 1
        quality = grade_signal_quality(
            {"timeframes": snapshot}, now=decision_time,
            broker_quote_verified=False, contract_spec_verified=False)
        if quality.get("quality_status") == "BROKER_VERIFICATION_REQUIRED":
            funnel["technical_quality_passed"] += 1
        # Candidate only when every technical rule passes. Broker verification
        # deliberately remains false; no execution eligibility is implied.
        quality_status = str(quality.get("quality_status") or "UNKNOWN")
        _bump(diagnostics["quality_status_counts"], quality_status)
        for reason in quality.get("reasons") or []:
            _bump(diagnostics["rejection_reason_counts"], str(reason))
        if quality_status != "BROKER_VERIFICATION_REQUIRED":
            if not quality.get("reasons"):
                _bump(diagnostics["rejection_reason_counts"], quality_status)
            counts["wait_or_no_candidate"] += 1
            continue
        direction = quality.get("candidate_direction")
        side = "BUY" if direction == "BULLISH" else "SELL" if direction == "BEARISH" else None
        levels = quality.get("reference_levels") or {}
        if side not in ("BUY", "SELL") or not levels:
            _bump(diagnostics["rejection_reason_counts"], "Candidate missing valid side or reference levels.")
            counts["wait_or_no_candidate"] += 1
            continue
        counts["qualified_candidates"] += 1
        entry_index = signal_index + 1
        if entry_index >= end:
            counts["entries_skipped_at_fold_end"] += 1
            continue
        entry = float(five_minute[entry_index]["open"])
        stop, target = float(levels["stop_loss_reference"]), float(levels["take_profit_reference"])
        risk_distance = abs(entry - stop)
        if not math.isfinite(risk_distance) or risk_distance <= 0:
            counts["wait_or_no_candidate"] += 1
            continue
        direction = 1.0 if side == "BUY" else -1.0
        last_index = min(end - 1, entry_index + max_hold_bars - 1)
        exit_price = exit_reason = exit_index = None
        for j in range(entry_index, last_index + 1):
            bar = five_minute[j]
            o, h, l = float(bar["open"]), float(bar["high"]), float(bar["low"])
            if side == "BUY":
                stop_hit, target_hit = l <= stop, h >= target
                if stop_hit:
                    exit_price, exit_reason = (min(o, stop) if o < stop else stop), "stop"
                elif target_hit:
                    exit_price, exit_reason = target, "target"
            else:
                stop_hit, target_hit = h >= stop, l <= target
                if stop_hit:
                    exit_price, exit_reason = (max(o, stop) if o > stop else stop), "stop"
                elif target_hit:
                    exit_price, exit_reason = target, "target"
            if exit_reason:
                exit_index = j
                break
        if exit_price is None:
            exit_index, exit_price, exit_reason = last_index, float(five_minute[last_index]["close"]), "time_or_fold_end"
        gross_r = direction * (exit_price - entry) / risk_distance
        trades.append({
            "strategy_version": STRATEGY_VERSION, "symbol": symbol, "side": side,
            "signal_time": signal_bar["time"], "entry_time": five_minute[entry_index]["time"],
            "exit_time": five_minute[exit_index]["time"],
            "entry_reference": round(entry, 8), "stop_reference": round(stop, 8),
            "target_reference": round(target, 8), "exit_reference": round(exit_price, 8),
            "exit_reason": exit_reason, "gross_r": round(gross_r, 6),
            "costs_included": False, "broker_quote_verified": False,
        })
        next_signal_index = exit_index + 1
    return trades, counts, diagnostics


def run_aurix_replay(candles_by_timeframe, *, symbol, as_of=None, folds=4,
                     initial_train_fraction=0.50, max_hold_bars=24):
    """Fixed-rule chronological OOS folds; no parameter fitting or selection."""
    symbol = str(symbol or "").strip().upper()
    if symbol not in ("BTCUSD", "ETHUSD", "XAUUSD", "XAUUSDT", "EURUSD", "GBPUSD", "USDJPY", "GBPJPY"):
        raise ValueError("Unsupported AURIX replay symbol.")
    if isinstance(folds, bool) or not isinstance(folds, int) or not 2 <= folds <= 6:
        raise ValueError("folds must be an integer from 2 to 6.")
    try:
        fraction = float(initial_train_fraction)
    except (TypeError, ValueError):
        raise ValueError("initial_train_fraction must be numeric.")
    if not math.isfinite(fraction) or not 0.5 <= fraction <= 0.8:
        raise ValueError("initial_train_fraction must be between 0.5 and 0.8.")
    if isinstance(max_hold_bars, bool) or not isinstance(max_hold_bars, int) or not 1 <= max_hold_bars <= 288:
        raise ValueError("max_hold_bars must be an integer from 1 to 288.")
    as_of = as_of or datetime.now(timezone.utc)
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware.")
    frames = _normalize_frames(candles_by_timeframe, as_of.astimezone(timezone.utc))
    five_minute = frames["5m"]
    if len(five_minute) < 160:
        raise ValueError("At least 160 confirmed 5m candles are required for an initial OOS replay.")
    first_test = max(60, int(len(five_minute) * fraction))
    remaining = len(five_minute) - first_test
    if remaining < folds * 10:
        raise ValueError("Insufficient 5m candles for at least 10 test bars per fold.")
    boundaries = [first_test] + [first_test + remaining * i // folds for i in range(1, folds + 1)]
    fold_results, all_trades = [], []
    for index in range(folds):
        start, end = boundaries[index], boundaries[index + 1]
        trades, counts, diagnostics = _simulate_fold(frames, five_minute, start, end,
                                                     symbol=symbol, max_hold_bars=max_hold_bars)
        all_trades.extend(trades)
        fold_results.append({
            "fold": index + 1, "training_history_bars_available": start,
            "oos_bars": end - start, "oos_start": five_minute[start]["time"],
            "oos_end": five_minute[end - 1]["time"], "counts": counts,
            "gross_oos": _stats(trades, 0.0),
            "cost_sensitivity": {str(cost): _stats(trades, cost) for cost in COST_SENSITIVITY_R},
            "diagnostics": diagnostics,
            "trades": trades,
        })
    sensitivity = {str(cost): _stats(all_trades, cost) for cost in COST_SENSITIVITY_R}
    coverage_audit = _coverage_audit(frames, five_minute, first_test, len(five_minute))
    return {
        "status": "AURIX_EXACT_RULE_REPLAY_COMPLETE",
        "strategy_version": STRATEGY_VERSION,
        "strategy_logic": "same closed 4h/1h/15m/5m snapshots and grade_signal_quality filters used by live candidate analysis",
        "method": "fixed_strategy_chronological_expanding_history_oos_folds_no_parameter_optimization",
        "symbol": symbol, "source_data": "public_reference_ohlc_mid_only",
        "data_candles": {key: len(value) for key, value in frames.items()},
        "timeframe_coverage_audit": coverage_audit,
        "oos_input_bars": sum(x["oos_bars"] for x in fold_results),
        "oos_bars_considered": sum(x["counts"]["bars_considered"] for x in fold_results),
        "bars_skipped_outside_fx_session": sum(
            x["counts"]["bars_skipped_outside_fx_session"] for x in fold_results),
        "wait_or_no_candidate_bars": sum(x["counts"]["wait_or_no_candidate"] for x in fold_results),
        "data_quality_rejections": sum(x["counts"]["data_quality_rejections"] for x in fold_results),
        "qualified_candidates": sum(x["counts"]["qualified_candidates"] for x in fold_results),
        "closed_oos_trades": len(all_trades), "folds": fold_results,
        "rejection_diagnostics": _merge_diagnostics(fold_results),
        "aggregate_oos_gross": _stats(all_trades, 0.0),
        "aggregate_oos_cost_sensitivity": sensitivity,
        "sample_status": "INSUFFICIENT_FOR_EDGE_CLAIM" if len(all_trades) < 100 else "INITIAL_RESEARCH_SAMPLE_ONLY",
        "limitations": [
            "Public OHLC is not verified broker bid/ask execution data.",
            "Cost sensitivity is hypothetical R reserves per round trip, not actual broker cost.",
            "Spread, commission, slippage, financing and swap are not validated or silently assumed.",
            "Intrabar stop/target collisions use conservative stop-first handling; OHLC cannot reveal tick sequence.",
            "Fixed rules are not optimized on these folds; results are chronological research, not a fitted model's proof of generalization.",
            "All outcomes are hypothetical; no broker, account, order or execution interface is accessed.",
        ],
        "decision": "NO TRADE", "trade_execution": "disabled", "orders_placed": False,
    }
