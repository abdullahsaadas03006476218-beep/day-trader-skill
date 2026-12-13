"""Fail-closed cost-inclusive risk arithmetic for five supported markets."""
import math
from railway_app.risk_gate import configured_risk_cap_usd


def _number(value, name, allow_zero=False):
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise ValueError(name + " must be numeric.")
    if not math.isfinite(n) or (n < 0 if allow_zero else n <= 0):
        raise ValueError(name + (" must be non-negative and finite." if allow_zero else " must be positive and finite."))
    return n


def audit_trade_costs(*, symbol, side, entry, stop, lots, contract_size,
                      spread_cost_usd, commission_cost_usd,
                      slippage_reserve_usd, financing_reserve_usd,
                      usd_jpy_bid=None, usd_jpy_ask=None,
                      conversion_quote_verified=False):
    """Estimate loss only. Caller-supplied values never become broker-verified facts."""
    symbol = str(symbol or "").strip().upper()
    side = str(side or "").strip().upper()
    if symbol not in ("BTCUSD", "XAUUSD", "EURUSD", "USDJPY", "GBPJPY"):
        raise ValueError("Use BTCUSD, XAUUSD, EURUSD, USDJPY or GBPJPY.")
    if side not in ("BUY", "SELL"):
        raise ValueError("side must be BUY or SELL.")
    entry = _number(entry, "entry")
    stop = _number(stop, "stop")
    lots = _number(lots, "lots")
    contract_size = _number(contract_size, "contract_size")
    costs = {
        "spread": _number(spread_cost_usd, "spread_cost_usd", True),
        "commission": _number(commission_cost_usd, "commission_cost_usd", True),
        "slippage_reserve": _number(slippage_reserve_usd, "slippage_reserve_usd", True),
        "financing_reserve": _number(financing_reserve_usd, "financing_reserve_usd", True),
    }
    if side == "BUY" and stop >= entry:
        raise ValueError("A BUY stop must be below entry.")
    if side == "SELL" and stop <= entry:
        raise ValueError("A SELL stop must be above entry.")

    raw_risk = abs(entry - stop) * contract_size * lots
    conversion = None
    if symbol in ("USDJPY", "GBPJPY"):
        if not conversion_quote_verified:
            raise ValueError("A fresh verified Exness USDJPY conversion quote is required for JPY-denominated P/L.")
        bid = _number(usd_jpy_bid, "usd_jpy_bid")
        ask = _number(usd_jpy_ask, "usd_jpy_ask")
        if ask < bid:
            raise ValueError("USDJPY ask must be greater than or equal to bid.")
        # Risk is a JPY liability: divide by USDJPY bid (conservative higher USD cost).
        price_risk_usd = raw_risk / bid
        conversion = {"symbol":"USDJPY","bid":bid,"ask":ask,"rate_used":bid,
                      "side":"bid_for_negative_liability"}
    else:
        price_risk_usd = raw_risk

    total_costs = sum(costs.values())
    planned_loss = price_risk_usd + total_costs
    if not all(math.isfinite(x) for x in (raw_risk, price_risk_usd, total_costs, planned_loss)):
        raise ValueError("Calculated risk is not finite.")
    cap = configured_risk_cap_usd()
    within = planned_loss <= cap
    return {
        "symbol":symbol,"side":side,
        "raw_price_risk":round(raw_risk,6),
        "raw_price_risk_currency":"JPY" if symbol in ("USDJPY","GBPJPY") else "USD",
        "conversion":conversion,
        "price_risk_usd":round(price_risk_usd,6),
        "cost_breakdown_usd":{k:round(v,6) for k,v in costs.items()},
        "total_cost_reserve_usd":round(total_costs,6),
        "estimated_planned_loss_usd":round(planned_loss,6),
        "max_planned_loss_usd":cap,
        "risk_math_status":"WITHIN_CAP" if within else "EXCEEDS_CAP",
        "decision":"NO TRADE","broker_quote_verified":False,
        "contract_spec_verified":False,"manual_only":True,"orders_placed":False,
        "reason":"Arithmetic only; broker data, swap and slippage remain unverified.",
        "limitations":[
            "All inputs are user-supplied and are not broker-verified.",
            "JPY conversion requires a fresh verified Exness USDJPY quote supplied by the caller.",
            "Contract size must match the exact Exness instrument convention.",
            "Spread, commission, slippage and financing must be conservatively reserved.",
            "Stops can fill worse than their trigger; realized loss can exceed this estimate.",
            "This is not a trade signal, order approval, or guarantee of maximum realized loss."
        ]
    }
