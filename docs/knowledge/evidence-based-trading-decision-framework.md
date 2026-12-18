# Evidence-Based Trading Decision Framework

Status: research and safety specification. This document is not a validated profitable strategy and does not itself authorize a trade. Runtime code must implement and test each gate before the API can claim to enforce it.

## 1. Operating contract

- Instruments: BTCUSD and XAUUSD only unless explicitly added and separately validated.
- Research can be aggressive; exposure cannot. Maximum planned loss is USD 0.50 per trade, including a conservative reserve for spread, commission, slippage, and any applicable financing.
- Manual execution only. No broker order placement, modification, cancellation, or closure.
- A signal is a conditional hypothesis, not a prediction or guarantee.
- If a required input is missing, stale, contradictory, or not instrument-matched, return WAIT / NO TRADE.
- Never fabricate prices, timestamps, confidence, win probabilities, fills, or broker conditions.

## 2. Evidence hierarchy and data integrity

For every observation retain: provider, instrument, venue, bid, ask, timestamp, retrieval time, interval, whether a candle is closed, and any transformation applied.

1. Broker instrument metadata and live broker bid/ask are required for an executable manual ticket. Public exchange prices are context only.
2. BTC public exchange references (Binance, Coinbase, Kraken) are cross-checks, not substitutes for Exness BTCUSD. Compare synchronized mid-prices and spreads; reject stale or divergent feeds.
3. XAUUSD must use a broker-matched gold quote for trade planning. Yahoo XAUUSD and XAUUSDT perpetual futures are separate reference instruments, not interchangeable with an Exness gold CFD.
4. Never blend spot, perpetual futures, CFD, and broker quotes as if they were one instrument. Label basis, contract, session, and venue.
5. Reject incomplete candles, duplicate timestamps, non-monotonic timestamps, impossible OHLC relationships, negative volume, and data gaps. Exclude the currently forming candle from closed-bar indicator calculations.
6. Store UTC timestamps and compute data age. The freshness limit must be instrument- and timeframe-specific and configured explicitly; if exceeded, fail closed.
7. A failed provider is not a zero value. Report unavailable distinctly. Require at least two independent BTC spot references for a cross-check; report the count and dispersion, not false certainty.

## 3. Market regime before setup selection

Classify each timeframe as one of: directional trend, range, volatility expansion, volatility compression, or disorderly/news-driven. Use evidence from:
- Swing structure (higher highs/higher lows or lower highs/lower lows).
- EMA slope and alignment, not a single crossover alone.
- ATR level and change versus its own recent distribution.
- Realized volatility, candle range, and gap/impulse behavior.
- Relative volume where reliable volume exists.
- Distance from session/day/week reference levels.

A regime label must include the observations supporting it and the timeframe. If higher timeframes conflict, classify as mixed and reduce conviction or wait. Do not force a trend label in a range.

## 4. Multi-timeframe workflow

Use 4h and 1h for broad structure and directional context; 15m for setup formation; 5m for trigger and invalidation. A 1m chart may refine execution only after the higher-timeframe thesis is established. Do not let a noisy lower timeframe overrule a major higher-timeframe level without a documented structure break.

For each timeframe report:
- Last completed candle time and data age.
- Swing highs/lows and relevant support/resistance zones.
- Trend/regime state.
- ATR and volatility state.
- Whether the timeframe agrees, conflicts, or is neutral.

## 5. Setup library (hypotheses to validate separately)

### A. Trend pullback continuation
Prerequisites: clear 1h/4h directional structure; pullback into a pre-defined structure/EMA/value area; momentum or order-flow evidence stabilizes; 5m trigger confirms resumption. Invalidation belongs beyond the structural swing, with an ATR-aware buffer. Do not buy merely because price touches an EMA.

### B. Breakout and retest
Prerequisites: level defined before breakout; completed candle closes beyond it; breakout has acceptable range/participation; retest holds on a completed candle; spread and slippage remain acceptable. Reject wick-only breaks, late entries after an extended impulse, and breakouts directly into nearby opposing structure.

### C. Range mean reversion
Allowed only when higher-timeframe context is genuinely range-bound and boundaries are tested/defined. Require rejection evidence near range edge and a realistic path to the range midpoint/opposite boundary. Do not fade strong trend or volatility expansion.

### D. No-trade states
No trade during feed disagreement, stale data, abnormal spread, unquantified costs, unclear structure, poor reward-to-risk after costs, a nearby high-impact event without a tested event rule, or when minimum broker size breaches the risk cap.

Each setup must have a unique ID, precise entry trigger, invalidation, stop logic, target logic, allowed regimes, disallowed regimes, and separately measured backtest results. Do not combine setup results into one headline win rate.

## 6. Confluence and decision quality

Use a transparent checklist, not an invented probability. Evaluate:
- Higher-timeframe structure.
- Regime/setup compatibility.
- Location relative to pre-marked levels.
- Completed-bar trigger quality.
- Momentum/participation confirmation.
- Volatility and stop feasibility.
- Cross-venue data agreement.
- Spread, commission, slippage and event risk.

Missing a mandatory gate means WAIT. Optional evidence can be summarized as supporting, neutral, or conflicting. Do not count correlated indicators (e.g. RSI, MACD, and moving averages derived from the same candles) as independent confirmations. Never translate a score into a win probability unless calibrated and validated out-of-sample.

## 7. Risk, position size, and trade ticket

Before proposing a ticket, obtain the exact broker symbol, contract size, minimum volume, volume step, tick size/value, quote currency, account currency, current bid/ask, spread, commission schedule, financing if relevant, and execution constraints.

