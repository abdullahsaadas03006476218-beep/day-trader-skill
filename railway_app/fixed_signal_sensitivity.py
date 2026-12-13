"""Fixed-candidate risk sensitivity across stop distances and slippage scenarios.

This is a diagnostic grid, not a trade simulator: all directional signals are
measured independently so stop multipliers cannot change the candidate set by
changing simulated holding periods. Overlapping candidates are intentionally
retained and must not be interpreted as executable trades.
"""
from railway_app.backtest import _atr, _ema, _rsi

STOP_MULTIPLIERS = (0.5, 0.75, 1.0, 1.25, 1.5)


def _build_rejection_diagnostics(candidates, slippage_scenarios, risk_cap_usd):
    """Rank the closest candidates for every fixed stop/cost scenario."""
    groups = []
    for partition in ("train", "out_of_sample"):
        subset = [item for item in candidates if item["partition"] == partition]
        for stop_atr in STOP_MULTIPLIERS:
            for scenario in slippage_scenarios:
                key = str(scenario["adverse_slippage_per_fill_as_p95_spread_multiple"])
                ranked = []
                for item in subset:
                    result = item["stop_scenarios"][str(stop_atr)][key]
                    planned = float(result["planned_loss_usd"])
                    ranked.append({
                        "signal_time": item["signal_time"],
                        "entry_time": item["entry_time"],
                        "side": item["side"],
                        "planned_loss_usd": round(planned, 6),
                        "risk_cap_gap_usd": round(max(0.0, planned - risk_cap_usd), 6),
                        "risk_cap_headroom_usd": round(max(0.0, risk_cap_usd - planned), 6),
                        "within_risk_cap": bool(result["within_risk_cap"]),
                        "rejection_reason": (
                            None if result["within_risk_cap"]
                            else "PLANNED_LOSS_EXCEEDS_RISK_CAP"
                        ),
                    })
                ranked.sort(key=lambda row: (row["planned_loss_usd"], row["signal_time"]))
                feasible = sum(1 for row in ranked if row["within_risk_cap"])
                groups.append({
                    "partition": partition,
                    "stop_atr": stop_atr,
                    "slippage_p95_spread_multiple_per_fill": float(key),
                    "candidate_signals": len(ranked),
                    "feasible_signals": feasible,
                    "rejected_signals": len(ranked) - feasible,
                    "closest_candidate": ranked[0] if ranked else None,
                    "closest_candidates": ranked[:5],
                    "risk_cap_usd": float(risk_cap_usd),
                    "decision": "NO TRADE",
                })
    return {
        "status": "PER_SIGNAL_RISK_REJECTION_DIAGNOSTICS",
        "method": "Each fixed candidate is ranked by planned loss for every stop/slippage combination.",
        "scenario_count": len(groups),
        "risk_cap_usd": float(risk_cap_usd),
        "scenarios": groups,
        "limitations": [
            "These are planned-risk arithmetic diagnostics, not realized-loss guarantees.",
            "Unverified swap and execution slippage still block risk-budget verification.",
            "Signals are independently assessed and may overlap; this is not an executable sequence.",
        ],
        "decision": "NO TRADE",
        "trade_execution": "disabled",
        "orders_placed": False,
    }


