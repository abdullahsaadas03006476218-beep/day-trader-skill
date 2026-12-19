"""Authenticated TradingView alert ingestion as non-authoritative chart evidence.

Alerts are stored for review only. They never create or upgrade BUY/SELL decisions.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

_LOCK = threading.Lock()
_ALLOWED_TIMEFRAMES = {
    "1": 60, "3": 180, "5": 300, "15": 900, "30": 1800, "45": 2700,
    "60": 3600, "120": 7200, "180": 10800, "240": 14400,
    "D": 86400, "1D": 86400, "W": 604800, "1W": 604800,
}
_SYMBOL_RE = re.compile(r"^[A-Z0-9._!:-]{1,48}$")


def _parse_timestamp(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(field + "_missing")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(field + "_invalid") from exc
    if parsed.tzinfo is None:
        raise ValueError(field + "_timezone_required")
    return parsed.astimezone(timezone.utc)


def _number(payload, field, required=True):
    value = payload.get(field)
    if value is None and not required:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(field + "_invalid") from exc
    if not math.isfinite(number):
        raise ValueError(field + "_not_finite")
    return number


def _store_path(path=None):
    return Path(path or os.environ.get("TRADINGVIEW_STORE_PATH", "/data/tradingview-alerts.json"))


def _read_store(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("alerts"), list) else {"alerts": []}
    except FileNotFoundError:
        return {"alerts": []}
    except (OSError, ValueError, TypeError):
        return {"alerts": []}


def ingest_tradingview_alert(payload, expected_token, store_path=None, now=None):
    """Validate, de-duplicate and persist a TradingView alert; return safe metadata."""
    if not expected_token:
        raise RuntimeError("tradingview_webhook_not_configured")
    if not isinstance(payload, dict):
        raise ValueError("json_object_required")
    supplied = payload.get("secret")
    if not isinstance(supplied, str) or not hmac.compare_digest(expected_token, supplied):
        raise PermissionError("webhook_token_rejected")

    symbol = str(payload.get("symbol", "")).strip().upper()
    tickerid = str(payload.get("tickerid") or payload.get("exchange_symbol") or symbol).strip().upper()
    timeframe = str(payload.get("timeframe", "")).strip().upper()
    if not _SYMBOL_RE.fullmatch(symbol) or not _SYMBOL_RE.fullmatch(tickerid):
        raise ValueError("symbol_invalid")
    if timeframe not in _ALLOWED_TIMEFRAMES:
        raise ValueError("timeframe_unsupported")
    if payload.get("confirmed") is not True:
        raise ValueError("confirmed_bar_required")

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc)
    bar_time = _parse_timestamp(payload.get("time"), "bar_time")
    alert_time = _parse_timestamp(payload.get("timenow"), "alert_time")
    alert_age = (current - alert_time).total_seconds()
    if alert_age < -60 or alert_age > 300:
        raise ValueError("alert_timestamp_stale_or_future")
    bar_age = (current - bar_time).total_seconds()
    if bar_age < -60 or bar_age > _ALLOWED_TIMEFRAMES[timeframe] + 180:
        raise ValueError("bar_timestamp_out_of_window")

    o, h, low, close = (_number(payload, key) for key in ("open", "high", "low", "close"))
    volume = _number(payload, "volume", required=False)
    if min(o, h, low, close) <= 0 or h < max(o, low, close) or low > min(o, h, close):
        raise ValueError("ohlc_inconsistent")
    if volume is not None and volume < 0:
        raise ValueError("volume_negative")

    action = str(payload.get("action") or "bar_close").strip().lower()[:32]
    identity = "|".join((tickerid, timeframe, bar_time.isoformat(), action))
    event_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    record = {
        "id": event_id,
        "source": "TradingView",
        "symbol": symbol,
        "tickerid": tickerid,
        "exchange": str(payload.get("exchange") or "")[:32],
        "timeframe": timeframe,
        "bar_time": bar_time.isoformat(),
        "alert_time": alert_time.isoformat(),
        "received_at": current.isoformat(),
        "alert_age_seconds": round(alert_age, 2),
        "ohlc": {"open": o, "high": h, "low": low, "close": close},
        "volume": volume,
        "action": action,
        "confirmed": True,
        "evidence_only": True,
        "decision_effect": "NONE",
        "trade_execution": "disabled",
        "orders_placed": False,
        "exness_access": "not_used",
    }
    path = _store_path(store_path)
    with _LOCK:
        data = _read_store(path)
        alerts = data["alerts"]
        if any(item.get("id") == event_id for item in alerts):
            return {"status": "DUPLICATE_IGNORED", "id": event_id, "stored": False,
                    "decision_effect": "NONE", "trade_execution": "disabled",
                    "orders_placed": False, "exness_access": "not_used"}
        alerts.append(record)
        data = {"alerts": alerts[-100:]}
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        os.chmod(temp, 0o600)
        temp.replace(path)
    return {"status": "ACCEPTED_AS_EVIDENCE", "id": event_id, "stored": True,
            "symbol": symbol, "tickerid": tickerid, "timeframe": timeframe,
            "bar_time": record["bar_time"], "received_at": record["received_at"],
            "decision_effect": "NONE", "trade_execution": "disabled",
            "orders_placed": False, "exness_access": "not_used"}


def tradingview_status(store_path=None, configured=None):
    path = _store_path(store_path)
    data = _read_store(path)
    alerts = data["alerts"]
    latest = alerts[-1] if alerts else None
    is_configured = bool(os.environ.get("TV_WEBHOOK_TOKEN", "").strip()) if configured is None else bool(configured)
    return {
        "provider": "TradingView",
        "status": "WEBHOOK_CONFIGURED" if is_configured else "TOKEN_NOT_CONFIGURED",
        "endpoint": "/tradingview/webhook",
        "alerts_received": len(alerts),
        "latest_alert": ({key: latest.get(key) for key in
                          ("id", "symbol", "tickerid", "timeframe", "bar_time", "received_at")}
                         if latest else None),
        "alerts_are_evidence_only": True,
        "alerts_change_signal_decision": False,
        "trade_execution": "disabled",
        "orders_placed": False,
        "exness_access": "not_used",
    }

_TIMEFRAME_SECONDS = {"5": 300, "15": 900, "60": 3600, "240": 14400}

def tradingview_evidence_for_analysis(symbol, analysis, store_path=None, now=None):
    """Compare latest exact-symbol TradingView closed bars with MTF closes; evidence only."""
    symbol = str(symbol or "").strip().upper()
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("Analysis clock must include timezone.")
    current = current.astimezone(timezone.utc)
    alerts = _read_store(_store_path(store_path))["alerts"]
    frames = (analysis or {}).get("timeframes") or {}
    latest = {}
    for alert in alerts:
        if str(alert.get("symbol", "")).upper() != symbol:
            continue
        tf = str(alert.get("timeframe", "")).upper()
        if tf in _TIMEFRAME_SECONDS and (tf not in latest or str(alert.get("bar_time", "")) > str(latest[tf].get("bar_time", ""))):
            latest[tf] = alert
    comparisons = {}
    for frame, tf in (("4h", "240"), ("1h", "60"), ("15m", "15"), ("5m", "5")):
        alert = latest.get(tf)
        if not alert:
            comparisons[frame] = {"status": "NO_TRADINGVIEW_ALERT"}
            continue
        interval = _TIMEFRAME_SECONDS[tf]
        try:
            bar_time = _parse_timestamp(alert.get("bar_time"), "bar_time")
            age = (current - (bar_time.timestamp() + interval)).total_seconds()
            if age < -60 or age > interval + 180:
                comparisons[frame] = {"status": "STALE_TRADINGVIEW_ALERT", "age_seconds": round(age, 1), "tickerid": alert.get("tickerid")}
                continue
            tv_close = float(alert["ohlc"]["close"])
            analysis_close = float(frames[frame]["close"])
            if not math.isfinite(tv_close) or not math.isfinite(analysis_close) or min(tv_close, analysis_close) <= 0:
                raise ValueError("close_invalid")
            divergence = abs(tv_close - analysis_close) / analysis_close * 100
            comparisons[frame] = {
                "status": "PRICE_CLOSE_ENOUGH_FOR_REFERENCE" if divergence <= 0.25 else "PRICE_DIVERGENCE_REVIEW",
                "tickerid": alert.get("tickerid"), "timeframe": tf, "bar_time": alert.get("bar_time"),
                "tradingview_close": tv_close, "analysis_reference_close": analysis_close,
                "absolute_divergence_pct": round(divergence, 5), "threshold_pct": 0.25,
                "warning": "Cross-provider reference comparison only; not an Exness quote or executable price."}
        except (KeyError, TypeError, ValueError, OverflowError):
            comparisons[frame] = {"status": "INVALID_TRADINGVIEW_EVIDENCE"}
    count = sum(1 for x in comparisons.values() if x.get("status") in ("PRICE_CLOSE_ENOUGH_FOR_REFERENCE", "PRICE_DIVERGENCE_REVIEW"))
    return {"provider": "TradingView", "status": "EVIDENCE_AVAILABLE" if count else "NO_FRESH_MATCHING_EVIDENCE",
            "symbol_match": "EXACT_TICKER_ONLY", "timeframes": comparisons, "fresh_matching_timeframes": count,
            "decision_effect": "NONE", "signal_grade_effect": "NONE", "risk_gate_effect": "NONE",
            "trade_execution": "disabled", "orders_placed": False, "exness_access": "not_used"}
