# Universal Market Intelligence - Integration Blueprint

## Purpose
Extend the existing Railway analysis application into a multi-asset market-intelligence system. The runtime now exposes a read-only multi-asset coverage endpoint and optional provider quote adapters. Production deployment and paid provider entitlements remain separate.

## Non-negotiable operating boundary
- Analysis and research only: quotes, bars, fundamentals, macro, positioning, news, volatility, correlations, options context, backtests, and estimated BUY / SELL / WAIT scenarios.
- No order submission, amendment, cancellation, copying, execution, broker write scope, or automated position management.
- Exness is out of scope for this integration. Do not read, write, reconnect, reconfigure, or use Exness credentials or endpoints.
- cTrader is not a dependency for this roadmap.
- Existing Railway services, variables, volumes, schedules, and deployments remain unchanged unless separately approved.
- No provider is considered connected or verified merely because it appears in this plan.

## Market coverage target
The target universe is broad and provider-dependent:
1. Listed equities and ETFs (US first for initial liquid coverage; other exchanges only after feed/licensing validation).
2. Foreign exchange: major, minor, and selected emerging-market pairs.
3. Commodities: spot/reference products and exchange-traded contracts (metals, energy, agriculture).
4. Futures: equity index, rates, FX, energy, metals, and agriculture contracts.
5. Options: listed equity/index/futures options, chains, implied volatility, Greeks, and open interest where licensed.
6. Digital assets: spot and derivatives, centralized venues first; on-chain metrics only from documented lawful APIs.
7. Indices, sovereign rates, government bonds, credit benchmarks, and macroeconomic series.

"All markets" is a coverage objective, not a claim that one free API provides every instrument, exchange, entitlement, or real-time feed.

## Provider evaluation map (not connected)
| Provider / source | Candidate role | Important validation before use |
|---|---|---|
| Twelve Data | Broad equities, ETFs, FX, crypto, reference/fundamental data | Exact exchange/instrument coverage, real-time entitlements, history, quotas, redistribution |
| Finnhub | Equities, FX, crypto, fundamentals and news | Asset-by-asset coverage, exchange permissions, rate limits, news licensing |
| Databento | Institutional historical/live exchange data, futures, options, equities and order book | Venue packages, cost, depth, schema, exchange agreements |
| CME Group market data | Official CME futures/options market data and statistics | Product entitlements, feed type, licensing and contract coverage |
| FRED / ALFRED | Macro series, rates, release history and revisions | Series suitability, update cadence, vintage handling |
| CFTC COT | Public trader-positioning reports | Report category, publication lag, contract mapping and interpretation |
| TradingView alerts | User-authorized alert webhook input | Signed/authenticated endpoint, payload validation, delivery retry and no secrets in payload |
| Copy-trading providers | Optional external strategy intelligence | Official API access, identity verification, independently reconciled trade history; no copying/execution |

Provider documentation is a starting point, not evidence that an account has access. Prefer official APIs and licensed feeds; do not scrape websites or bypass paywalls.

## Integration architecture
1. Instrument master - canonical asset class, venue, provider symbol, currency, timezone, session calendar, tick size, contract multiplier, expiry/roll, and alias mapping.
2. Provider adapters - one adapter per licensed source, read-only, with explicit timeout/retry/rate-limit handling and provenance.
3. Canonical data layer - normalized quotes, trades, OHLCV bars, fundamentals, macro releases, news events, options metrics, and positioning.
4. Quality gate - freshness, missing/duplicate bars, bid/ask sanity, outliers, cross-source divergence, corporate actions, session alignment, and stale-feed detection. Failed quality means NO TRADE.
5. Independent analysis engines - multi-timeframe trend, momentum, breakout, mean reversion, market structure, volatility regime, fundamentals, macro, news/sentiment, options positioning, and cross-asset relationships.
6. Consensus and conflict handling - de-duplicate correlated evidence, expose disagreements, require minimum independent sources, and prefer WAIT when evidence is weak or stale.
7. Validation - walk-forward/out-of-sample tests, transaction-cost sensitivity, slippage assumptions, regime segmentation, calibration, and drift monitoring.
8. Presentation - one analysis record per instrument/timeframe, with evidence, counter-evidence, timestamp, source quality, and expiry.

## Standard analysis record
- symbol, asset_class, venue, timeframe, as_of, expires_at
- decision: BUY / SELL / WAIT (analysis label only)
- entry_zone, targets, invalidation_level (nullable unless supported)
- confidence: omitted until calibrated on out-of-sample data; never fabricate a percentage
- evidence[], counter_evidence[], source_provenance[]
- data_quality: PASS / DEGRADED / FAIL
- risk_flags[], model_versions[], validation_window
- execution: always DISABLED

## Copy-trader intelligence policy
Copy-trader data is optional corroboration, never an execution instruction. A provider must have authorized official data access and independently verifiable history. Screening should include at least 90 days and 100 closed trades as an initial floor, plus profit factor, drawdown, leverage, concentration, consistency, martingale/grid exposure, and strategy drift. Screenshots, marketing claims, leaderboards, and unauthenticated webhooks do not establish verified performance. Until the source is verified, it cannot contribute to consensus.