def build_fixed_signal_cost_sensitivity(*, candles, bid_ask_candles, symbol,
                                         lots, contract_size, risk_cap_usd,
                                         slippage_scenarios,
                                         conversion_quotes=None,
                                         max_hold_bars=24,
                                         train_fraction=0.70):
    symbol = str(symbol).upper()
    if not isinstance(candles, list) or len(candles) < 160:
        raise ValueError("At least 160 midpoint candles are required.")
    if not isinstance(bid_ask_candles, list) or len(bid_ask_candles) != len(candles):
        raise ValueError("Two-sided candles must match the midpoint candle set.")
    lots, contract_size = float(lots), float(contract_size)
    risk_cap_usd = float(risk_cap_usd)
    if lots <= 0 or contract_size <= 0 or risk_cap_usd <= 0:
        raise ValueError("lots, contract_size and risk_cap_usd must be positive.")
    if not slippage_scenarios:
        raise ValueError("At least one slippage scenario is required.")

    usable = candles[:-1]
    quotes = bid_ask_candles[:-1]
    if any(c.get("time") != q.get("time") for c, q in zip(usable, quotes)):
        raise ValueError("Midpoint and bid/ask timestamps must match exactly.")
    fx = {}
    if symbol in ("USDJPY", "GBPJPY"):
        for item in conversion_quotes or []:
            rate = float(item.get("bid_low", item.get("bid", 0)))
            if rate <= 0:
                raise ValueError("JPY risk sensitivity requires positive USDJPY bid lows.")
            fx[item["time"]] = rate
        if any(c["time"] not in fx for c in usable):
            raise ValueError("JPY risk sensitivity requires timestamp-matched USDJPY quotes.")

    closes = [float(c["close"]) for c in usable]
    split = int(len(usable) * train_fraction)
    candidates = []
    for signal_i in range(50, len(usable) - 1):
        history = closes[:signal_i + 1]
        close = closes[signal_i]
        e20, e50 = _ema(history[-20:], 20), _ema(history[-50:], 50)
        rsi = _rsi(history)
        side = "BUY" if close > e20 > e50 and rsi >= 55 else (
            "SELL" if close < e20 < e50 and rsi <= 45 else None)
        if side is None:
            continue
        atr = _atr(usable, signal_i)
        if atr <= 0:
            continue
        entry_i = signal_i + 1
        entry_bar = quotes[entry_i]
        entry_spread = float(entry_bar["ask"]["open"]) - float(entry_bar["bid"]["open"])
        if entry_spread < 0:
            raise ValueError("Crossed bid/ask entry quote in fixed-signal sensitivity.")
        holding_end = min(len(usable) - 1, entry_i + max_hold_bars - 1)
        conversion_rate = (min(fx[usable[k]["time"]] for k in range(entry_i, holding_end + 1))
                           if symbol in ("USDJPY", "GBPJPY") else 1.0)
        split_name = "train" if signal_i < split - 1 else "out_of_sample"
        per_stop = {}
        for stop_atr in STOP_MULTIPLIERS:
            price_risk = (atr * stop_atr + entry_spread) * contract_size * lots
            base_risk_usd = price_risk / conversion_rate
            per_scenario = {}
            for scenario in slippage_scenarios:
                reserve = float(scenario["hypothetical_round_trip_slippage_reserve_usd"])
                planned = base_risk_usd + reserve
                key = str(scenario["adverse_slippage_per_fill_as_p95_spread_multiple"])
                per_scenario[key] = {
                    "planned_loss_usd": round(planned, 6),
                    "slippage_reserve_usd": round(reserve, 6),
                    "within_risk_cap": planned <= risk_cap_usd,
                }
            per_stop[str(stop_atr)] = per_scenario
        candidates.append({
            "signal_time": usable[signal_i]["time"],
            "entry_time": usable[entry_i]["time"],
            "side": side,
            "partition": split_name,
            "atr": round(atr, 8),
            "entry_spread_quote_units": round(entry_spread, 8),
            "conservative_usdjpy_bid_low": round(conversion_rate, 8) if symbol in ("USDJPY", "GBPJPY") else None,
            "stop_scenarios": per_stop,
        })

    summaries = []
    for partition in ("train", "out_of_sample"):
        subset = [c for c in candidates if c["partition"] == partition]
        for stop_atr in STOP_MULTIPLIERS:
            for scenario in slippage_scenarios:
                key = str(scenario["adverse_slippage_per_fill_as_p95_spread_multiple"])
                rows = [c["stop_scenarios"][str(stop_atr)][key] for c in subset]
                feasible = sum(1 for row in rows if row["within_risk_cap"])
                risks = [row["planned_loss_usd"] for row in rows]
                summaries.append({
                    "partition": partition,
                    "stop_atr": stop_atr,
                    "slippage_p95_spread_multiple_per_fill": float(key),
                    "candidate_signals": len(rows),
                    "feasible_signals": feasible,
                    "infeasible_signals": len(rows) - feasible,
                    "minimum_planned_loss_usd": min(risks) if risks else None,
                    "maximum_planned_loss_usd": max(risks) if risks else None,
                    # Arithmetic thresholds only: these do not change the configured cap.
                    "risk_cap_required_for_at_least_one_signal_usd": min(risks) if risks else None,
                    "risk_cap_required_for_all_signals_usd": max(risks) if risks else None,
                    "risk_cap_usd": risk_cap_usd,
                })
    rejection_diagnostics = _build_rejection_diagnostics(
        candidates, slippage_scenarios, risk_cap_usd)
    return {
        "status": "FIXED_SIGNAL_COMBINED_COST_SENSITIVITY",
        "candidate_set_method": "all valid EMA20/EMA50/RSI directional signals, independently evaluated; no overlap suppression",
        "candidate_set_is_identical_across_all_scenarios": True,
        "candidate_signal_count": len(candidates),
        "candidate_signal_counts_by_partition": {
            "train": sum(1 for c in candidates if c["partition"] == "train"),
            "out_of_sample": sum(1 for c in candidates if c["partition"] == "out_of_sample"),
        },
        "stop_multipliers_atr": list(STOP_MULTIPLIERS),
        "slippage_scenarios": [
            {"per_fill_p95_spread_multiple": float(x["adverse_slippage_per_fill_as_p95_spread_multiple"]),
             "round_trip_reserve_usd": float(x["hypothetical_round_trip_slippage_reserve_usd"])}
            for x in slippage_scenarios
        ],
        "summary": summaries,
        "rejection_diagnostics": rejection_diagnostics,
        "candidate_signals": candidates,
        "limitations": [
            "Candidate signals are evaluated independently; overlapping signals are retained and are not an executable trade sequence.",
            "The same candidate signal set is used for every stop and slippage combination; this isolates planned-risk arithmetic from simulated holding-period changes.",
            "Slippage values are hypothetical sensitivity reserves, not measured bounds or broker guarantees.",
            "Swap is excluded because the API field units remain undocumented; risk-budget verification remains false.",
            "Required-cap thresholds are arithmetic feasibility diagnostics, not recommendations to increase the configured risk cap.",
            "This diagnostic does not validate strategy profitability or authorize trading."
        ],
        "sensitivity_only": True,
        "not_a_trade_recommendation": True,
        "decision": "NO TRADE",
        "trade_execution": "disabled",
        "orders_placed": False,
    }
