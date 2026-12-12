"""Cost-inclusive trade-plan arithmetic. This endpoint never approves or places orders."""
import math
from railway_app.risk_gate import configured_risk_cap_usd


def _positive(value, name):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(name + " must be numeric.")
    if not math.isfinite(number) or number <= 0:
        raise ValueError(name + " must be positive and finite.")
    return number


def _nonnegative(value, name):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(name + " must be numeric.")
    if not math.isfinite(number) or number < 0:
        raise ValueError(name + " must be non-negative and finite.")
    return number


def audit_trade_costs(*, symbol, side, entry, stop, lots, contract_size,
                      spread_cost_usd, commission_cost_usd,
                      slippage_reserve_usd, financing_reserve_usd):
    """Estimate worst-case planned loss from user-supplied values; always fail closed.

    contract_size must represent USD P/L per 1.0 price move per lot for the
    selected broker instrument. All cost inputs are total USD per round trip.
    User-supplied inputs are not treated as verified broker facts.
    """
    symbol = str(symbol or "").strip().upper()
    side = str(side or "").strip().upper()
    if symbol not in ("BTCUSD", "XAUUSD"):
        raise ValueError("Use BTCUSD or XAUUSD.")
    if side not in ("BUY", "SELL"):
        raise ValueError("side must be BUY or SELL.")

    entry = _positive(entry, "entry")
    stop = _positive(stop, "stop")
    lots = _positive(lots, "lots")
    contract_size = _positive(contract_size, "contract_size")
    costs = {
        "spread": _nonnegative(spread_cost_usd, "spread_cost_usd"),
        "commission": _nonnegative(commission_cost_usd, "commission_cost_usd"),
        "slippage_reserve": _nonnegative(slippage_reserve_usd, "slippage_reserve_usd"),
        "financing_reserve": _nonnegative(financing_reserve_usd, "financing_reserve_usd"),
    }
    if side == "BUY" and stop >= entry:
        raise ValueError("A BUY stop must be below entry.")
    if side == "SELL" and stop <= entry:
        raise ValueError("A SELL stop must be above entry.")

    cap = configured_risk_cap_usd()
    price_risk = abs(entry - stop) * contract_size * lots
    total_costs = sum(costs.values())
    planned_loss = price_risk + total_costs
    if not all(math.isfinite(x) for x in (price_risk, total_costs, planned_loss)):
        raise ValueError("Calculated risk is not finite.")

    within_cap = planned_loss <= cap
    return {
        "symbol": symbol,
        "side": side,
        "inputs": {
            "entry": entry, "stop": stop, "lots": lots,
            "contract_size_usd_per_price_unit_per_lot": contract_size,
            "costs_are_round_trip_usd_totals": True
        },
        "price_risk_usd": round(price_risk, 6),
        "cost_breakdown_usd": {key: round(value, 6) for key, value in costs.items()},
        "total_cost_reserve_usd": round(total_costs, 6),
        "estimated_planned_loss_usd": round(planned_loss, 6),
        "max_planned_loss_usd": cap,
        "risk_math_status": "WITHIN_CAP" if within_cap else "EXCEEDS_CAP",
        "decision": "NO TRADE",
        "broker_quote_verified": False,
        "contract_spec_verified": False,
        "manual_only": True,
        "orders_placed": False,
        "reason": (
            "Estimate is within the risk ceiling, but Railway has no verified live Exness bid/ask or broker contract specification. This endpoint cannot approve a trade."
            if within_cap else
            "Estimated price risk plus all round-trip cost reserves exceeds the hard risk ceiling."
        ),
        "limitations": [
            "All inputs are user-supplied estimates, not live broker-verified values.",
            "contract_size must match the broker's exact USD P/L convention for this instrument.",
            "Spread, commission, slippage and financing can change; include conservative round-trip reserves.",
            "A stop may fill worse than its trigger during gaps or fast markets; actual loss can exceed this estimate.",
            "This is arithmetic only, not a trade signal, order approval, or guarantee of maximum realized loss."
        ]
    }