Calculate worst-case planned loss from entry to stop using the broker's contract specification, then add a conservative cost/slippage reserve:
\`planned_loss = price_stop_loss + spread_cost + commission + slippage_reserve + applicable_financing\`

Require planned_loss <= USD 0.50. Round volume down to the broker step. Recalculate after rounding. If the broker minimum lot exceeds the cap, return WAIT. Never widen a stop after entry to avoid realizing a loss; never average down, martingale, grid, or chase losses.

Stop placement must follow thesis invalidation and market structure, with volatility-aware buffer. Do not choose an arbitrary fixed pip/point stop. Targets must be placed at plausible opposing liquidity/structure and account for costs. Report net reward-to-risk after estimated costs; reject a trade whose net reward-to-risk is below the setup's pre-registered threshold. Do not invent a universal threshold.

Every candidate ticket must show:
- Symbol and BUY/SELL/WAIT.
- Broker quote source and timestamp.
- Entry trigger or entry zone (not a fabricated exact fill).
- Stop and the structural reason it invalidates the thesis.
- Target(s) and net reward-to-risk after costs.
- Broker volume and calculation of worst-case USD risk.
- Spread/commission/slippage assumptions.
- Setup ID, timeframe alignment, regime, and key reasons.
- Explicit warning that execution is manual and prices can move.

## 8. BTCUSD-specific context

Use independent spot references for cross-checks and label all as BTCUSDT/BTC-USD/XBTUSD venue references. Derivatives funding, open interest, liquidation/positioning, and taker-flow metrics are context only. Record timestamp and provider; do not infer direction from a single ratio. Rising open interest can accompany either long or short positioning. Funding can remain extreme. Treat unavailable derivatives data as unknown, never neutral or zero.

Check weekend liquidity, venue dispersion, abrupt volatility, and exchange-specific maintenance/outages. Public BTCUSD proxy prices do not establish Exness BTCUSD contract value or execution price.

## 9. XAUUSD-specific context

Gold is OTC/CFD at many brokers while public references may be indicative. Broker quote, contract size, trading session, spread, swaps, and trading mode must be checked directly. Distinguish spot gold from gold futures and tokenized/perpetual products. Respect rollover, session opens, thin liquidity, and scheduled macro releases (central-bank decisions, inflation, employment, GDP, and major rate guidance). Never substitute an XAUUSDT perpetual price for XAUUSD CFD execution.

## 10. News and event-risk gate

Use a timestamped calendar/news source with event currency/asset relevance, expected time, impact classification, and source. Mark unknown calendar coverage as unknown. Do not claim “no news” when the calendar feed is unavailable. Event avoidance windows must be pre-registered and tested per instrument/setup; until then, high-impact events and their immediate volatility aftermath are NO TRADE. News headlines are not directional signals without price confirmation.

## 11. Backtesting and proof standard

A strategy is not ready because an indicator looks convincing or a backtest is profitable.

- Define setup rules, parameters, universe, timeframe, costs, and evaluation metrics before testing.
- Use chronological train/validation/test splits; never randomly shuffle time-series bars.
- Use walk-forward evaluation and a final untouched holdout. Prevent look-ahead, survivorship, timestamp, and data-leakage errors.
- Model bid/ask spread, commission, slippage, funding/swaps, rejected orders, latency, and realistic stop/target fill rules. Stress costs above the observed baseline.
- Track trade count, expectancy per trade after costs, profit factor, win/loss size, maximum drawdown, worst streak, exposure, tail loss, and performance by regime/session.
- Test parameter stability and neighboring values. Penalize complexity and repeated strategy searches; report the number of trials to expose selection bias.
- Use bootstrap/Monte Carlo resampling of trade outcomes to estimate uncertainty and drawdown ranges; do not treat these as guarantees.
- Require positive out-of-sample net expectancy, tolerable drawdown, sufficient sample size, and stability across more than one market regime before shadow testing. Thresholds must be set before viewing holdout results.
- Keep a complete experiment ledger, including failed variants. Never present in-sample performance as expected live performance.

## 12. Shadow mode, monitoring, and kill switches

Run every candidate in shadow mode for at least 2–4 weeks and a meaningful number of independent setups, whichever takes longer. Log the signal, all input data, hypothetical fill assumptions, stop/target outcome, costs, and reason for every WAIT. Compare hypothetical results to observable broker quotes where available.

Disable candidate generation and return WAIT if:
- Any required feed is stale, missing, or materially divergent.
- Broker symbol is disabled/closed or contract metadata is unknown.
- Spread/cost exceeds the tested limit.
- Risk calculation fails or planned loss exceeds USD 0.50.
- Data integrity, clock, or service health checks fail.
- Strategy performance breaches its pre-registered drawdown/expectancy guardrail.

Do not silently relax a guardrail. Changes require a new version, tests, and a fresh evaluation period.

## 13. Output discipline

Use concise language. Separate facts, interpretations, and unknowns. Give a trade ticket only when every mandatory gate passes. Otherwise say WAIT and identify the exact missing gate(s). Do not provide fabricated confidence percentages or promise profit.

## References

- Binance public market-data-only endpoints: https://github.com/binance/binance-spot-api-docs/blob/master/faqs/market_data_only.md
- Binance market streams and candle completion fields: https://github.com/binance/binance-spot-api-docs/blob/master/web-socket-streams.md
- CFTC customer advisory on OTC forex risks, dealer pricing, leverage, and costs: https://www.cftc.gov/LearnAndProtect/AdvisoriesAndArticles/CustomerAdvisory_MustKnowForex.html
- SEC investor bulletin on leveraged forex risks: https://www.sec.gov/investor/alerts/forextrading.pdf
- Bailey et al., The Probability of Backtest Overfitting (SSRN): https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2326253
