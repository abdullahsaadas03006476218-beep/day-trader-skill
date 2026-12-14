"""Fail-closed cost-inclusive risk arithmetic for five supported markets."""
import math
from datetime import datetime, timezone
from railway_app.risk_gate import configured_risk_cap_usd

MAX_CONVERSION_TICK_AGE_SECONDS = 5.0
MAX_CONVERSION_FUTURE_SKEW_SECONDS = 2.0


def _number(value, name, allow_zero=False):
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise ValueError(name + " must be numeric.")
    if not math.isfinite(n) or (n < 0 if allow_zero else n <= 0):
        raise ValueError(name + (" must be non-negative and finite." if allow_zero else " must be positive and finite."))
    return n


def _verified_usdjpy_quote(quote):
    if not isinstance(quote, dict):
        raise ValueError("A fresh server-retrieved Exness USDJPY tick is required for JPY-denominated P/L.")
    if (str(quote.get("symbol", "")).upper() != "USDJPY"
            or quote.get("source") != "Exness account ticks WebSocket"
            or quote.get("fresh") is not True
            or quote.get("broker_quote_verified") is not True):
        raise ValueError("The server-retrieved USDJPY quote is not verified and fresh.")
    try:
        timestamp = datetime.fromisoformat(str(quote.get("timestamp", "")).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("The verified USDJPY quote timestamp is invalid.")
    if timestamp.tzinfo is None:
        raise ValueError("The verified USDJPY quote timestamp must include a timezone.")
    age = (datetime.now(timezone.utc) - timestamp.astimezone(timezone.utc)).total_seconds()
    if not -MAX_CONVERSION_FUTURE_SKEW_SECONDS <= age <= MAX_CONVERSION_TICK_AGE_SECONDS:
        raise ValueError("The Exness USDJPY conversion quote is stale.")
    bid = _number(quote.get("bid"), "usd_jpy_bid")
    ask = _number(quote.get("ask"), "usd_jpy_ask")
    if ask < bid:
        raise ValueError("USDJPY ask must be greater than or equal to bid.")
    return bid, ask, timestamp


def _verified_contract_conditions(conditions, symbol, supplied_contract_size, lots):
    if not isinstance(conditions, dict) or conditions.get("source") != "Exness account instrument-conditions REST endpoint":
        raise ValueError("Fresh server-retrieved Exness instrument conditions are required for contract and volume validation.")
    values = conditions.get("values")
    if (not isinstance(values, dict) or str(values.get("instrument", "")).upper() != symbol
            or conditions.get("contract_spec_verified") is not True):
        raise ValueError("Exness contract conditions are missing, mismatched or unverified.")
    broker_contract = _number(values.get("contract_size"), "broker_contract_size")
    minimum = _number(values.get("volume_min"), "broker_volume_min")
    step = _number(values.get("volume_step"), "broker_volume_step")
    maximum = _number(values.get("volume_max"), "broker_volume_max") if values.get("volume_max") is not None else None
    if not math.isclose(supplied_contract_size, broker_contract, rel_tol=1e-9, abs_tol=1e-9):
        raise ValueError("Supplied contract_size does not match the current Exness instrument conditions.")
    if lots < minimum - 1e-10 or (maximum is not None and lots > maximum + 1e-10):
        raise ValueError("Lots are outside the current Exness minimum/maximum volume limits.")
    increments = (lots - minimum) / step
    if not math.isclose(increments, round(increments), rel_tol=0, abs_tol=1e-7):
        raise ValueError("Lots do not align with the current Exness volume step.")
    return {
        "contract_size": broker_contract,
        "volume_min": minimum,
        "volume_max": maximum,
        "volume_step": step,
        "source": conditions["source"],
        "retrieved_at": conditions.get("retrieved_at"),
    }


def audit_trade_costs(*, symbol, side, entry, stop, lots, contract_size,
                      spread_cost_usd, commission_cost_usd,
                      slippage_reserve_usd, financing_reserve_usd,
                      conversion_quote=None, instrument_conditions=None):
    """Estimate loss only; JPY conversion must be a fresh server-retrieved Exness tick."""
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

    contract_audit = None
    contract_spec_verified = False
    if instrument_conditions is not None:
        contract_audit = _verified_contract_conditions(instrument_conditions, symbol, contract_size, lots)
        contract_spec_verified = True

    raw_risk = abs(entry - stop) * contract_size * lots
    conversion = None
    if symbol in ("USDJPY", "GBPJPY"):
        bid, ask, timestamp = _verified_usdjpy_quote(conversion_quote)
        # A stop loss is a JPY liability: divide by USDJPY bid (conservative higher USD cost).
        price_risk_usd = raw_risk / bid
        conversion = {
            "symbol": "USDJPY", "bid": bid, "ask": ask, "rate_used": bid,
            "side": "bid_for_negative_liability",
            "source": "Exness account ticks WebSocket",
            "timestamp": timestamp.isoformat(),
            "quote_verified": True,
        }
    else:
        price_risk_usd = raw_risk

    total_costs = sum(costs.values())
    planned_loss = price_risk_usd + total_costs
    if not all(math.isfinite(x) for x in (raw_risk, price_risk_usd, total_costs, planned_loss)):
        raise ValueError("Calculated risk is not finite.")
    cap = configured_risk_cap_usd()
    within = planned_loss <= cap
    return {
        "symbol": symbol, "side": side,
        "raw_price_risk": round(raw_risk, 6),
        "raw_price_risk_currency": "JPY" if symbol in ("USDJPY", "GBPJPY") else "USD",
        "conversion": conversion,
        "price_risk_usd": round(price_risk_usd, 6),
        "cost_breakdown_usd": {k: round(v, 6) for k, v in costs.items()},
        "total_cost_reserve_usd": round(total_costs, 6),
        "estimated_planned_loss_usd": round(planned_loss, 6),
        "max_planned_loss_usd": cap,
        "risk_math_status": "WITHIN_CAP" if within else "EXCEEDS_CAP",
        "risk_budget_verified": False,
        "cost_inputs_verified": False,
        "swap_unit_verified": False,
        "slippage_bounded": False,
        "cost_audit_status": "ESTIMATE_ONLY",
        "decision": "NO TRADE", "broker_quote_verified": False,
        "contract_spec_verified": contract_spec_verified,
        "broker_contract_audit": contract_audit,
        "manual_only": True, "orders_placed": False,
        "reason": "Arithmetic only; full broker costs, swap and slippage remain unverified.",
        "limitations": [
            "Entry, stop, volume, contract size and cost reserves remain caller-supplied.",
            "JPY conversion uses a fresh USDJPY tick retrieved by the server from the Exness read-only stream.",
            "Contract size and lot increments are verified against live Exness conditions only when broker_contract_audit is present.",
            "Spread, commission, slippage and financing must be conservatively reserved.",
            "Swap charge units and execution slippage remain unverified.",
            "Stops can fill worse than their trigger; realized loss can exceed this estimate.",
            "This is not a trade signal, order approval, or guarantee of maximum realized loss."
        ]
    }
