"""Deterministic, cost-aware historical backtesting. Never places orders."""
from datetime import datetime, timezone
import math

HARD_RISK_CAP_USD = 0.50


def _number(value, name, allow_zero=False):
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise ValueError(name + " must be numeric.")
    import math
    if not math.isfinite(result) or (result < 0 if allow_zero else result <= 0):
        raise ValueError(name + (" must be non-negative." if allow_zero else " must be positive."))
    return result


def _ema(values, period):
    alpha = 2.0 / (period + 1.0)
    value = values[0]
    for item in values[1:]:
        value = alpha * item + (1.0 - alpha) * value
    return value


def _rsi(values, period=14):
    changes = [values[i] - values[i-1] for i in range(1, len(values))]
    tail = changes[-period:]
    gains = sum(max(x, 0.0) for x in tail) / period
    losses = sum(max(-x, 0.0) for x in tail) / period
    if losses == 0:
        return 100.0 if gains > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + gains / losses)


def _atr(candles, end, period=14):
    values = []
    for i in range(end-period+1, end+1):
        previous = float(candles[i-1]["close"])
        high, low = float(candles[i]["high"]), float(candles[i]["low"])
        values.append(max(high-low, abs(high-previous), abs(low-previous)))
    return sum(values) / len(values)


def _wilson_win_rate_interval(wins, trades):
    """95% Wilson interval for positive-PnL frequency; not adjusted for trade dependence."""
    if trades <= 0:
        return None
    z = 1.959963984540054
    observed = wins / trades
    z2 = z * z
    denominator = 1.0 + z2 / trades
    center = (observed + z2 / (2.0 * trades)) / denominator
    margin = (z * math.sqrt(
        observed * (1.0 - observed) / trades + z2 / (4.0 * trades * trades)
    ) / denominator)
    return {
        "lower_pct": round(max(0.0, center - margin) * 100.0, 2),
        "upper_pct": round(min(1.0, center + margin) * 100.0, 2),
        "method": "95% Wilson score interval",
        "assumption": "Treats trade outcomes as independent; serial dependence is not adjusted.",
    }


def _stats(trades, equity_curve, initial_equity=0.0):
    pnls = [item["net_pnl_usd"] for item in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gross_profit, gross_loss = sum(wins), abs(sum(losses))
    peak, max_dd = initial_equity, 0.0
    for equity in equity_curve:
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(100.0 * len(wins) / len(trades), 2) if trades else 0.0,
        "win_rate_95_ci_pct": _wilson_win_rate_interval(len(wins), len(trades)),
        "sample_size_warning": "Small sample; do not treat win rate as calibrated." if len(trades) < 30 else None,
        "net_pnl_usd": round(sum(pnls), 6),
        "gross_profit_usd": round(gross_profit, 6),
        "gross_loss_usd": round(gross_loss, 6),
        "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss else (None if not gross_profit else "infinite"),
        "expectancy_usd_per_trade": round(sum(pnls) / len(pnls), 6) if pnls else 0.0,
        "max_drawdown_usd": round(max_dd, 6),
        "average_win_usd": round(sum(wins) / len(wins), 6) if wins else 0.0,
        "average_loss_usd": round(sum(losses) / len(losses), 6) if losses else 0.0
    }



def _normalize_usdjpy_quotes(quotes, candle_times):
    """Require one timestamp-matched USDJPY bid/ask quote per market candle."""
    if not isinstance(quotes, list) or not quotes:
        raise ValueError("JPY backtests require timestamp-matched historical USDJPY bid/ask quotes.")
    normalized = {}
    previous_time = None
    for quote in quotes:
        try:
            stamp = datetime.fromisoformat(str(quote["time"]).replace("Z", "+00:00"))
            bid, ask = float(quote["bid"]), float(quote["ask"])
            bid_low = float(quote.get("bid_low", bid))
            ask_high = float(quote.get("ask_high", ask))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Every USDJPY quote needs time, bid and ask.") from exc
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("USDJPY quote timestamps must include an explicit timezone.")
        if (not all(math.isfinite(x) and x > 0 for x in (bid, ask, bid_low, ask_high))
                or ask < bid or bid_low > bid or ask_high < ask):
            raise ValueError("USDJPY historical bid/ask OHLC bounds must be finite, positive, ordered and non-crossed.")
        stamp = stamp.astimezone(timezone.utc)
        if previous_time is not None and stamp <= previous_time:
            raise ValueError("USDJPY quotes must be strictly chronological.")
        previous_time = stamp
        normalized[stamp.isoformat()] = {
            "bid": bid, "ask": ask, "bid_low": bid_low, "ask_high": ask_high
        }
    missing = [stamp for stamp in candle_times if stamp not in normalized]
    if missing:
        raise ValueError("USDJPY quotes must exactly match every market-candle timestamp; missing " + str(len(missing)) + ".")
    return normalized


