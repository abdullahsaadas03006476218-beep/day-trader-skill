"""Persistent, analysis-only forward testing for public-reference candidates.

Predictions are shadow records, never broker orders. Outcomes use subsequent
closed OHLC bars; if stop and target are both touched in one bar, stop wins.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import threading

_DEFAULT_STATE = "/data/forward-testing/state.json"
_THREAD_LOCK = threading.RLock()
HORIZON_BARS = 12
DEFAULT_STRATEGY_VERSION = "AURIX_MTF_CANDIDATE_V1"


def _state_path():
    return Path(os.environ.get("FORWARD_TEST_STATE_PATH", _DEFAULT_STATE))


@contextmanager
def _locked_state():
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    with _THREAD_LOCK:
        with lock_path.open("a+") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield path
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _read(path):
    if not path.exists():
        return {"schema_version": 1, "predictions": [], "last_refresh": None}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeError("Forward-test state is unreadable; refusing to overwrite it.")
    if not isinstance(state, dict) or state.get("schema_version") != 1 or not isinstance(state.get("predictions"), list):
        raise RuntimeError("Forward-test state schema is invalid; refusing to overwrite it.")
    return state


def _write(path, state):
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, separators=(",", ":"), sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        # Persist the rename itself across a host crash, not only file contents.
        directory_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _stamp(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Forward-test timestamps must include an explicit timezone.")
    return parsed.astimezone(timezone.utc)


def _finite_positive(value, label):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(label + " must be numeric.")
    if not math.isfinite(number) or number <= 0:
        raise ValueError(label + " must be finite and positive.")
    return number


def record_prediction(*, symbol, candidate_signal, levels, as_of, source_provenance,
                      evidence_score=None, horizon_bars=HORIZON_BARS,
                      strategy_version=DEFAULT_STRATEGY_VERSION):
    symbol = str(symbol or "").strip().upper()
    side = str(candidate_signal or "").strip().upper()
    if not symbol or len(symbol) > 24 or side not in ("BUY", "SELL"):
        raise ValueError("A symbol and BUY/SELL candidate are required.")
    if not isinstance(levels, dict):
        raise ValueError("Indicative reference levels are required.")
    strategy_version = str(strategy_version or "").strip().upper()
    if (not strategy_version or len(strategy_version) > 64 or
            not strategy_version.replace("_", "").replace("-", "").replace(".", "").isalnum()):
        raise ValueError("strategy_version must be a non-empty version label of at most 64 safe characters.")
    entry = _finite_positive(levels.get("entry_reference"), "entry_reference")
    stop = _finite_positive(levels.get("stop_loss_reference"), "stop_loss_reference")
    target = _finite_positive(levels.get("take_profit_reference"), "take_profit_reference")
    if side == "BUY" and not stop < entry < target:
        raise ValueError("BUY levels must satisfy stop < entry < target.")
    if side == "SELL" and not target < entry < stop:
        raise ValueError("SELL levels must satisfy target < entry < stop.")
    if isinstance(horizon_bars, bool) or not isinstance(horizon_bars, int) or not 1 <= horizon_bars <= 1000:
        raise ValueError("horizon_bars must be an integer from 1 to 1000.")
    if not isinstance(source_provenance, dict):
        raise ValueError("source_provenance must be a structured object.")
    if evidence_score is not None:
        if (isinstance(evidence_score, bool) or
                not isinstance(evidence_score, (int, float)) or
                not math.isfinite(float(evidence_score)) or
                not 0 <= float(evidence_score) <= 100):
            raise ValueError("evidence_score must be finite evidence points from 0 to 100.")
    stamp = _stamp(as_of)
    if stamp.second != 0 or stamp.microsecond != 0 or stamp.minute % 5 != 0:
        raise ValueError("Forward-test entry timestamps must align to a 5-minute candle boundary.")
    risk = abs(entry - stop)
    identity = "|".join((strategy_version, symbol, side, stamp.isoformat(), format(entry, ".12g")))
    prediction_id = hashlib.sha256(identity.encode()).hexdigest()[:24]
    prediction = {
        "id": prediction_id, "strategy_version": strategy_version, "symbol": symbol, "side": side,
        "interval": "5m", "entry_time": stamp.isoformat(),
        "entry_time_semantics": "NEXT_BAR_OPEN_AT_CLOSE",
        "entry_reference": entry, "stop_reference": stop,
        "target_reference": target, "risk_distance": risk,
        "risk_reward": round(abs(target - entry) / risk, 6),
        "horizon_bars": int(horizon_bars),
        "evidence_score": evidence_score if isinstance(evidence_score, (int, float)) else None,
        "source_provenance": source_provenance,
        "status": "OPEN", "outcome": None,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "execution": "NONE_RESEARCH_ONLY",
    }
    with _locked_state() as path:
        state = _read(path)
        existing = {item.get("id") for item in state["predictions"]}
        if prediction_id in existing:
            return {"recorded": False, "duplicate": True, "prediction_id": prediction_id}
        if len(state["predictions"]) >= 10000:
            raise RuntimeError("Forward-test ledger reached its 10,000-record safety limit.")
        state["predictions"].append(prediction)
        _write(path, state)
    return {"recorded": True, "duplicate": False, "prediction_id": prediction_id}


def evaluate_predictions(symbol, candles):
    symbol = str(symbol or "").strip().upper()
    if not isinstance(candles, list) or not candles:
        raise ValueError("Closed public-reference candles are required.")
    normalized = []
    previous = None
    for candle in candles:
        stamp = _stamp(candle["time"])
        values = {key: _finite_positive(candle[key], key) for key in ("open", "high", "low", "close")}
        if values["high"] < max(values["open"], values["close"], values["low"]):
            raise ValueError("Candle high bound is invalid.")
        if values["low"] > min(values["open"], values["close"], values["high"]):
            raise ValueError("Candle low bound is invalid.")
        if previous is not None:
            if stamp <= previous:
                raise ValueError("Evaluation candles must be strictly chronological.")
            if (stamp - previous).total_seconds() != 300:
                raise ValueError("5m evaluation candles must be consecutive; missing intervals invalidate the holding horizon.")
        previous = stamp
        normalized.append({"time": stamp, **values})

    updated = 0
    with _locked_state() as path:
        state = _read(path)
        for prediction in state["predictions"]:
            if prediction.get("symbol") != symbol or prediction.get("status") != "OPEN":
                continue
            entry_time = _stamp(prediction["entry_time"])
            inclusive_entry = prediction.get("entry_time_semantics") == "NEXT_BAR_OPEN_AT_CLOSE"
            future = [bar for bar in normalized if (
                bar["time"] >= entry_time if inclusive_entry else bar["time"] > entry_time
            )]
            if not future:
                continue
            # A bounded recent-history fetch may no longer contain the first
            # post-entry candle for an older OPEN observation. Never relabel a
            # later candle as horizon bar 1; wait for a complete window instead.
            expected_first_offset = 0 if inclusive_entry else 300
            if (future[0]["time"] - entry_time).total_seconds() != expected_first_offset:
                continue
            side = prediction["side"]
            stop, target = prediction["stop_reference"], prediction["target_reference"]
            horizon = prediction["horizon_bars"]
            # The signal is timestamped at the prior bar close; the research
            # entry is the next bar's actual open, not the prior close.
            actual_entry = future[0]["open"]
            entry_is_valid = (stop < actual_entry < target) if side == "BUY" else (target < actual_entry < stop)
            if not entry_is_valid:
                prediction.update({
                    "status": "INVALIDATED",
                    "invalidation_reason": "NEXT_BAR_OPEN_GAPPED_OUTSIDE_ENTRY_LEVELS",
                    "actual_entry_reference": round(actual_entry, 12),
                    "invalidated_at": future[0]["time"].isoformat(),
                })
                updated += 1
                continue
            actual_risk = abs(actual_entry - stop)
            outcome = None
            for index, bar in enumerate(future[:horizon], start=1):
                if side == "BUY":
                    stop_gap, target_gap = bar["open"] <= stop, bar["open"] >= target
                    stop_hit, target_hit = bar["low"] <= stop, bar["high"] >= target
                else:
                    stop_gap, target_gap = bar["open"] >= stop, bar["open"] <= target
                    stop_hit, target_hit = bar["high"] >= stop, bar["low"] <= target
                # A stop crossed at the opening print cannot be filled at the
                # better stop level; record the adverse open to avoid optimistic
                # OHLC backfill. Targets remain capped at the target reference.
                if stop_gap:
                    exit_price, reason = bar["open"], "STOP_GAP_ADVERSE_OPEN"
                elif target_gap:
                    exit_price, reason = target, "TARGET_GAP_CAPPED_AT_TARGET"
                elif stop_hit and target_hit:
                    exit_price, reason = stop, "STOP_AND_TARGET_SAME_BAR_STOP_ASSUMED"
                elif stop_hit:
                    exit_price, reason = stop, "STOP"
                elif target_hit:
                    exit_price, reason = target, "TARGET"
                else:
                    continue
                outcome = (exit_price, reason, bar["time"], index)
                break
            if outcome is None and len(future) >= horizon:
                bar = future[horizon - 1]
                outcome = (bar["close"], "TIME_EXIT", bar["time"], horizon)
            if outcome is None:
                continue
            exit_price, reason, exit_time, bars_held = outcome
            direction = 1.0 if side == "BUY" else -1.0
            pnl_r = direction * (exit_price - actual_entry) / actual_risk
            prediction.update({
                "status": "CLOSED", "outcome": reason,
                "actual_entry_reference": round(actual_entry, 12),
                "actual_risk_distance": round(actual_risk, 12),
                "exit_time": exit_time.isoformat(), "exit_reference": round(exit_price, 12),
                "bars_held": bars_held, "r_multiple": round(pnl_r, 8),
                "positive_outcome": pnl_r > 0,
                "same_bar_ambiguity_policy": "STOP_FIRST",
            })
            updated += 1
        if updated:
            _write(path, state)
    return {"updated": updated, "symbol": symbol}


def _wilson(wins, count):
    if count <= 0:
        return None
    z = 1.959963984540054
    p = wins / count
    den = 1 + z*z/count
    center = (p + z*z/(2*count)) / den
    margin = z * math.sqrt(p*(1-p)/count + z*z/(4*count*count)) / den
    return {"lower_pct": round(max(0, center-margin)*100, 2),
            "upper_pct": round(min(1, center+margin)*100, 2),
            "method": "95% Wilson interval; assumes independent outcomes"}


def _closed_trade_diagnostics(closed):
    """Risk and distribution diagnostics over chronological shadow outcomes."""
    ordered = sorted(
        closed,
        key=lambda item: _stamp(item.get("exit_time") or item.get("entry_time")),
    )
    values = [float(item.get("r_multiple", 0.0)) for item in ordered]
    wins = [value for value in values if value > 0]
    losses = [value for value in values if value < 0]
    equity = peak = max_drawdown = 0.0
    losing_streak = longest_losing_streak = 0
    for value in values:
        equity += value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
        if value < 0:
            losing_streak += 1
            longest_losing_streak = max(longest_losing_streak, losing_streak)
        else:
            losing_streak = 0
    return {
        "max_drawdown_r": round(max_drawdown, 6),
        "average_win_r": round(sum(wins) / len(wins), 6) if wins else None,
        "average_loss_r": round(sum(losses) / len(losses), 6) if losses else None,
        "largest_loss_r": round(min(losses), 6) if losses else None,
        "longest_losing_streak": longest_losing_streak,
        "equity_order": "chronological_closed_outcomes",
    }


def report():
    with _locked_state() as path:
        state = _read(path)
    predictions = state["predictions"]
    closed = [item for item in predictions if item.get("status") == "CLOSED"]
    invalidated = [item for item in predictions if item.get("status") == "INVALIDATED"]
    wins = [item for item in closed if item.get("r_multiple", 0) > 0]
    losses = [item for item in closed if item.get("r_multiple", 0) < 0]
    total_r = sum(item.get("r_multiple", 0) for item in closed)
    gross_win = sum(item.get("r_multiple", 0) for item in wins)
    gross_loss = abs(sum(item.get("r_multiple", 0) for item in losses))
    by_symbol = {}
    for symbol in sorted({item.get("symbol") for item in predictions}):
        rows = [item for item in closed if item.get("symbol") == symbol]
        positive = sum(1 for item in rows if item.get("r_multiple", 0) > 0)
        by_symbol[symbol] = {
            "closed": len(rows), "open": sum(1 for item in predictions if item.get("symbol") == symbol and item.get("status") == "OPEN"),
            "invalidated": sum(1 for item in predictions if item.get("symbol") == symbol and item.get("status") == "INVALIDATED"),
            "win_rate_pct": round(100*positive/len(rows), 2) if rows else None,
            "expectancy_r": round(sum(item.get("r_multiple", 0) for item in rows)/len(rows), 6) if rows else None,
        }
    # Evidence points are not probabilities. This grouped outcome audit measures
    # whether higher evidence scores actually correspond to better realized
    # shadow outcomes; it does not convert scores into confidence percentages.
    evidence_bands = ((0, 39), (40, 59), (60, 79), (80, 100))
    evidence_score_outcomes = {}
    for lower, upper in evidence_bands:
        rows = [item for item in closed
                if isinstance(item.get("evidence_score"), (int, float))
                and lower <= float(item["evidence_score"]) <= upper]
        label = f"{lower}-{upper}"
        evidence_score_outcomes[label] = {
            "closed": len(rows),
            "mean_evidence_points": round(sum(float(item["evidence_score"]) for item in rows) / len(rows), 2) if rows else None,
            "win_rate_pct": round(100 * sum(1 for item in rows if item.get("r_multiple", 0) > 0) / len(rows), 2) if rows else None,
            "expectancy_r": round(sum(item.get("r_multiple", 0) for item in rows) / len(rows), 6) if rows else None,
        }
    confidence_interval = _wilson(len(wins), len(closed))
    by_strategy_version = {}
    versions = sorted({item.get("strategy_version") or "LEGACY_UNVERSIONED" for item in predictions})
    for version in versions:
        version_rows = [item for item in closed
                        if (item.get("strategy_version") or "LEGACY_UNVERSIONED") == version]
        version_wins = sum(1 for item in version_rows if item.get("r_multiple", 0) > 0)
        by_strategy_version[version] = {
            "closed": len(version_rows),
            "wins": version_wins,
            "losses": sum(1 for item in version_rows if item.get("r_multiple", 0) < 0),
            "win_rate_pct": round(100 * version_wins / len(version_rows), 2) if version_rows else None,
            "win_rate_95_ci_pct": _wilson(version_wins, len(version_rows)),
            "expectancy_r": round(sum(item.get("r_multiple", 0) for item in version_rows) / len(version_rows), 6) if version_rows else None,
            "risk_diagnostics": _closed_trade_diagnostics(version_rows),
        }
    claim_supported = bool(
        len(closed) >= 300 and confidence_interval and
        confidence_interval["lower_pct"] >= 99.0
    )
    return {
        "status": "FORWARD_TESTING_ACTIVE" if predictions else "AWAITING_FIRST_QUALIFIED_CANDIDATE",
        "as_of": datetime.now(timezone.utc).isoformat(),
        "total_predictions": len(predictions), "open": sum(1 for item in predictions if item.get("status") == "OPEN"),
        "closed": len(closed), "invalidated": len(invalidated), "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round(100*len(wins)/len(closed), 2) if closed else None,
        "win_rate_95_ci_pct": confidence_interval,
        "expectancy_r": round(total_r/len(closed), 6) if closed else None,
        "risk_diagnostics": _closed_trade_diagnostics(closed),
        "by_strategy_version": by_strategy_version,
        "sample_adequacy": "INITIAL_RESEARCH_FLOOR_MET" if len(closed) >= 100 else "INSUFFICIENT_SAMPLE",
        "sample_adequacy_note": "100 closed observations is only an initial research floor, not proof of an edge.",
        "99_percent_claim_status": (
            "STATISTICAL_THRESHOLD_MET_FOR_OBSERVED_SAMPLE_NOT_A_FUTURE_GUARANTEE"
            if claim_supported else "NOT_ESTABLISHED"
        ),
        "99_percent_claim_note": (
            "Requires at least 300 closed outcomes and a 95% Wilson lower bound of at least 99%; "
            "dependence, regime changes and unmodeled broker costs still prevent a future-accuracy guarantee."
        ),
        "broker_cost_validation": "NOT_VALIDATED_PUBLIC_SPOT_LEDGER_EXCLUDES_CFD_SPREAD_COMMISSION_FINANCING_AND_SLIPPAGE",
        "profit_factor_r": round(gross_win/gross_loss, 4) if gross_loss else (None if not gross_win else "infinite"),
        "sample_size_warning": "Fewer than 30 closed observations; descriptive results only." if len(closed) < 30 else None,
        "by_symbol": by_symbol,
        "evidence_score_outcomes": evidence_score_outcomes,
        "evidence_score_interpretation": "Evidence points are not calibrated probabilities. Compare realized outcomes by score band; do not display them as win probability.",
        "strategy_version_default": DEFAULT_STRATEGY_VERSION,
        "methodology": {
            "entry": "candidate levels are anchored to the prior 5m close; shadow entry uses the next 5m bar open, and opens outside stop/target bounds are invalidated rather than scored as trades",
            "horizon_bars": HORIZON_BARS, "stop_target": "candidate reference levels as recorded",
            "same_bar_stop_and_target": "STOP_FIRST conservative assumption",
            "costs": "Not included: public spot OHLC cannot model broker CFD spread, commission, financing or slippage.",
            "not_a_probability": True,
        },
        "data_source": "Binance/Coinbase/Kraken public spot reference composite; quality gated",
        "analysis_only": True, "trade_execution": "disabled", "orders_placed": False,
        "exness_access": "not_used",
    }



def refresh_failed(now=None, retry_after_seconds=60, minimum_interval_seconds=900):
    """Shorten the cooldown after a wholly unavailable refresh; never erase ledger data."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware.")
    if (isinstance(retry_after_seconds, bool) or not isinstance(retry_after_seconds, int)
            or not 1 <= retry_after_seconds < minimum_interval_seconds):
        raise ValueError("retry_after_seconds must be positive and shorter than the refresh interval.")
    with _locked_state() as path:
        state = _read(path)
        state["last_refresh"] = (
            now.astimezone(timezone.utc)
            - timedelta(seconds=minimum_interval_seconds - retry_after_seconds)
        ).isoformat()
        _write(path, state)
    return {"retry_after_seconds": retry_after_seconds, "ledger_preserved": True}


def refresh_due(now=None, minimum_interval_seconds=900):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware.")
    with _locked_state() as path:
        state = _read(path)
        previous = state.get("last_refresh")
        if previous:
            elapsed = (now.astimezone(timezone.utc) - _stamp(previous)).total_seconds()
            if elapsed < minimum_interval_seconds:
                return False
        state["last_refresh"] = now.astimezone(timezone.utc).isoformat()
        _write(path, state)
        return True
