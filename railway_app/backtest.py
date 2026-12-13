"""Deterministic, cost-aware historical backtesting. Never places orders."""
from datetime import datetime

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
        "net_pnl_usd": round(sum(pnls), 6),
        "gross_profit_usd": round(gross_profit, 6),
        "gross_loss_usd": round(gross_loss, 6),
        "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss else (None if not gross_profit else "infinite"),
        "expectancy_usd_per_trade": round(sum(pnls) / len(pnls), 6) if pnls else 0.0,
        "max_drawdown_usd": round(max_dd, 6),
        "average_win_usd": round(sum(wins) / len(wins), 6) if wins else 0.0,
        "average_loss_usd": round(sum(losses) / len(losses), 6) if losses else 0.0
    }


def _run_segment(candles, start_index, end_index, *, symbol, interval, lots,
                 contract_size, costs, max_loss_usd, stop_atr, target_r,
                 max_hold_bars):
    trades, equity_curve = [], []
    equity = 0.0
    next_signal_index = max(50, start_index - 1)
    closes = [float(c["close"]) for c in candles]
    for signal_i in range(max(50, start_index-1), end_index-1):
        if signal_i < next_signal_index:
            continue  # one position at a time; no overlapping simulated exposure
        # Signal is evaluated at a completed candle; entry is next candle open.
        history = closes[:signal_i+1]
        if len(history) < 50:
            continue
        close = closes[signal_i]
        e20, e50 = _ema(history[-20:], 20), _ema(history[-50:], 50)
        rsi = _rsi(history)
        atr = _atr(candles, signal_i)
        side = "BUY" if close > e20 > e50 and rsi >= 55 else (
            "SELL" if close < e20 < e50 and rsi <= 45 else None)
        if side is None or atr <= 0:
            continue
        direction = 1.0 if side == "BUY" else -1.0
        entry_i = signal_i + 1
        entry = float(candles[entry_i]["open"])
        stop_distance = atr * stop_atr
        price_risk = stop_distance * contract_size * lots
        planned_loss = price_risk + costs
        if planned_loss > max_loss_usd:
            continue
        stop = entry - direction * stop_distance
        target = entry + direction * stop_distance * target_r
        last_i = min(end_index-1, entry_i + max_hold_bars - 1)
        exit_price, exit_reason, exit_i = None, None, None
        for j in range(entry_i, last_i+1):
            bar = candles[j]
            o, h, l = float(bar["open"]), float(bar["high"]), float(bar["low"])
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
            exit_price = float(candles[exit_i]["close"])
            exit_reason = "time_or_segment_end"
        gross = (exit_price-entry) * direction * contract_size * lots
        net = gross - costs
        equity += net
        equity_curve.append(equity)
        trades.append({
            "symbol": symbol, "interval": interval, "side": side,
            "entry_time": candles[entry_i]["time"], "exit_time": candles[exit_i]["time"],
            "entry": round(entry, 8), "stop": round(stop, 8),
            "target": round(target, 8), "exit": round(exit_price, 8),
            "exit_reason": exit_reason, "price_risk_usd": round(price_risk, 6),
            "costs_usd": round(costs, 6), "planned_loss_usd": round(planned_loss, 6),
            "gross_pnl_usd": round(gross, 6), "net_pnl_usd": round(net, 6)
        })
        next_signal_index = exit_i + 1
    return trades, equity_curve


def run_backtest(candles, *, symbol, interval, lots, contract_size,
                 spread_cost_usd, commission_cost_usd, slippage_reserve_usd,
                 financing_reserve_usd, max_loss_usd=HARD_RISK_CAP_USD,
                 train_fraction=0.70, stop_atr=1.5, target_r=2.0,
                 max_hold_bars=24):
    """Chronological 70/30 holdout; costs are USD per completed round trip."""
    symbol = str(symbol or "").strip().upper()
    if symbol not in ("BTCUSD", "XAUUSD", "EURUSD"):
        raise ValueError("Use BTCUSD, XAUUSD or EURUSD. JPY pairs require historical USDJPY conversion first.")
    if not isinstance(candles, list) or len(candles) < 160:
        raise ValueError("At least 160 candles are required for warmup and holdout.")
    lots = _number(lots, "lots")
    contract_size = _number(contract_size, "contract_size")
    max_loss_usd = min(_number(max_loss_usd, "max_loss_usd"), HARD_RISK_CAP_USD)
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
        if min(o, h, l, c) <= 0 or h < max(o, c, l) or l > min(o, c):
            raise ValueError("Invalid OHLC candle.")
        if previous_time is not None and stamp <= previous_time:
            raise ValueError("Candles must be strictly chronological.")
        previous_time = stamp
        normalized.append({"time": stamp.isoformat(), "open": o, "high": h, "low": l, "close": c})
    # Discard latest bar because it may still be forming.
    normalized = normalized[:-1]
    split = int(len(normalized) * train_fraction)
    train_trades, train_curve = _run_segment(
        normalized, 50, split, symbol=symbol, interval=interval, lots=lots,
        contract_size=contract_size, costs=costs, max_loss_usd=max_loss_usd,
        stop_atr=stop_atr, target_r=target_r, max_hold_bars=max_hold_bars)
    # Test uses prior bars only as indicator warmup; no trades before split.
    test_trades, test_curve = _run_segment(
        normalized, split, len(normalized), symbol=symbol, interval=interval,
        lots=lots, contract_size=contract_size, costs=costs,
        max_loss_usd=max_loss_usd, stop_atr=stop_atr, target_r=target_r,
        max_hold_bars=max_hold_bars)
    return {
        "symbol": symbol, "interval": interval, "data_candles": len(normalized),
        "research_status": "RESEARCH_ONLY",
        "decision": "NO TRADE",
        "broker_quote_verified": False,
        "trade_execution": "disabled",
        "split": {"train_fraction": train_fraction, "train_end_index": split,
                  "test_start_index": split, "method": "chronological_no_shuffle"},
        "assumptions": {
            "lots": lots, "contract_size": contract_size,
            "round_trip_costs_usd": round(costs, 6),
            "cost_breakdown_usd": {"spread": spread_cost_usd, "commission": commission_cost_usd,
                                   "slippage_reserve": slippage_reserve_usd,
                                   "financing_reserve": financing_reserve_usd},
            "max_planned_loss_usd": max_loss_usd,
            "hard_ceiling_usd": HARD_RISK_CAP_USD,
            "stop": str(stop_atr) + " ATR", "target": str(target_r) + "R",
            "max_hold_bars": max_hold_bars,
            "entry": "next candle open after closed-bar signal",
            "intrabar_rule": "stop first if stop and target both touched in one candle",
            "latest_candle": "excluded as potentially incomplete",
            "sizing": "fixed user-supplied lots; no automatic position sizing"
        },
        "train": _stats(train_trades, train_curve),
        "out_of_sample": _stats(test_trades, test_curve),
        "trades": {"train": train_trades, "out_of_sample": test_trades},
        "limitations": [
            "Public reference OHLC is not an Exness executable bid/ask feed.",
            "Costs are user-supplied round-trip USD estimates and may differ from actual fills.",
            "OHLC cannot reveal intrabar path; stop-first handling is conservative but not tick-accurate.",
            "This is a simple EMA/RSI research baseline, not the four-timeframe strategy or a profit guarantee.",
            "Historical results do not establish future profitability."
        ],
        "execution": {"manual_only": True, "orders_placed": False}
    }