## Railway fit and rollout
- The public crypto history, research-backtest, and persistent shadow forward-testing additions are deployed on the analysis service. The scheduled runner now requests a bounded forward-test refresh every 15 minutes; the analysis service stores its own ledger on its existing data volume.
- The existing 15-minute runner is suitable only for bounded, slower research refreshes; true streaming requires a separately reviewed worker/service design.
- Keep the parked BTC scanner parked.
- Add integrations behind explicit feature flags and read-only adapter interfaces. Missing credentials or entitlements must produce a clear DISABLED status, not a fallback to an unrelated broker.
- For future providers and asset classes, stage code on a separate Git branch, run offline and contract tests, review cost/licensing, and request approval before production deployment.
- No broker permissions, production API keys, paid data subscriptions, or execution capabilities were added.

## Current implementation status
- Existing app audit: main service, runner, public market sources, quality checks, multi-timeframe analysis, backtesting/walk-forward modules, copy-trade screening, and read-only broker-related routes were inspected.
- Existing symbol coverage is narrower than the target universe; a canonical instrument registry is needed.
- cTrader onboarding remnants exist in the current repository but are not used by this roadmap.
- Exness code already exists in the repository; this project does not call or alter it.
- Provider adapters in this roadmap are candidates only. No provider API credentials have been added and no provider is represented as connected.
- Runtime integration: /market-intelligence/coverage and /market-intelligence/quote are wired into the analysis API. Twelve Data and Finnhub quote adapters are read-only and activate only when their API keys are configured.
- Provider keys are not configured by this code change. FRED, CFTC, CME, Databento and TradingView are listed as future adapters and are not represented as connected.
- The runner retains its existing 15-minute schedule and existing volume/configuration. It invokes only the public analysis service's forward-test refresh route; the analysis service persists shadow records on its own data volume. No runner or analysis-service credentials were added.


## Zero-cost public-source stage (deployed, analysis-only)

The `free_market_intelligence` module adds two explicit public-data paths:

- `/market-intelligence/free-sources` reports real coverage and limitations without implying unsupported asset classes have live feeds.
- `/market-intelligence/free-reference?symbol=BTCUSD&asset_class=crypto` checks Binance, Coinbase Exchange, and Kraken public spot references. It requires at least two venues and no more than 0.50% mid-price dispersion to pass its cross-venue quality gate. Even a passing result is `REFERENCE_ONLY`, never a BUY/SELL instruction.
- `/market-intelligence/free-history?symbol=BTCUSD&interval=15m&limit=200` adds historical BTC/ETH spot-reference OHLC bars from Binance, Coinbase Exchange, and Kraken. It aligns closed UTC bars, requires at least two venues, 60 common bars, fresh data, and no more than 0.50% close dispersion. Coinbase does not provide native 4h candles, so 4h uses Binance and Kraken only. Passing bars remain reference-only and are not Exness CFD prices.
- `/backtest?source=free_crypto&symbol=BTCUSD&interval=15m&limit=200` can run the existing chronological research backtest on the quality-gated cross-venue crypto history. It supports BTCUSD and ETHUSD, requires explicit user-supplied lot/contract/cost assumptions and at least 160 candles, and always returns `NO TRADE` with execution disabled. A failed history quality gate blocks the backtest.
- `/market-intelligence/free-reference?symbol=USDJPY&asset_class=forex` uses ECB daily reference rates. It always returns `WAIT`; daily reference data is not intraday FX data.

The free-source layer requires no API key and has no paid subscription. It does not claim free live coverage for equities, ETFs, futures, options, or commodities. Those classes remain explicitly unavailable through this adapter until a suitable public source is verified. Public exchange spot prices are not Exness CFD prices. The public-reference, historical-crypto, and free-crypto backtest paths are deployed. Provider availability is still evaluated per request; source failures, insufficient common bars, stale data, or excessive venue dispersion return WAIT/NO TRADE. The historical adapter is not yet a substitute for verified broker CFD prices or independently validated live trading performance.


## Forward testing (shadow mode)

- The POST `/forward-test/refresh` route is invoked by the existing scheduled runner every 15 minutes. It quality-gates Binance/Coinbase/Kraken public spot history for BTCUSD and ETHUSD, evaluates the four-timeframe candidate filters, records qualified BUY/SELL candidates as research observations, and updates unresolved outcomes.
- The GET `/forward-test/report` route returns the persisted ledger summary: open/closed observations, win rate with a Wilson interval, expectancy and profit factor in R, plus per-symbol counts. The raw candidate records retain their source provenance and timestamps.
- Each observation uses the 5-minute public-reference close, recorded stop/target levels, and a 12-bar maximum horizon. If a single OHLC bar touches both stop and target, the evaluator conservatively assumes the stop was hit first. It does not infer intrabar price order.
- This is not a broker fill simulation. Public spot prices omit CFD basis, bid/ask spread, commission, financing, slippage and contract-specific sizing. The report therefore describes raw reference-price outcomes, not net tradable performance or predictive accuracy.
- Candidate evidence points are not probabilities. No 100/100 score or calibrated confidence is claimed. A meaningful strategy assessment requires a sufficient live shadow sample, cost-adjusted broker-aligned data, regime coverage and out-of-sample validation.
- The API service uses its existing `/data` persistent volume for the ledger; the runner's separate volume remains separate. No Exness or cTrader access is involved, and execution remains disabled.

