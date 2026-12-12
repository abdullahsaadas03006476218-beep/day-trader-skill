# Expanded Multi-Market Trading Intelligence Architecture

Status: design specification for review. This document does not enable broker execution, create orders, or claim that any signal is profitable.

## Objectives and invariants

- Cover Exness BTCUSD and XAUUSD (Gold), with 1m/5m execution context and 15m/1h/4h regime context.
- Support an aggressive *opportunity cadence* (more frequent intraday setups), not aggressive leverage or relaxed risk.
- Hard planned-loss ceiling: USD 0.50 per trade, inclusive of estimated spread, commission and slippage buffer. If the broker's minimum volume cannot satisfy it, return WAIT.
- Manual-only: no order placement, modification, cancellation, position closing, or broker execution code. The broker module is a read-only instrument/conditions/position verifier and ticket formatter.
- Every price is labelled with source, symbol, bid/ask or mid, timestamp and staleness. Never substitute BTCUSDT or GC=F for Exness BTCUSD/XAUUSD without an explicit proxy label.
- Missing, stale, contradictory or failed inputs must fail closed to WAIT.

## Architecture

```
Exness read-only market feed (primary executable prices)
   |-- BTCUSD / XAUUSD ticks, candles, spread, instrument conditions
Public independent feeds
   |-- BTC: Kraken/Coinbase spot, cross-exchange context
   |-- BTC derivatives: CoinGlass (optional API plan/key)
   |-- Gold: CME/market proxy context (never execution price)
Macro/news calendar
   |-- FRED + official Fed, BLS, BEA releases; verified news headlines
           |
           v
Normalizer + timestamp / symbol / staleness / gap checks
           |
           v
Feature services: structure, volatility, volume, order flow, correlations
           |
           v
Independent analysts -> adversarial review -> deterministic policy gate
           |
           v
Backtest + cost model + $0.50 risk sizing
           |
           v
BUY / SELL / WAIT ticket for human review (no execution API)
           |
           v
Immutable signal journal + outcome tracking + performance dashboard
```

## Specialist modules to add

1. **Market data quality** — provider health, timestamp skew, missing bars, duplicate bars, spread and symbol mapping.
2. **Regime / market structure** — trend, range, volatility regime, swing structure, session levels and multi-timeframe context.
3. **Momentum / mean reversion** — separate strategy families; no mixing their entry rules after the fact.
4. **Liquidity / order flow** — BTC order-book imbalance, taker buy/sell, CVD and liquidation context when a permitted feed is configured. For XAUUSD, use Exness tick/volume data and clearly label unavailable centralized order-book data.
5. **Derivatives positioning** — BTC funding, open interest, liquidations and long/short ratios; context only, never a standalone entry.
6. **News / macro risk** — scheduled high-impact releases and verified event headlines; block or widen no stops (do not loosen the risk cap) around event windows.
7. **Session / cross-asset context** — London/New York/Asia session tags; DXY, rates and silver context for gold where reliable data is available.
8. **Strategy research** — versioned rule sets, walk-forward tests, out-of-sample results, regime segmentation and overfit checks.
9. **Execution-cost auditor** — current broker bid/ask spread, commission, slippage reserve, stop distance and actual contract tick/lot value.
10. **Risk governor** — calculates maximum allowed volume from stop distance and broker contract specs; rejects any ticket whose worst-case planned loss exceeds $0.50.
11. **Signal critic** — independently tries to falsify the setup, checks nearby opposing levels, conflicting timeframes and whether the entry is late/chasing.
12. **Trade journal / calibration** — stores every signal including WAITs, source snapshots, rule version, planned and realized outcomes, MAE/MFE, costs and reason codes.

## Signal policy for aggressive intraday use

- Candidate discovery may run on each completed 1m/5m bar, but decisions use completed candles only.
- 15m/1h context classifies regime; it does not force the 1m/5m direction if the setup is a separately tested countertrend strategy.
- Require one named, backtested setup family per ticket (e.g. breakout-retest, trend pullback, range fade). Never combine rules opportunistically.
- A signal must have: exact broker-side entry reference, invalidation/stop, target(s), estimated net R after costs, volume, data timestamps, strategy ID and test sample.
- If the minimum lot exceeds the risk cap, estimated costs consume the edge, a scheduled event blocks the setup, or the critic finds invalidation, return WAIT.
- Do not display a win probability unless it comes from a defined out-of-sample sample with sample size, period, confidence interval and costs disclosed.

