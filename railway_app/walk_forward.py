"""Expanding-window walk-forward validation for research only; never places orders."""
from math import isfinite, nextafter
from railway_app.backtest import run_backtest, HARD_RISK_CAP_USD


def run_walk_forward(candles, *, symbol, interval, lots, contract_size,
                     spread_cost_usd=0, commission_cost_usd=0,
                     slippage_reserve_usd=0, financing_reserve_usd=0,
                     max_loss_usd=HARD_RISK_CAP_USD, stop_atr=1.5,
                     target_r=2.0, max_hold_bars=24,
                     historical_usdjpy_quotes=None, bid_ask_candles=None,
                     min_lots=None, folds=4, initial_train_fraction=0.50):
    """Evaluate consecutive, non-overlapping OOS windows with expanding history.

    Every fold trains only on candles preceding its test window. The existing
    backtest supplies indicator warmup and drops the final potentially-forming
    candle. No parameter search or best-fold selection is performed.
    """
    if not isinstance(candles, list) or len(candles) < 160:
        raise ValueError("Walk-forward validation requires at least 160 candles.")
    if isinstance(folds, bool) or not isinstance(folds, int) or not 2 <= folds <= 6:
        raise ValueError("folds must be an integer from 2 to 6.")
    try:
        fraction = float(initial_train_fraction)
    except (TypeError, ValueError):
        raise ValueError("initial_train_fraction must be numeric.")
    if not isfinite(fraction) or not 0.5 <= fraction <= 0.8:
        raise ValueError("initial_train_fraction must be between 0.5 and 0.8.")
    usable = len(candles) - 1  # run_backtest excludes the possibly-forming last bar
    first_test = int(usable * fraction)
    if first_test < 50 or usable - first_test < folds:
        raise ValueError("Not enough candles for requested walk-forward folds.")
    boundaries = [first_test]
    for index in range(1, folds + 1):
        boundaries.append(first_test + ((usable - first_test) * index // folds))
    if any(boundaries[i + 1] <= boundaries[i] for i in range(folds)):
        raise ValueError("Each walk-forward fold must contain at least one test candle.")

    results = []
    for index in range(folds):
        test_start, test_end = boundaries[index], boundaries[index + 1]
        prefix_end = test_end + 1  # preserve the same final-bar exclusion convention
        prefix = candles[:prefix_end]
        train_fraction = nextafter(test_start / (prefix_end - 1), 1.0)
        if train_fraction < 0.5 or train_fraction > 0.9:
            raise ValueError("Walk-forward training window is outside supported bounds.")
        fold_quotes = historical_usdjpy_quotes[:prefix_end] if historical_usdjpy_quotes is not None else None
        fold_execution = bid_ask_candles[:prefix_end] if bid_ask_candles is not None else None
        report = run_backtest(
            prefix, symbol=symbol, interval=interval, lots=lots,
            contract_size=contract_size, min_lots=min_lots,
            spread_cost_usd=spread_cost_usd,
            commission_cost_usd=commission_cost_usd,
            slippage_reserve_usd=slippage_reserve_usd,
            financing_reserve_usd=financing_reserve_usd,
            max_loss_usd=max_loss_usd, stop_atr=stop_atr, target_r=target_r,
            research_only_ignore_risk_limit=True,
            max_hold_bars=max_hold_bars,
            historical_usdjpy_quotes=fold_quotes,
            bid_ask_candles=fold_execution,
            train_fraction=train_fraction,
        )
        oos = report.get("out_of_sample", {})
        diagnostics = report.get("signal_diagnostics", {}).get("out_of_sample", {})
        results.append({
            "fold": index + 1,
            "training_candles": test_start,
            "test_candles": test_end - test_start,
            "test_start_time": candles[test_start].get("time"),
            "test_end_time": candles[test_end - 1].get("time"),
            "out_of_sample": oos,
            "minimum_volume_feasibility": diagnostics.get("minimum_volume_feasibility", {}),
            "research_only": True,
        })

    total_trades = sum(item["out_of_sample"].get("trades", 0) for item in results)
    total_pnl = sum(item["out_of_sample"].get("net_pnl_usd", 0.0) for item in results)
    total_wins = sum(item["out_of_sample"].get("wins", 0) for item in results)
    total_losses = sum(item["out_of_sample"].get("losses", 0) for item in results)
    gross_profit = sum(item["out_of_sample"].get("gross_profit_usd", 0.0) for item in results)
    gross_loss = sum(item["out_of_sample"].get("gross_loss_usd", 0.0) for item in results)
    return {
        "status": "WALK_FORWARD_RESEARCH_COMPLETE",
        "simulation_mode": "HYPOTHETICAL_STRATEGY_PERFORMANCE_WITH_SEPARATE_LIVE_RISK_GATE",
        "risk_filter_applied_to_hypothetical_entries": False,
        "live_risk_gate_unchanged": True,
        "method": "expanding_training_window_with_consecutive_non_overlapping_oos_folds",
        "folds": results,
        "aggregate_out_of_sample": {
            "trades": total_trades, "wins": total_wins, "losses": total_losses,
            "net_pnl_usd": round(total_pnl, 6),
            "gross_profit_usd": round(gross_profit, 6),
            "gross_loss_usd": round(gross_loss, 6),
            "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss else (None if not gross_profit else "infinite"),
            "expectancy_usd_per_trade": round(total_pnl / total_trades, 6) if total_trades else 0.0,
            "win_rate_pct": round(100.0 * total_wins / total_trades, 2) if total_trades else 0.0,
            "sample_size_warning": "Small sample; do not treat win rate as calibrated." if total_trades < 30 else None,
        },
        "selection_policy": "No best-fold, parameter optimization, or in-sample selection.",
        "limitations": [
            "Research diagnostic only; hypothetical entries bypass the live $0.50 eligibility filter solely to measure strategy behaviour. They are never live trade candidates.",
            "Minimum-volume feasibility remains separately reported and the live $0.50 risk gate is unchanged.",
            "Costs are only as complete as the supplied reserves; unknown swap and slippage remain unverified.",
            "Adjacent folds are chronological and non-overlapping; results may still be regime-dependent.",
        ],
        "decision": "NO TRADE", "trade_execution": "disabled", "orders_placed": False,
    }
