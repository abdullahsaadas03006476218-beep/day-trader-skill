# Kronos + Dynamic Market Opportunity Intelligence

## Status and scope

This document defines the safe integration contract. It does not claim that Kronos is installed, that model weights have been downloaded, or that any forecast is live. Kronos upstream: https://github.com/shiyu-coder/Kronos (MIT-licensed repository; preserve upstream notices).

Kronos is an informational model feature, never an execution engine or an independent BUY/SELL authority. Keep it optional and isolated so a missing model, CPU/RAM pressure, or invalid output cannot break the existing analysis API.

## Market universe: core + discovery

Keep the user's six core markets permanently monitored when valid data exists: XAUUSDT, XAUUSD, BTCUSD, EURUSD, GBPUSD, USDJPY.

Do not restrict the scanner to those six. Add a discovery universe drawn only from explicitly supported, free/public adapters and instrument registries. Candidate classes may include liquid FX pairs, major crypto spot/perpetual references, precious/base metals, energy, broad equity indices, and liquid US-listed equities. This is not a promise that every instrument is currently available.

For every candidate, record canonical symbol, asset class, venue/provider, instrument type (spot, CFD reference, future/perpetual, equity), quote currency, session/calendar, source timestamp, supported intervals, and data limitations. De-duplicate aliases. Never compare a spot reference, perpetual contract and CFD as if they were the same instrument.

Reject or mark unavailable any candidate without a supported adapter, adequate history, valid OHLCV, closed bars, fresh data, session-aware continuity, and source provenance. A discovery failure must be reported as a feed failure, not silently turned into a directional signal.

## Kronos feature contract

1. Load a matching pretrained tokenizer and predictor from the upstream model family. Select model size only after measuring memory and latency; do not assume mini is automatically best.
2. Pass only validated, chronological, closed OHLCV bars. Normalize intervals and timestamps; never feed unfinished candles.
3. Produce a structured research record: forecast horizon, model/version, input source and interval, as-of time, predicted candle path/summary, uncertainty or dispersion where available, volatility/range context, inference latency, and validation status.
4. Treat output as one independent feature alongside MTF structure, volatility, volume/liquidity, cross-venue agreement, macro/news catalysts, and (where relevant) derivatives positioning.
5. If instrument class, frequency, volume semantics, or provider differs from model assumptions, label forecast out-of-domain and exclude it from combined scoring until validated.
6. Never convert a model score into probability of profit. No confidence percentage unless calibrated against held-out realized outcomes for that instrument class and horizon.
7. Kronos unavailable, stale, malformed, contradictory, or out-of-domain means neutral/unavailable evidence, never a fallback trade signal.

## Significant-move and opportunity ranking

Rank opportunities across the discovered universe, not by fixed symbol preference. Highlight candidates only when independent evidence supports them: unusual realized/forecast volatility relative to their own history; breakout or compression-release structure on closed candles; appropriate volume/liquidity confirmation; alignment across relevant timeframes; cross-venue agreement where independent sources exist; verified news, scheduled event or filing catalyst; and acceptable spread/cost/contract information where available.

Use separate labels: MOVE WATCH (conditions building), MOVE CONFIRMED (closed-bar expansion with corroboration), and NO EDGE / WAIT. Show why it ranked, what invalidates it, missing data, and source freshness. A move already extended is late/chasing risk, not a fresh opportunity. Never promise that a large profitable move is coming.

Rank within asset class; do not compare raw ATR or price changes across different instruments. Keep score components visible for audit and avoid double-counting correlated features from the same feed/model.

## Integration across all 11 skills

- trader-scanner — build core + dynamic discovery universe; shortlist unusual volatility, compression, breakout and liquidity candidates. Scanner hits are research leads, not buy signals.
- trader-news — attach verified news, SEC filings, macro events and event-gap warnings to each candidate; headlines alone never confirm direction.
- trader-entry — translate a qualified watch into a closed-bar confirmation level and invalidate stale/extended entries; no entry from a Kronos forecast alone.
- trader-exit — use structure/volatility-aware invalidation and target scenarios; forecast reversal or thesis break is information, not an automatic order.
- trader-timemachine — run chronological walk-forward and shadow tests by symbol, asset class, horizon and regime; compare Kronos vs baseline and baseline-without-Kronos.
- trader-risk — enforce the existing $0.50 maximum planned-loss ceiling as a hard filter; if verified contract/quote/cost data is missing, return WAIT. A stop cannot guarantee realized loss.
- trader-budget — show risk feasibility only after instrument contract, conversion and costs are verified; never infer lot size from public reference prices.
- trader-broker — informational readiness only. Do not call broker tools, access Exness, create tickets, submit orders or enable execution.
- trader-alerts — alert on fresh MOVE WATCH / MOVE CONFIRMED states, invalidation and source outages; deduplicate and suppress stale/chasing alerts.
- trader-analyst — explain model/baseline agreement, regime, volatility, catalysts, uncertainty, source quality and what would disprove the thesis.
- trader-pelosi — keep public Congressional PTR disclosures as separate, delayed US-equity context only when a discovered US stock is affected; label filing date and trade-to-disclosure delay. Never imply insider information or apply it to FX/crypto/metals.

## Validation gates before any live influence

- Unit tests for OHLCV validation, closed-bar handling, alias mapping, session calendars, stale/outage behavior, out-of-domain handling, and safe neutral fallback.
- Deterministic inference tests using fixtures; no network/model download in unit tests.
- Shadow forward tests with next-bar entry assumptions, realistic exits, gaps, and asset-appropriate calendars.
- Compare baseline vs baseline + Kronos out-of-sample, per instrument and regime. Track coverage, forecast error, directional calibration, expectancy in R, drawdown, and confidence intervals.
- Require at least 30 closed shadow observations per instrument for a preliminary descriptive read; that is not statistically conclusive. Do not call a best/profitable market before adequate samples and cost-aware comparisons.
- Keep Kronos disabled from signal scoring until these gates pass.

## Hard safety constraints

- Analysis and research only. No trade execution, copy trading, order placement, or automated broker actions.
- Exness remains untouched and isolated; do not call Exness APIs or use credentials.
- No paid market-data subscriptions or model-hosting costs without separate explicit approval.
- Public prices are references, not executable broker quotes. Missing bid/ask, contract specs, spread, commission, financing, conversion or slippage means no executable trade recommendation.
- No guaranteed accuracy, profit, or prediction of a future large move.
