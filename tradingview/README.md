# AB ALVI MTF Confluence v1 — BTCUSD

**Status:** research/backtest only. No live orders, no broker connection, no Exness access.

## Rules

- **Chart:** 15-minute.
- **4H trend:** confirmed 4H close above a rising EMA(200) for longs; below a falling EMA(200) for shorts.
- **1H momentum:** confirmed Stochastic(14,3,3) K/D bullish cross from below 20 for longs; bearish cross from above 80 for shorts.
- **15M trigger:** confirmed bullish candle closes above the previous candle high (long); confirmed bearish candle closes below the previous candle low (short).
- **Stop:** beyond the prior five-bar swing and at least 1.5 ATR(14) away.
- **Targets:** partial exits at 1R, 2R and 3R.
- **Sizing:** quantity is calculated from equity risk, capped at 0.50% planned risk before costs. Gaps, slippage and minimum contract size can cause realized loss to exceed the planned amount.

## Anti-repainting

The 4H and 1H series use the previous completed higher-timeframe bar with `barmerge.lookahead_on`. This avoids leaking the current unfinished HTF candle into historical 15m bars, at the cost of waiting for HTF confirmation.

## TradingView setup

1. Open TradingView and select the exact BTCUSD feed you intend to research.
2. Change chart timeframe to **15m**.
3. Open **Pine Editor** → create a new Strategy.
4. Paste `AB_ALVI_MTF_Confluence_v1.pine` and click **Add to chart**.
5. Open **Strategy Tester**. Review trade count, net profit, profit factor, max drawdown, average trade and buy/hold comparison.
6. In Strategy Properties, set realistic commission and slippage for the selected feed. Defaults in the script are 0.06% commission and 2 ticks slippage; these are assumptions, not verified Exness costs.
7. Use the date-range controls to isolate an earlier development period and a later untouched out-of-sample period. Do not optimize parameters on the holdout.

## Important limitations

- A TradingView symbol such as BINANCE:BTCUSDT is not Exness BTCUSD. The price, contract multiplier, spread, swap and minimum volume differ.
- The 0.50% is a planned pre-cost risk budget, not a guaranteed maximum loss.
- Bar Magnifier improves intrabar fill modelling when lower-timeframe data is available, but it does not provide tick-perfect fills.
- Strategy Tester numbers are feed-, date-range-, commission- and slippage-dependent. Do not treat them as a verified Exness result or a forecast.
- Alerts are informational only. Do not connect them to a live order webhook.