def _convert_jpy_pnl_to_usd(amount_jpy, quote):
    """Conservative OHLC-bounded conversion for intrabar exits.

    Positive JPY proceeds use the highest ask in the exit candle (least USD
    proceeds); negative JPY liabilities use the lowest bid (largest USD loss).
    """
    rate = quote["ask_high"] if amount_jpy >= 0 else quote["bid_low"]
    return amount_jpy / rate, rate, ("ask" if amount_jpy >= 0 else "bid")


def _run_segment(candles, start_index, end_index, *, symbol, interval, lots,
                 contract_size, costs, max_loss_usd, stop_atr, target_r,
                 max_hold_bars, pnl_currency, conversion_quotes, execution_candles=None,
                 min_lots=None, research_only_ignore_risk_limit=False):
    trades, equity_curve = [], []
    diagnostics = {
        "bars_evaluated": 0,
        "bars_skipped_while_position_open": 0,
        "no_signal_bars": 0,
        "buy_signals": 0,
        "sell_signals": 0,
        "invalid_atr_signals": 0,
        "risk_limit_rejections": 0,
        "eligible_entries": 0,
        "executed_trades": 0,
        "risk_limit_bypassed_for_research": 0,
        "realized_risk_cap_breaches": 0,
        "maximum_realized_loss_usd": 0.0
    }
    equity = 0.0
    rejected_planned_losses = []
    minimum_volume_risks = []
    next_signal_index = max(50, start_index - 1)
    execution_candles = execution_candles or candles
    closes = [float(c["close"]) for c in candles]
    for signal_i in range(max(50, start_index-1), end_index-1):
        if signal_i < next_signal_index:
            diagnostics["bars_skipped_while_position_open"] += 1
            continue  # one position at a time; no overlapping simulated exposure
        # Signal is evaluated at a completed candle; entry is next candle open.
        history = closes[:signal_i+1]
        if len(history) < 50:
            continue
        diagnostics["bars_evaluated"] += 1
        close = closes[signal_i]
        e20, e50 = _ema(history[-20:], 20), _ema(history[-50:], 50)
        rsi = _rsi(history)
        atr = _atr(candles, signal_i)
        side = "BUY" if close > e20 > e50 and rsi >= 55 else (
            "SELL" if close < e20 < e50 and rsi <= 45 else None)
        if side is None:
            diagnostics["no_signal_bars"] += 1
            continue
        diagnostics["buy_signals" if side == "BUY" else "sell_signals"] += 1
        if atr <= 0:
            diagnostics["invalid_atr_signals"] += 1
            continue
        direction = 1.0 if side == "BUY" else -1.0
        entry_i = signal_i + 1
        entry_bar = execution_candles[entry_i]
        entry_side = ("ask" if side == "BUY" else "bid") if "bid" in entry_bar else None
        entry = float(entry_bar[entry_side]["open"] if entry_side else entry_bar["open"])
        stop_distance = atr * stop_atr
        entry_spread = 0.0
        if "bid" in entry_bar:
            entry_spread = float(entry_bar["ask"]["open"]) - float(entry_bar["bid"]["open"])
        # A stop is triggered on the exit side, so planned price risk includes
        # the entry spread as well as the ATR stop distance.
        price_risk = (stop_distance + entry_spread) * contract_size * lots
        stop = entry - direction * stop_distance
        target = entry + direction * stop_distance * target_r
        last_i = min(end_index-1, entry_i + max_hold_bars - 1)
        risk_conversion_rate = None
        if pnl_currency == "JPY":
            # Planned risk must use information available at entry, never a
            # future USDJPY low from the holding window. Exit P&L is converted
            # separately with conservative exit-candle extremes below.
            risk_conversion_rate = conversion_quotes[candles[entry_i]["time"]]["bid"]
            price_risk_usd = price_risk / risk_conversion_rate
        else:
            price_risk_usd = price_risk
        planned_loss = price_risk_usd + costs
        if min_lots is not None:
            minimum_volume_risks.append(price_risk_usd * (min_lots / lots) + costs)
        if planned_loss > max_loss_usd:
            diagnostics["risk_limit_rejections"] += 1
            rejected_planned_losses.append(planned_loss)
            if not research_only_ignore_risk_limit:
                continue
            diagnostics["risk_limit_bypassed_for_research"] += 1
        diagnostics["eligible_entries"] += 1
        exit_price, exit_reason, exit_i = None, None, None
        for j in range(entry_i, last_i+1):
            bar = execution_candles[j]
            exit_side = ("bid" if side == "BUY" else "ask") if "bid" in bar else None
            prices = bar[exit_side] if exit_side else bar
            o, h, l = float(prices["open"]), float(prices["high"]), float(prices["low"])
            if side == "BUY":
                stop_hit, target_hit = l <= stop, h >= target
                if stop_hit:  # stop wins if both levels are touched in one bar
                    exit_price = min(o, stop) if o < stop else stop
                    exit_reason = "stop"
                elif target_hit:
                    exit_price, exit_reason = target, "target"
            else:
                stop_hit, target_hit = h >= stop, l <= target
                if stop_hit:
                    exit_price = max(o, stop) if o > stop else stop
                    exit_reason = "stop"
                elif target_hit:
                    exit_price, exit_reason = target, "target"
            if exit_reason:
                exit_i = j
                break
        if exit_price is None:
            exit_i = last_i
            final_bar = execution_candles[exit_i]
            final_side = ("bid" if side == "BUY" else "ask") if "bid" in final_bar else None
            exit_price = float(final_bar[final_side]["close"] if final_side else final_bar["close"])
            exit_reason = "time_or_segment_end"
        gross_quote = (exit_price-entry) * direction * contract_size * lots
        if pnl_currency == "JPY":
            gross, conversion_rate, conversion_side = _convert_jpy_pnl_to_usd(
                gross_quote, conversion_quotes[candles[exit_i]["time"]])
        else:
            gross, conversion_rate, conversion_side = gross_quote, None, None
        net = gross - costs
        realized_loss = max(0.0, -net)
        risk_cap_breached = realized_loss > max_loss_usd
        if risk_cap_breached:
            diagnostics["realized_risk_cap_breaches"] += 1
        diagnostics["maximum_realized_loss_usd"] = max(
            diagnostics["maximum_realized_loss_usd"], realized_loss
        )
        equity += net
        equity_curve.append(equity)
        trades.append({
            "symbol": symbol, "interval": interval, "side": side,
            "entry_time": candles[entry_i]["time"], "exit_time": candles[exit_i]["time"],
            "entry": round(entry, 8), "stop": round(stop, 8),
            "target": round(target, 8), "exit": round(exit_price, 8),
            "exit_reason": exit_reason, "quote_currency": pnl_currency,
            "price_risk_quote": round(price_risk, 6),
            "planned_risk_conversion_rate": (
                round(risk_conversion_rate, 8) if risk_conversion_rate is not None else None
            ),
            "price_risk_usd": round(price_risk_usd, 6),
            "costs_usd": round(costs, 6), "planned_loss_usd": round(planned_loss, 6),
            "realized_loss_usd": round(realized_loss, 6),
            "risk_cap_breached": risk_cap_breached,
            "gross_pnl_quote": round(gross_quote, 6),
            "gross_pnl_usd": round(gross, 6), "net_pnl_usd": round(net, 6),
            "pnl_conversion_rate": conversion_rate, "pnl_conversion_side": conversion_side
        })
        diagnostics["executed_trades"] += 1
        next_signal_index = exit_i + 1
    diagnostics["risk_rejection_planned_loss_usd"] = ({
        "minimum": round(min(rejected_planned_losses), 6),
        "maximum": round(max(rejected_planned_losses), 6),
        "average": round(sum(rejected_planned_losses) / len(rejected_planned_losses), 6),
        "rejections": len(rejected_planned_losses)
    } if rejected_planned_losses else {
        "minimum": None, "maximum": None, "average": None, "rejections": 0
    })
    diagnostics["minimum_volume_feasibility"] = ({
        "status": (
            "MIN_VOLUME_EXCEEDS_RISK_BUDGET"
            if all(risk > max_loss_usd for risk in minimum_volume_risks)
            else "MIN_VOLUME_WITHIN_RISK_BUDGET"
            if all(risk <= max_loss_usd for risk in minimum_volume_risks)
            else "MIXED_SIGNAL_FEASIBILITY"
        ),
        "broker_minimum_lots": min_lots,
        "signals_checked": len(minimum_volume_risks),
        "minimum_planned_loss_usd": round(min(minimum_volume_risks), 6),
        "maximum_planned_loss_usd": round(max(minimum_volume_risks), 6),
        "average_planned_loss_usd": round(sum(minimum_volume_risks) / len(minimum_volume_risks), 6),
        "feasible_signals": sum(1 for risk in minimum_volume_risks if risk <= max_loss_usd),
        "infeasible_signals": sum(1 for risk in minimum_volume_risks if risk > max_loss_usd),
        "risk_cap_usd": max_loss_usd,
    } if min_lots is not None and minimum_volume_risks else {
        "status": "NO_DIRECTIONAL_SIGNALS" if min_lots is not None else "NOT_ASSESSED",
        "broker_minimum_lots": min_lots,
        "signals_checked": 0,
        "minimum_planned_loss_usd": None,
        "maximum_planned_loss_usd": None,
        "average_planned_loss_usd": None,
        "feasible_signals": 0,
        "infeasible_signals": 0,
        "risk_cap_usd": max_loss_usd,
    })
    return trades, equity_curve, diagnostics


