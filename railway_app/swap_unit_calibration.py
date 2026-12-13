"""Fail-closed calibration of Exness API swap units against its own calculator.

The calculator values are supplied by the operator from the official Exness
Trading Calculator for the same instrument, side, volume and one standard
overnight charge. This endpoint does not persist calibration or enable trading.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

SUPPORTED = {"BTCUSD", "XAUUSD", "EURUSD", "USDJPY", "GBPJPY"}
RELATIVE_TOLERANCE = Decimal("0.05")
MAX_REFERENCE_AGE_SECONDS = 900


def _decimal(value, name):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{name} must be a finite decimal.")
    if not result.is_finite():
        raise ValueError(f"{name} must be a finite decimal.")
    return result


def _parse_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("calculator_checked_at ISO-8601 timestamp is required.")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("calculator_checked_at must be a valid ISO-8601 timestamp.")
    if stamp.tzinfo is None:
        raise ValueError("calculator_checked_at must include a timezone.")
    age = (datetime.now(timezone.utc) - stamp.astimezone(timezone.utc)).total_seconds()
    if age < -60 or age > MAX_REFERENCE_AGE_SECONDS:
        raise ValueError("Calculator reference must be no more than 15 minutes old.")
    return stamp.astimezone(timezone.utc), age


def calibrate_swap_units(*, symbol, calculator_symbol, swap_long, swap_short, pip_value_usd,
                         calculator_swap_long_usd, calculator_swap_short_usd,
                         calculator_checked_at):
    symbol = str(symbol or "").strip().upper()
    calculator_symbol = str(calculator_symbol or "").strip().upper()
    if not calculator_symbol or calculator_symbol != symbol:
        raise ValueError("Calculator instrument must exactly match the connected Exness API instrument; suffix variants are not interchangeable.")
    if symbol not in SUPPORTED:
        raise ValueError("Unsupported symbol for swap unit calibration.")
    raw = {"long": _decimal(swap_long, "swap_long"),
           "short": _decimal(swap_short, "swap_short")}
    observed = {
        "long": _decimal(calculator_swap_long_usd, "calculator_swap_long_usd"),
        "short": _decimal(calculator_swap_short_usd, "calculator_swap_short_usd"),
    }
    pip_value = _decimal(pip_value_usd, "pip_value_usd")
    if pip_value <= 0:
        raise ValueError("pip_value_usd must be positive.")
    stamp, age = _parse_timestamp(calculator_checked_at)

    side_results = {}
    inferred = []
    for side in ("long", "short"):
        rate, amount = raw[side], observed[side]
        if rate == 0:
            side_results[side] = {
                "status": "ZERO_RATE",
                "api_rate": str(rate),
                "calculator_amount_usd": str(amount),
                "zero_consistent": amount == 0,
            }
            if amount != 0:
                return _result(symbol, "MISMATCH", False, side_results, stamp, age,
                               "Calculator reports a non-zero amount while API rate is zero.")
            continue
        if amount == 0 or (amount > 0) != (rate > 0):
            side_results[side] = {
                "status": "MISMATCH",
                "api_rate": str(rate),
                "calculator_amount_usd": str(amount),
            }
            return _result(symbol, "MISMATCH", False, side_results, stamp, age,
                           "Calculator amount is zero or has a different sign from the API rate.")
        pip_prediction = rate * pip_value
        ratio = abs(amount / pip_prediction)
        candidates = {
            "PIPS": Decimal("1"),
            "POINTS": Decimal("0.1"),
        }
        matches = [
            unit for unit, expected_ratio in candidates.items()
            if abs(ratio - expected_ratio) / expected_ratio <= RELATIVE_TOLERANCE
        ]
        side_results[side] = {
            "status": "MATCH" if matches else "UNRECOGNIZED_RATIO",
            "api_rate": str(rate),
            "calculator_amount_usd": str(amount),
            "amount_if_api_rate_is_pips_usd": str(pip_prediction),
            "observed_to_pips_prediction_ratio": str(ratio),
            "candidate_unit": matches[0] if len(matches) == 1 else None,
        }
        if len(matches) != 1:
            return _result(symbol, "UNRESOLVED", False, side_results, stamp, age,
                           "Observed calculator amount does not uniquely match pips or points within 5%.")
        inferred.append(matches[0])

    if not inferred:
        return _result(symbol, "UNRESOLVED", False, side_results, stamp, age,
                       "Both API swap directions are zero; no non-zero rate is available to identify units.")
    if len(set(inferred)) != 1:
        return _result(symbol, "CONFLICTING_DIRECTIONS", False, side_results, stamp, age,
                       "Long and short directions imply different units.")
    unit = inferred[0]
    return {
        "status": "CALIBRATED",
        "symbol": symbol,
        "inferred_api_swap_unit": unit,
        "rate_units_verified": True,
        "account_currency_cost_crosscheck": "MATCHED",
        "account_currency_cost_verified_for_reference_snapshot": True,
        "reference_source": "operator-supplied official Exness Trading Calculator",
        "reference_timestamp": stamp.isoformat(),
        "reference_age_seconds": round(age, 1),
        "relative_tolerance": str(RELATIVE_TOLERANCE),
        "side_checks": side_results,
        "limitations": [
            "This is a one-time comparison, not a persistent broker attestation.",
            "Calculator values must use the same instrument, account, volume and one standard overnight charge.",
            "Triple-swap day and holiday effects must be normalized before entering the calculator amounts.",
            "Swap rates can change; refresh the comparison when instrument conditions change.",
            "This result does not verify slippage bounds or the total realized-loss cap.",
        ],
        "risk_budget_verified": False,
        "decision": "NO TRADE",
        "trade_execution": "disabled",
        "orders_placed": False,
    }


def _result(symbol, status, verified, sides, stamp, age, note):
    return {
        "status": status,
        "symbol": symbol,
        "inferred_api_swap_unit": None,
        "rate_units_verified": verified,
        "account_currency_cost_crosscheck": "FAILED" if status == "MISMATCH" else "UNRESOLVED",
        "account_currency_cost_verified_for_reference_snapshot": False,
        "reference_source": "operator-supplied official Exness Trading Calculator",
        "reference_timestamp": stamp.isoformat(),
        "reference_age_seconds": round(age, 1),
        "side_checks": sides,
        "note": note,
        "risk_budget_verified": False,
        "decision": "NO TRADE",
        "trade_execution": "disabled",
        "orders_placed": False,
    }
