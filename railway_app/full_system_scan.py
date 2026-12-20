"""Consolidated, fail-closed market scan.

This composes existing public-reference analysis only. It never connects to a
broker, invents news, sizes a position, or presents indicative levels as fills.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from railway_app.mtf_analysis import multi_timeframe_analysis
from railway_app.signal_quality import grade_signal_quality, REQUIRED_FRAMES, MAX_CANDLE_AGE_SECONDS, _parse_time
from railway_app.free_crypto_history import fetch_crypto_history
from railway_app.unified_scan import CORE_MARKETS, EXTENDED_PUBLIC_MARKETS
from railway_app.universal_market_data import coverage_report
from railway_app.tradingview_webhook import tradingview_evidence_for_analysis

SUPPORTED = tuple(dict.fromkeys(CORE_MARKETS + EXTENDED_PUBLIC_MARKETS))


def _analysis_for(symbol, now=None):
    if symbol in ("BTCUSD", "ETHUSD"):
        def loader(requested_symbol, interval):
            history = fetch_crypto_history(requested_symbol, interval, 200)
            if history.get("data_quality") != "PASS":
                details = {
                    "interval": interval,
                    "source_count": history.get("source_count"),
                    "required_source_count": history.get("required_source_count"),
                    "common_closed_bars": history.get("common_closed_bars"),
                    "latest_bar_age_seconds": history.get("latest_bar_age_seconds"),
                    "continuity_pass": history.get("continuity_pass"),
                    "max_close_dispersion_pct": history.get("max_close_dispersion_pct"),
                    "source_errors": history.get("source_errors"),
                    "hourly_fallback_source_errors": history.get("hourly_fallback_source_errors"),
                }
                raise RuntimeError("Cross-venue crypto history failed its quality gate: " + str(details))
            return history["candles"], "cross-venue public crypto reference"
        loader.returns_closed_candles = True
        return multi_timeframe_analysis(symbol, candle_loader=loader)
    return multi_timeframe_analysis(symbol, now=now) if now is not None else multi_timeframe_analysis(symbol)


def _data_quality(analysis, now):
    frames = analysis.get("timeframes") if isinstance(analysis, dict) else None
    if not isinstance(frames, dict):
        frames = {}
    missing = [k for k in REQUIRED_FRAMES if k not in frames]
    errors = analysis.get("timeframe_errors") or {}
    if missing:
        return {
            "status": "FAIL",
            "reason": "Missing closed timeframes: " + ", ".join(missing) + ".",
            "missing_timeframes": missing,
            "timeframe_errors": errors,
            "providers": analysis.get("providers") or {},
        }
    if errors:
        return {"status": "FAIL", "reason": "One or more timeframe feeds reported errors.", "timeframe_errors": errors}
    failures = []
    ages = {}
    for key in REQUIRED_FRAMES:
        try:
            age = (now - _parse_time(frames[key]["as_of"])).total_seconds()
            ages[key] = round(age, 1)
            if age < -60 or age > MAX_CANDLE_AGE_SECONDS[key]:
                failures.append(key + " candle is stale or future-dated.")
        except (KeyError, TypeError, ValueError):
            failures.append(key + " candle timestamp is missing or invalid.")
    return {
        "status": "PASS" if not failures else "FAIL",
        "reason": "All required timeframe timestamps are valid and within freshness limits." if not failures else " ".join(failures),
        "candle_age_seconds": ages,
    }


def scan_one(symbol, now=None, analysis_loader=None):
    symbol = str(symbol or "").strip().upper()
    if symbol not in SUPPORTED:
        return {
            "symbol": symbol, "status": "UNSUPPORTED_OR_NOT_CONNECTED",
            "data_quality": {"status": "UNAVAILABLE"},
            "timeframe_alignment": {"status": "UNAVAILABLE"},
            "news_context": {"status": "UNAVAILABLE", "reason": "No verified live news/calendar adapter is connected."},
            "risk_check": {"status": "BLOCKED", "reason": "No broker quote or contract specification was accessed."},
            "decision": "WAIT", "trade_execution": "disabled", "orders_placed": False,
        }
    checked_at = now or datetime.now(timezone.utc)
    try:
        analysis = (analysis_loader or _analysis_for)(symbol, checked_at if analysis_loader else None)
        quality = _data_quality(analysis, checked_at)
        tv_evidence = tradingview_evidence_for_analysis(symbol, analysis, now=checked_at)
        graded = grade_signal_quality(analysis, now=checked_at,
                                      broker_quote_verified=False,
                                      contract_spec_verified=False)
        biases = {k: (analysis.get("timeframes") or {}).get(k, {}).get("bias") for k in REQUIRED_FRAMES}
        aligned = len(set(biases.values())) == 1 and biases.get("1h") in ("bullish", "bearish")
        candidate = graded.get("candidate_direction")
        levels = graded.get("reference_levels")
        if quality["status"] != "PASS":
            alignment_status = "NOT_TRUSTED_DATA_QUALITY_FAILED"
        elif graded.get("quality_status") in ("SETUP_NOT_CONFIRMED", "ENTRY_NOT_CONFIRMED", "TIMEFRAME_CONFLICT"):
            alignment_status = graded.get("quality_status")
        else:
            alignment_status = "ALIGNED" if aligned else "CHECKED_NOT_FULLY_ALIGNED"
        reasons = list(graded.get("reasons") or [])
        if quality["status"] != "PASS":
            reasons.append(quality["reason"])
        if not reasons:
            reasons.append("Research conditions assessed; broker and contract verification remain unavailable.")
        return {
            "symbol": symbol,
            "status": "ASSESSMENT_COMPLETE" if quality["status"] == "PASS" else "ASSESSMENT_INCOMPLETE",
            "as_of": analysis.get("as_of"),
            "data_quality": quality,
            "timeframe_alignment": {"status": alignment_status, "biases": biases},
            "market_snapshot": {
                "reference_price": next((analysis.get("timeframes", {}).get(key, {}).get("close")
                                         for key in ("5m", "15m", "1h", "4h")
                                         if analysis.get("timeframes", {}).get(key, {}).get("close") is not None), None),
                "reference_timeframe": next((key for key in ("5m", "15m", "1h", "4h")
                                              if analysis.get("timeframes", {}).get(key, {}).get("close") is not None), None),
                "providers": analysis.get("providers") or {},
                "timeframes": {
                    key: {field: (analysis.get("timeframes", {}).get(key) or {}).get(field)
                          for field in ("bias", "close", "ema20", "ema50", "rsi14", "adx14", "plus_di14", "minus_di14", "atr14", "as_of", "age_seconds")}
                    for key in REQUIRED_FRAMES
                },
            },
            "tradingview_crosscheck": tv_evidence,
            "timeframe_diagnostics": {
                key: {
                    "status": "PASS" if key in (analysis.get("timeframes") or {}) else "FAIL",
                    "provider": (analysis.get("providers") or {}).get(key),
                    "error": (analysis.get("timeframe_errors") or {}).get(key),
                    "closed_candles": ((analysis.get("timeframes") or {}).get(key) or {}).get("closed_candles"),
                    "as_of": ((analysis.get("timeframes") or {}).get(key) or {}).get("as_of"),
                } for key in REQUIRED_FRAMES
            },
            "technical_assessment": {
                "quality_status": graded.get("quality_status"),
                "plan_status": ("WAIT_FOR_HIGHER_TIMEFRAME_ALIGNMENT" if graded.get("quality_status") == "TIMEFRAME_CONFLICT" else
                                "WAIT_FOR_SETUP_CONFIRMATION" if graded.get("quality_status") == "SETUP_NOT_CONFIRMED" else
                                "WAIT_FOR_ENTRY_CONFIRMATION" if graded.get("quality_status") == "ENTRY_NOT_CONFIRMED" else
                                "RESEARCH_PLAN_ONLY" if levels and graded.get("candidate_direction") else "NO_VALID_PLAN"),
                "candidate_direction": candidate,
                "candidate_signal": graded.get("candidate_signal", "WAIT"),
                "evidence_points": graded.get("evidence_score"),
                "score_is_probability": False,
                "reference_levels": levels if levels and graded.get("candidate_direction") else None,
            },
            "news_context": {"status": "UNAVAILABLE", "reason": "No verified live news/economic-calendar adapter is connected; news is not treated as confirmation."},
            "broker_verification": {"status": "NOT_CHECKED", "quote_verified": False, "contract_spec_verified": False, "source": "NOT_ACCESSED_BY_DESIGN"},
            "risk_check": {"status": "BLOCKED", "reason": "A verified broker bid/ask, contract specification, position size and cost reserves are required."},
            "profit_estimate": {"status": "UNAVAILABLE", "gross_profit": None, "net_profit": None, "currency": None,
                                "reason": "No verified broker contract size, position size, conversion rate, spread, commission, financing or slippage inputs."},
            "decision": "WAIT",
            "reasons": reasons,
            "analysis_only": True, "broker_access": "not_used", "exness_access": "not_used",
            "trade_execution": "disabled", "orders_placed": False,
        }
    except Exception as exc:
        # Preserve the upstream public-feed diagnostic. Previously this handler
        # discarded the detailed venue errors raised by the crypto loader,
        # leaving the mobile screen with an unhelpful generic failure.
        source_error = (type(exc).__name__ + ": " + str(exc))[:1600]
        return {
            "symbol": symbol, "status": "SOURCE_UNAVAILABLE",
            "data_quality": {"status": "FAIL", "reason": source_error},
            "timeframe_diagnostics": {
                key: {
                    "status": "FAIL",
                    "provider": "cross-venue public crypto reference" if symbol in ("BTCUSD", "ETHUSD") else None,
                    "error": source_error,
                    "closed_candles": 0,
                    "as_of": None,
                } for key in REQUIRED_FRAMES
            },
            "timeframe_alignment": {"status": "UNAVAILABLE"},
            "news_context": {"status": "UNAVAILABLE"},
            "risk_check": {"status": "BLOCKED", "reason": "No verified broker inputs."},
            "profit_estimate": {"status": "UNAVAILABLE", "gross_profit": None, "net_profit": None},
            "decision": "WAIT", "reasons": [source_error],
            "analysis_only": True, "broker_access": "not_used", "exness_access": "not_used",
            "trade_execution": "disabled", "orders_placed": False,
        }


def build_full_system_scan(symbols=None, now=None, analysis_loader=None):
    requested = [str(x).strip().upper() for x in (symbols or ["EURUSD"]) if str(x).strip()]
    if not requested or len(requested) > 12 or len(set(requested)) != len(requested):
        raise ValueError("Provide 1 to 12 unique symbols.")
    checked_at = now or datetime.now(timezone.utc)
    results = [scan_one(s, checked_at, analysis_loader) for s in requested]
    ready = [x for x in results if x.get("status") == "ASSESSMENT_COMPLETE"]
    return {
        "status": "COMPLETE" if len(ready) == len(results) else "PARTIAL",
        "as_of": checked_at.isoformat(),
        "symbols_requested": requested,
        "markets_assessed": len(results),
        "results": results,
        "market_data_coverage": coverage_report(),
        "news_and_macro": {"status": "UNAVAILABLE", "reason": "No verified news/economic-calendar connector is active."},
        "system_gates": {
            "data_quality": "PASS" if all(x["data_quality"]["status"] == "PASS" for x in results) else "FAIL",
            "risk": "BLOCKED",
            "profit_estimation": "UNAVAILABLE_WITHOUT_BROKER_CONTRACT_AND_COST_DATA",
            "execution": "DISABLED",
        },
        "summary": {
            "buy_candidates": sum(1 for x in results if x.get("technical_assessment", {}).get("candidate_direction") == "BUY"),
            "sell_candidates": sum(1 for x in results if x.get("technical_assessment", {}).get("candidate_direction") == "SELL"),
            "wait": len(results),
        },
        "analysis_only": True, "trade_execution": "disabled", "orders_placed": False,
        "exness_access": "not_used",
    }