def run_backtest(candles, *, symbol, interval, lots, contract_size,
                 spread_cost_usd, commission_cost_usd, slippage_reserve_usd,
                 financing_reserve_usd, max_loss_usd=HARD_RISK_CAP_USD,
                 train_fraction=0.70, stop_atr=1.5, target_r=2.0,
                 max_hold_bars=24, historical_usdjpy_quotes=None,
                 bid_ask_candles=None, min_lots=None,
                 research_only_ignore_risk_limit=False):
    """Chronological 70/30 holdout; costs are USD per completed round trip."""
    symbol = str(symbol or "").strip().upper()
    if symbol not in ("BTCUSD", "ETHUSD", "XAUUSD", "EURUSD", "USDJPY", "GBPJPY"):
        raise ValueError("Use BTCUSD, ETHUSD, XAUUSD, EURUSD, USDJPY or GBPJPY.")
    if not isinstance(candles, list) or len(candles) < 160:
        raise ValueError("At least 160 candles are required for warmup and holdout.")
    lots = _number(lots, "lots")
    contract_size = _number(contract_size, "contract_size")
    if min_lots is not None:
        min_lots = _number(min_lots, "min_lots")
        if lots + 1e-12 < min_lots:
            raise ValueError("lots is below the broker's verified minimum volume.")
    max_loss_usd = min(_number(max_loss_usd, "max_loss_usd"), HARD_RISK_CAP_USD)
    if not isinstance(research_only_ignore_risk_limit, bool):
        raise ValueError("research_only_ignore_risk_limit must be boolean.")
    stop_atr = _number(stop_atr, "stop_atr")
    target_r = _number(target_r, "target_r")
    max_hold_bars = int(_number(max_hold_bars, "max_hold_bars"))
    if max_hold_bars < 1:
        raise ValueError("max_hold_bars must be at least one.")
    train_fraction = _number(train_fraction, "train_fraction")
    if not 0.5 <= train_fraction <= 0.9:
        raise ValueError("train_fraction must be between 0.5 and 0.9.")
    costs = sum(_number(v, k, allow_zero=True) for k, v in {
        "spread_cost_usd": spread_cost_usd,
        "commission_cost_usd": commission_cost_usd,
        "slippage_reserve_usd": slippage_reserve_usd,
        "financing_reserve_usd": financing_reserve_usd
    }.items())
    normalized = []
    previous_time = None
    for candle in candles:
        try:
            stamp = datetime.fromisoformat(str(candle["time"]).replace("Z", "+00:00"))
            o, h, l, c = [float(candle[k]) for k in ("open", "high", "low", "close")]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Every candle needs time/open/high/low/close.") from exc
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("Candle timestamps must include an explicit timezone.")
        if not all(math.isfinite(value) and value > 0 for value in (o, h, l, c)):
            raise ValueError("OHLC prices must be finite and positive.")
        if h < max(o, c, l) or l > min(o, c):
            raise ValueError("Invalid OHLC candle.")
        stamp = stamp.astimezone(timezone.utc)
        if previous_time is not None and stamp <= previous_time:
            raise ValueError("Candles must be strictly chronological.")
        previous_time = stamp
        normalized.append({"time": stamp.isoformat(), "open": o, "high": h, "low": l, "close": c})
    if symbol in ("BTCUSD", "ETHUSD"):
        interval_seconds = {
            "1m": 60, "5m": 300, "15m": 900, "30m": 1800,
            "1h": 3600, "4h": 14400, "1d": 86400,
        }.get(str(interval).strip().lower())
        if interval_seconds is None:
            raise ValueError("Crypto backtests require a supported fixed interval: 1m, 5m, 15m, 30m, 1h, 4h or 1d.")
        for previous, current in zip(normalized, normalized[1:]):
            elapsed = (datetime.fromisoformat(current["time"]) -
                       datetime.fromisoformat(previous["time"])).total_seconds()
            if elapsed != interval_seconds:
                raise ValueError("Crypto backtest candles must be consecutive at the requested interval; missing or irregular bars invalidate the test.")
    execution_candles = None
    if bid_ask_candles is not None:
        if not isinstance(bid_ask_candles, list) or len(bid_ask_candles) != len(normalized):
            raise ValueError("Bid/ask candles must exactly match every market candle.")
        execution_candles = []
        for i, quote_bar in enumerate(bid_ask_candles):
            try:
                quote_stamp = datetime.fromisoformat(str(quote_bar["time"]).replace("Z", "+00:00"))
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("Every bid/ask candle needs a valid timezone-aware timestamp.") from exc
            if quote_stamp.tzinfo is None or quote_stamp.utcoffset() is None:
                raise ValueError("Bid/ask candle timestamps must include an explicit timezone.")
            quote_time = quote_stamp.astimezone(timezone.utc).isoformat()
            if quote_time != normalized[i]["time"]:
                raise ValueError("Bid/ask candle timestamps must exactly match market candles.")
            sides = {}
            for side_name in ("bid", "ask"):
                side_values = quote_bar.get(side_name)
                if not isinstance(side_values, dict):
                    raise ValueError("Every two-sided candle requires bid and ask OHLC.")
                values = {}
                for field in ("open", "high", "low", "close"):
                    values[field] = _number(side_values.get(field), "bid/ask " + field)
                if values["high"] < max(values["open"], values["close"], values["low"]) or values["low"] > min(values["open"], values["close"]):
                    raise ValueError("Invalid bid/ask OHLC candle.")
                sides[side_name] = values
            for field in ("open", "high", "low", "close"):
                if sides["ask"][field] < sides["bid"][field]:
                    raise ValueError("Bid/ask candles contain crossed prices.")
            execution_candles.append({"time": normalized[i]["time"], **sides})
        normalized = [{
            "time": item["time"],
            **{field: (execution_candles[i]["bid"][field] + execution_candles[i]["ask"][field]) / 2.0
               for field in ("open", "high", "low", "close")}
        } for i, item in enumerate(normalized)]
    # Discard latest bar because it may still be forming.
    normalized = normalized[:-1]
    if execution_candles is not None:
        execution_candles = execution_candles[:-1]
    pnl_currency = "JPY" if symbol in ("USDJPY", "GBPJPY") else "USD"
    conversion_quotes = None
    if pnl_currency == "JPY":
        conversion_quotes = _normalize_usdjpy_quotes(
            historical_usdjpy_quotes, [c["time"] for c in normalized])
    split = int(len(normalized) * train_fraction)
    train_trades, train_curve, train_diagnostics = _run_segment(
        normalized, 50, split, symbol=symbol, interval=interval, lots=lots,
        contract_size=contract_size, costs=costs, max_loss_usd=max_loss_usd,
        stop_atr=stop_atr, target_r=target_r, max_hold_bars=max_hold_bars,
        pnl_currency=pnl_currency, conversion_quotes=conversion_quotes,
        execution_candles=execution_candles, min_lots=min_lots,
        research_only_ignore_risk_limit=research_only_ignore_risk_limit)
    # Test uses prior bars only as indicator warmup; no trades before split.
    test_trades, test_curve, test_diagnostics = _run_segment(
        normalized, split, len(normalized), symbol=symbol, interval=interval,
        lots=lots, contract_size=contract_size, costs=costs,
        max_loss_usd=max_loss_usd, stop_atr=stop_atr, target_r=target_r,
        max_hold_bars=max_hold_bars, pnl_currency=pnl_currency,
        conversion_quotes=conversion_quotes, execution_candles=execution_candles,
        min_lots=min_lots,
        research_only_ignore_risk_limit=research_only_ignore_risk_limit)
    return {
        "symbol": symbol, "interval": interval, "data_candles": len(normalized),
        "pnl_currency": pnl_currency,
        "historical_conversion": {
            "required": pnl_currency == "JPY",
            "source": "caller_supplied_timestamp_matched_USDJPY_bid_ask" if pnl_currency == "JPY" else None,
            "matching": "exact_market_candle_timestamp" if pnl_currency == "JPY" else None,
            "profit_conversion_side": "ask" if pnl_currency == "JPY" else None,
            "loss_conversion_side": "bid" if pnl_currency == "JPY" else None,
            "risk_conversion": "lowest_USDJPY_bid_over_possible_holding_window" if pnl_currency == "JPY" else None
        },
        "research_status": "RESEARCH_ONLY",
        "research_simulation_only": True,
        "risk_limit_applied_to_simulated_entries": not research_only_ignore_risk_limit,
        "risk_limit_bypass_notice": ("The $0.50 risk filter was bypassed only to measure hypothetical strategy outcomes; these trades are not live-eligible." if research_only_ignore_risk_limit else None),
        "decision": "NO TRADE",
        "broker_quote_verified": False,
        "trade_execution": "disabled",
        "split": {"train_fraction": train_fraction, "train_end_index": split,
                  "test_start_index": split, "method": "chronological_no_shuffle"},
        "assumptions": {
            "lots": lots, "contract_size": contract_size,
            "broker_minimum_lots": min_lots,
            "round_trip_costs_usd": round(costs, 6),
            "cost_breakdown_usd": {"spread": spread_cost_usd, "commission": commission_cost_usd,
                                   "slippage_reserve": slippage_reserve_usd,
                                   "financing_reserve": financing_reserve_usd},
            "max_planned_loss_usd": max_loss_usd,
            "risk_cap_semantics": "Planned-loss eligibility cap only; realized losses can exceed it after stop gaps, costs beyond reserves, or time exits. See realized_risk_cap_breaches in each segment.",
            "research_only_ignore_risk_limit": research_only_ignore_risk_limit,
            "hard_ceiling_usd": HARD_RISK_CAP_USD,
            "stop": str(stop_atr) + " ATR", "target": str(target_r) + "R",
            "max_hold_bars": max_hold_bars,
            "entry": "next candle open after closed-bar signal",
            "intrabar_rule": "stop first if stop and target both touched in one candle",
            "latest_candle": "excluded as potentially incomplete",
            "sizing": "fixed user-supplied lots; no automatic position sizing",
            "fill_prices": "BUY enters ask/exits bid; SELL enters bid/exits ask" if execution_candles is not None else "single-price OHLC approximation; spread is a separate supplied cost"
        },
        "train": _stats(train_trades, train_curve),
        "out_of_sample": _stats(test_trades, test_curve),
        "signal_diagnostics": {
            "train": train_diagnostics,
            "out_of_sample": test_diagnostics,
            "definitions": {
                "eligible_entries": "Signals that passed ATR and planned-loss checks; equals executed_trades in this simulator.",
                "risk_limit_rejections": "Valid directional signals rejected because planned loss exceeded the configured cap.",
                "realized_risk_cap_breaches": "Completed hypothetical trades whose realized net loss exceeded the planned-loss cap; stop gaps and time exits can cause breaches.",
                "bars_skipped_while_position_open": "Bars not evaluated for a new signal while a simulated position was open."
            }
        },
        "trades": {"train": train_trades, "out_of_sample": test_trades},
        "limitations": [
            "Public reference OHLC is not an Exness executable bid/ask feed.",
            "Two-sided mode uses midpoint OHLC for indicators and side-correct bid/ask OHLC for simulated fills." if execution_candles is not None else "No two-sided broker candle data was supplied; fills use single-price OHLC.",
            "JPY P/L conversion uses caller-supplied timestamp-matched USDJPY bid/ask quotes; it is not an Exness historical execution feed.",
            "Costs are user-supplied round-trip USD estimates and may differ from actual fills.",
            "OHLC cannot reveal intrabar path; stop-first handling is conservative but not tick-accurate.",
            "This is a simple EMA/RSI research baseline, not the four-timeframe strategy or a profit guarantee.",
            "Historical results do not establish future profitability."
        ],
        "execution": {"manual_only": True, "orders_placed": False}
    }
