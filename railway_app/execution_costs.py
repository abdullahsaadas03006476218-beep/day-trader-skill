"""Historical spread observations and explicitly hypothetical slippage stress cases."""
import math

_SLIPPAGE_MULTIPLIERS = (0.25, 0.5, 1.0)


def _quantile(values, fraction):
    ordered = sorted(values)
    if not ordered:
        return None
    index = (len(ordered) - 1) * fraction
    lower = math.floor(index)
    upper = math.ceil(index)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower)


def build_execution_cost_profile(*, symbol, bid_ask_candles, contract_size,
                                 lots, conversion_quotes=None):
    """Summarize observed open/close spreads; stress slippage without claiming a bound.

    Spread is already reflected in side-correct historical fills. The USD amounts
    below are diagnostics per round trip at the supplied volume, not extra charges
    to add again to a two-sided backtest.
    """
    symbol = str(symbol or "").upper()
    if symbol not in ("BTCUSD", "XAUUSD", "EURUSD", "USDJPY", "GBPJPY"):
        raise ValueError("Unsupported symbol for execution-cost profile.")
    contract_size = float(contract_size)
    lots = float(lots)
    if not math.isfinite(contract_size) or contract_size <= 0:
        raise ValueError("contract_size must be positive and finite.")
    if not math.isfinite(lots) or lots <= 0:
        raise ValueError("lots must be positive and finite.")
    if not isinstance(bid_ask_candles, list) or not bid_ask_candles:
        raise ValueError("Two-sided historical candles are required.")
    conversion = {}
    if symbol in ("USDJPY", "GBPJPY"):
        if not isinstance(conversion_quotes, list) or not conversion_quotes:
            raise ValueError("JPY spread diagnostics require timestamp-matched USDJPY conversion quotes.")
        for item in conversion_quotes:
            stamp = item.get("time")
            bid_low = float(item.get("bid_low", item.get("bid", 0)))
            if not stamp or not math.isfinite(bid_low) or bid_low <= 0:
                raise ValueError("Invalid USDJPY conversion quote for spread diagnostics.")
            conversion[stamp] = bid_low

    spreads = []
    for candle in bid_ask_candles:
        if not isinstance(candle, dict) or not isinstance(candle.get("bid"), dict) or not isinstance(candle.get("ask"), dict):
            raise ValueError("Every candle must contain bid and ask OHLC.")
        for field in ("open", "close"):
            bid = float(candle["bid"][field])
            ask = float(candle["ask"][field])
            spread = ask - bid
            if not all(math.isfinite(v) and v > 0 for v in (bid, ask)) or spread < 0:
                raise ValueError("Bid/ask spread observations must be finite, positive and non-crossed.")
            spreads.append((candle["time"], spread))

    quote_spreads = [item[1] for item in spreads]
    p50 = _quantile(quote_spreads, 0.50)
    p95 = _quantile(quote_spreads, 0.95)
    maximum = max(quote_spreads)

    def usd_amount(price_difference, stamp):
        amount = price_difference * contract_size * lots
        if symbol in ("USDJPY", "GBPJPY"):
            rate = conversion.get(stamp)
            if rate is None:
                raise ValueError("Missing timestamp-matched USDJPY quote for spread conversion.")
            amount /= rate
        return amount

    # Convert each observed spread using its own timestamp; conservative JPY rate.
    spread_usd = [usd_amount(value, stamp) for stamp, value in spreads]
    p50_usd = _quantile(spread_usd, 0.50)
    p95_usd = _quantile(spread_usd, 0.95)
    max_usd = max(spread_usd)
    stress = []
    for multiplier in _SLIPPAGE_MULTIPLIERS:
        # Assumes additional adverse slippage on both entry and exit, each equal
        # to multiplier * observed p95 spread. This is a scenario, not measured
        # slippage and not a statistical or broker-guaranteed upper bound.
        reserve = 2.0 * multiplier * p95_usd
        stress.append({
            "adverse_slippage_per_fill_as_p95_spread_multiple": multiplier,
            "hypothetical_round_trip_slippage_reserve_usd": round(reserve, 6),
            "sensitivity_only": True,
            "not_a_bound_or_guarantee": True,
        })

    return {
        "status": "HISTORICAL_SPREAD_PROFILE",
        "source": "Exness account-scoped historical bid/ask candles",
        "observations": len(spreads),
        "observation_method": "per-candle open and close ask-minus-bid; no high/low pairing",
        "volume_lots": lots,
        "contract_size": contract_size,
        "spread_quote_currency": "JPY" if symbol in ("USDJPY", "GBPJPY") else "USD",
        "spread_quote_units": {
            "median": round(p50, 8),
            "p95": round(p95, 8),
            "maximum": round(maximum, 8),
        },
        "spread_cost_usd_at_volume": {
            "median": round(p50_usd, 6),
            "p95": round(p95_usd, 6),
            "maximum": round(max_usd, 6),
            "note": "Observed one-spread crossing at the supplied volume; already embedded in side-correct bid/ask backtest fills.",
        },
        "slippage_stress_scenarios": stress,
        "slippage_verified": False,
        "slippage_bounded": False,
        "swap_verified": False,
        "risk_budget_verified": False,
        "decision": "NO TRADE",
        "trade_execution": "disabled",
        "orders_placed": False,
    }
