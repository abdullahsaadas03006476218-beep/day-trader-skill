# Universal Market Intelligence — Integration Blueprint

## Purpose
Extend the existing Railway analysis application into a multi-asset market-intelligence system. This document and the registry module are additive foundations; they do not enable external feeds, change production services, or place trades.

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
1. Instrument master — canonical asset class, venue, provider symbol, currency, timezone, session calendar, tick size, contract multiplier, expiry/roll, and alias mapping.
2. Provider adapters — one adapter per licensed source, read-only, with explicit timeout/retry/rate-limit handling and provenance.
3. Canonical data layer — normalized quotes, trades, OHLCV bars, fundamentals, macro releases, news events, options metrics, and positioning.
4. Quality gate — freshness, missing/duplicate bars, bid/ask sanity, outliers, cross-source divergence, corporate actions, session alignment, and stale-feed detection. Failed quality means NO TRADE.
5. Independent analysis engines — multi-timeframe trend, momentum, breakout, mean reversion, market structure, volatility regime, fundamentals, macro, news/sentiment, options positioning, and cross-asset relationships.
6. Consensus and conflict handling — de-duplicate correlated evidence, expose disagreements, require minimum independent sources, and prefer WAIT when evidence is weak or stale.
7. Validation — walk-forward/out-of-sample tests, transaction-cost sensitivity, slippage assumptions, regime segmentation, calibration, and drift monitoring.
8. Presentation — one analysis record per instrument/timeframe, with evidence, counter-evidence, timestamp, source quality, and expiry.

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
- Keep the existing main service and scheduled runner as they are during this stage.
- The existing 15-minute runner is suitable only for bounded, slower research refreshes; true streaming requires a separately reviewed worker/service design.
- Keep the parked BTC scanner parked.
- Add integrations behind explicit feature flags and read-only adapter interfaces. Missing credentials or entitlements must produce a clear DISABLED status, not a fallback to an unrelated broker.
- Stage code on a separate Git branch, run offline tests and contract tests, review cost/licensing, then request approval before any production deployment.
- No production rollout is part of this change.

## Current implementation status
- Existing app audit: main service, runner, public market sources, quality checks, multi-timeframe analysis, backtesting/walk-forward modules, copy-trade screening, and read-only broker-related routes were inspected.
- Existing symbol coverage is narrower than the target universe; a canonical instrument registry is needed.
- cTrader onboarding remnants exist in the current repository but are not used by this roadmap.
- Exness code already exists in the repository; this project does not call or alter it.
- Provider adapters in this roadmap are candidates only. No provider API credentials have been added and no provider is represented as connected.
- This branch adds a registry/blueprint only. It does not change runtime routing, the runner, service configuration, environment variables, or production deployments.
