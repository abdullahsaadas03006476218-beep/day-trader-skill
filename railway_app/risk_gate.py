"""Fail-closed, broker-aware planned-risk validation.

This module never sizes a position and never places orders. A trade can pass
only when the caller supplies verified broker contract metadata and a verified
broker quote, including explicit cost reserves. Public reference prices alone
are not sufficient.
"""
import math
import os

HARD_MAX_PLANNED_LOSS_USD = 0.50


def configured_risk_cap_usd():
    """Return configured cap, clamped so it can never exceed $0.50."""
    raw = os.environ.get("TRADER_MAX_LOSS_PER_TRADE_USD", "0.50")
    try:
        configured = float(raw)
    except (TypeError, ValueError):
        raise ValueError("TRADER_MAX_LOSS_PER_TRADE_USD must be numeric")
    if not math.isfinite(configured) or configured <= 0:
        raise ValueError("TRADER_MAX_LOSS_PER_TRADE_USD must be positive and finite")
    return min(configured, HARD_MAX_PLANNED_LOSS_USD)


def broker_readiness_gate(symbol):
    """Analysis cannot pass without independently verified broker data."""
    return {
        "symbol": str(symbol or "").strip().upper(),
        "status": "NO TRADE",
        "reason": "Exness bid/ask quote and instrument contract specification are not connected and verified.",
        "broker_quote_verified": False,
        "contract_spec_verified": False,
        "max_planned_loss_usd": configured_risk_cap_usd(),
        "manual_only": True,
        "orders_placed": False,
    }


def _positive_number(value, name):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(name + " must be a finite number")
    if not math.isfinite(number) or number <= 0:
        raise ValueError(name + " must be greater than zero and finite")
    return number


def _cost(value, name):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(name + " must be a finite, non-negative number")
    if not math.isfinite(number) or number < 0:
        raise ValueError(name + " must be a finite, non-negative number")
    return number


def assess_planned_risk(*, symbol, side, entry, stop, lots, contract_size,
                        spread_cost_usd, commission_cost_usd,
                        slippage_reserve_usd, financing_reserve_usd,
                        broker_quote_verified, contract_spec_verified):
    """Return a fail-closed risk verdict for one proposed CFD/contract trade.

    Price risk = abs(entry-stop) * contract_size * lots.
    All cost reserves are USD totals for the whole proposed position.
    This conservative calculation is valid only when contract_size expresses
    USD P/L per 1.0 price move per lot; otherwise do not call this function
    until the broker's exact P/L convention is mapped.
    """
    symbol = str(symbol or "").strip().upper()
    side = str(side or "").strip().upper()
    if not symbol or side not in ("BUY", "SELL"):
        return {"status": "NO TRADE", "reason": "A symbol and BUY/SELL side are required."}
    try:
        risk_cap = configured_risk_cap_usd()
    except ValueError as exc:
        return {"status": "NO TRADE", "reason": str(exc)}
    if not broker_quote_verified:
        return {"status": "NO TRADE", "reason": "A current broker bid/ask quote is not verified."}
    if not contract_spec_verified:
        return {"status": "NO TRADE", "reason": "The broker contract specification is not verified."}

    try:
        entry = _positive_number(entry, "entry")
        stop = _positive_number(stop, "stop")
        lots = _positive_number(lots, "lots")
        contract_size = _positive_number(contract_size, "contract_size")
        costs = {
            "spread": _cost(spread_cost_usd, "spread_cost_usd"),
            "commission": _cost(commission_cost_usd, "commission_cost_usd"),
            "slippage_reserve": _cost(slippage_reserve_usd, "slippage_reserve_usd"),
            "financing_reserve": _cost(financing_reserve_usd, "financing_reserve_usd"),
        }
    except ValueError as exc:
        return {"status": "NO TRADE", "reason": str(exc)}

    if side == "BUY" and stop >= entry:
        return {"status": "NO TRADE", "reason": "A BUY stop must be below entry."}
    if side == "SELL" and stop <= entry:
        return {"status": "NO TRADE", "reason": "A SELL stop must be above entry."}

    price_risk = abs(entry - stop) * contract_size * lots
    total_costs = sum(costs.values())
    planned_loss = price_risk + total_costs
    if not math.isfinite(planned_loss):
        return {"status": "NO TRADE", "reason": "Risk calculation is not finite."}

    result = {
        "symbol": symbol,
        "side": side,
        "status": "PASS FOR MANUAL REVIEW" if planned_loss <= risk_cap else "NO TRADE",
        "price_risk_usd": round(price_risk, 6),
        "cost_reserves_usd": {k: round(v, 6) for k, v in costs.items()},
        "total_cost_reserve_usd": round(total_costs, 6),
        "planned_loss_usd": round(planned_loss, 6),
        "max_planned_loss_usd": risk_cap,
        "manual_only": True,
        "orders_placed": False,
    }
    if planned_loss > risk_cap:
        result["reason"] = "Price risk plus all cost reserves exceeds the configured hard risk cap."
    else:
        result["reason"] = "Risk is within the cap; this is not a trade recommendation or broker order."
    return result