## Initial risk defaults

- `maxLossUSD = 0.50` hard cap per trade.
- Reserve a portion of the cap for spread, commission and slippage; size only the remaining price risk.
- No averaging down, martingale, grid or increasing size after a loss.
- Add a daily loss stop and max-consecutive-loss pause as configurable safeguards; proposed defaults must be validated before activation.
- No overnight holding for strategies explicitly labelled intraday.

## Data-source plan and constraints

| Use | Source | Status / constraint |
|---|---|---|
| Actual executable BTCUSD and XAUUSD prices | Exness API market-data endpoints | Requires eligible Exness API access and locally stored API credentials; read-only market-data calls only. |
| Independent BTC spot and book | Kraken public REST/WebSocket; Coinbase public market data | Public feeds; normalize quote currency and timestamps. |
| BTC derivatives | CoinGlass API | API key/subscription required for many useful real-time/low-interval endpoints; optional, not assumed active. |
| Gold macro context | FRED; official Fed/BLS/BEA calendars and releases | FRED API key for API use; event timestamps must be timezone-normalized. |
| Gold futures context | CME or a clearly labelled public market-data provider | Contract rolls and delayed/free-data restrictions must be disclosed. |
| News | Publisher/official release sources | Headlines are leads; verify original source before assigning a catalyst. |

## Rollout gates

**Phase 0 — audit and protect:** preserve current live services; snapshot configs; confirm execution remains disabled; identify existing feed and alert failures.

**Phase 1 — feed adapters:** add Exness read-only market-data adapter for both instruments, independent BTC feed, optional CoinGlass and macro adapters. Validate bid/ask, contract specs, candle closure and timestamps. Do not deploy until secrets are stored as Railway sealed variables and no secret is committed.

**Phase 2 — features and specialists:** implement the modules above as deterministic Python components with typed JSON contracts and explicit data provenance.

**Phase 3 — replay and validation:** add unit, integration and replay tests; include spread/commission/slippage, latency and conservative same-bar stop/target handling. Compare with simple baselines.

**Phase 4 — shadow mode:** run live analysis without alerts/orders for at least 2-4 weeks; record every signal and WAIT. Require positive out-of-sample expectancy after costs, adequate sample size and controlled drawdown before promoting a strategy.

**Phase 5 — manual tickets:** show compact BUY/SELL/WAIT ticket; keep all broker write permissions absent. Alerts may notify only after an independently verified delivery test.

## Acceptance criteria

- Both symbols map to the exact Exness instrument and broker contract conditions.
- Stale or proxy-only prices cannot create executable entries.
- Unit tests cover long/short sizing, spread/commission, gaps, candle closure, missing data and minimum lot.
- No ticket exceeds $0.50 planned loss under the configured cost reserve.
- All signals and WAITs are journaled with source timestamps and strategy version.
- Backtest is reproducible and includes walk-forward / out-of-sample results net of costs.
- Automated trading/order APIs are not imported or called; broker-write tools remain disabled.
- A deployment is only marked ready after tests pass and live shadow output is verified.

## Known existing-system gaps from the current Railway scan report

- BTC data is currently a Coinbase BTC-USD proxy, not Exness BTCUSD bid/ask.
- Gold is currently a Yahoo GC=F / XAUUSD=X proxy, not Exness XAUUSD.
- News/economic-calendar, spread/commission/slippage, broker instrument/trade-mode validation and reliable instant alert delivery are not currently present in the scanner report.
- The latest scanner report has returned WAIT because the multi-timeframe filters are not aligned. This is correct fail-closed behaviour, not a reason to force a trade.

## Security

Never put API keys in Git, chat, source files, logs or generated reports. Use Railway sealed variables. The Exness adapter must expose only market-data/configuration read methods to the analysis process; do not include order endpoints or trading scopes in this project.