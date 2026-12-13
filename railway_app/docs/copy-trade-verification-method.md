# Copy-trade verification method (signal-only)

## Purpose and hard boundary

This workflow evaluates third-party strategy providers as research candidates. It does not connect broker accounts, transmit orders, or copy trades. The production decision remains `WAIT` until a provider's identity, live account record, data provenance, and current signal feed have been independently verified. A provider's own `verified_live: true` field is a claim, not proof.

## 1. Source discovery and identity

Accept a candidate only when all of the following can be established:

- The legal provider/operator identity and exact strategy/account are identifiable.
- The provider is available through a recognized platform or a verifiable broker-linked account statement.
- The record is explicitly a real-money/live account, not demo, simulated, backtested, or selectively reported.
- The source exposes the complete trade history and equity curve, not just balance growth, screenshots, monthly returns, or a curated sample.
- The record has a stable public verification page or platform API/export whose origin and account identity can be checked.
- The source and provider are permitted to serve the user's jurisdiction. Check the relevant regulator register and warnings; do not infer authorisation from a platform badge.

Potential evidence venues to investigate (not endorsements): Myfxbook account verification, cTrader Copy strategy statistics, MQL5 Signals account monitoring, and Darwinex strategy track records. Availability, legal status, broker compatibility, and raw-data export must be checked for the exact strategy and user's country before considering a provider.

## 2. Minimum quantitative gates

All gates must pass; do not average away a failed risk gate:

| Metric | Minimum / maximum | Verification requirement |
|---|---:|---|
| Live history | >= 90 days; prefer 12+ months | Continuous dated account history |
| Closed trades | >= 100 | Full trade list, not open positions alone |
| Profit factor | >= 1.20 net of fees | Recompute from closed-trade P/L |
| Maximum equity drawdown | <= 15% | Equity curve including floating losses |
| Risk per trade | <= 1% | Reconstruct position risk from stop and contract data |
| Average R | > 0 | Recompute using initial risk per trade |
| Strategy behavior | No martingale/grid | Inspect lot progression, exposure, and recovery sequences |
| Return concentration | No single trade/month dominates | Contribution and outlier analysis |
| Leverage/exposure | Within explicit cap | Peak margin and correlated exposure |

These are screening thresholds, not proof of safety or a forecast. A 90-day record is only an initial filter; prefer a full market cycle and 12+ months.

## 3. Recompute from raw records

For every closed trade, normalize symbol, side, open/close timestamps, size, entry, exit, stop (if recorded), gross P/L, commission, swap/financing, and currency conversion. Then calculate:

- Net profit factor = sum of positive net trade P/L / absolute sum of negative net trade P/L.
- Equity drawdown from the high-water mark, including floating equity where available; report percentage and cash drawdown.
- R-multiple per trade from the initial planned risk, not a retrospectively moved stop.
- Exposure overlap, largest concurrent risk, instrument concentration, and correlated positions.
- Monthly net returns, worst month, longest losing streak, recovery time, and profit concentration.
- Sensitivity to spread, commission, swap, slippage, and latency.

If stop-loss history, floating equity, fees, or complete records are unavailable, mark the metric **unverified** and reject the provider for live consideration.

## 4. Signal-feed validation

A live signal must include provider ID, immutable source reference, symbol, side, timestamp with timezone, entry or entry zone, stop, target, position-risk estimate, and source trade/order identifier. Reject:

- Signals older than 180 seconds or materially future-dated.
- Missing/invalid stop or target; wrong directional geometry; reward/risk below 1.5R.
- Duplicates, edited/deleted signals, conflicting directions, or signals that cannot be matched to the provider's source account.
- Symbols/contracts that do not match the user's broker specification.

Require at least two independently verified, metrics-qualified providers to agree before creating a research candidate. Consensus is not a trade instruction; disagreement or missing evidence returns WAIT.

## 5. Broker and execution compatibility

Before even considering a manual signal, compare the provider's instrument and contract with the exact Exness instrument suffix, contract size, minimum volume, leverage, trading hours, spread, commission, swap, stop distance, and execution model. Provider entry prices and fills will differ from the user's broker. Recalculate risk using the user's broker quote and contract specification; never copy the provider's lot size.

The current project has Exness read-only access only. Do not request or add trading scopes, passwords, investor/master passwords, MT4/MT5 credentials, or order endpoints. No account linking, order placement, or automatic replication is part of this method.

## 6. Decision states

- `REJECT`: hard quantitative gate fails, suspicious behavior, incomplete history, or jurisdiction/provider concern.
- `UNVERIFIED`: source identity, live status, raw history, or equity data cannot be independently confirmed.
- `RESEARCH_ONLY`: quantitative gates pass on supplied data, but source authenticity or broker compatibility is not independently verified.
- `WATCH`: evidence independently checked; continue monitoring for at least 30 additional days and reconcile new trades.
- `MANUAL_SIGNAL_CANDIDATE`: all evidence, broker compatibility, freshness, and risk checks pass. This still does not authorize an order.

No candidate may be promoted based solely on provider-submitted JSON fields or a screenshot. Record source URL, evidence capture time, reviewer, data hash, and unresolved limitations for every review.

## 7. Operational safeguards

- Keep copy-trade evaluation separate from the Exness signal-quality engine.
- Default to WAIT on missing, stale, conflicting, or unverifiable data.
- Never market a score as a probability of winning or promise 99% accuracy.
- Reassess after material drawdown, strategy/lot-size change, provider ownership change, or feed outage.
- Keep an audit trail of rejected candidates and reasons; do not silently remove failed months or closed accounts.

## Regulatory and investor-protection references

- UK FCA, [Copy trading](https://www.fca.org.uk/firms/copy-trading): explains when automated copying can constitute portfolio management and related authorisation obligations.
- ESMA, [Supervisory briefing on firms offering copy trading services](https://www.esma.europa.eu/sites/default/files/2023-03/ESMA35-42-1428_Supervisory_Briefing_on_Copy_Trading.pdf): expectations on fair performance presentation, costs, suitability/appropriateness, and qualifications of copied traders.
- IOSCO, [Online imitative trading practices: copy trading, mirror trading, social trading](https://www.iosco.org/library/pubdocs/pdf/IOSCOPD793.pdf): highlights risks from automatic imitation and unverified track records.

**Current integration status:** no native copy-trade platform connector is configured. The webhook can screen submitted statistics and fresh signals, but submitted fields (including `verified_live: true`) are claims, not source proof. The API's public webhook path does not accept a caller-supplied verified-provider list. Consensus requires an internal `verified_provider_ids` attestation supplied by a trusted platform adapter; until one is implemented and connected, the provider count eligible for consensus is zero and the result remains `UNVERIFIED_WAIT`.

### Integration paths and prerequisites

- **cTrader Open API (preferred direct integration):** supports OAuth 2.0 with the `accounts` scope for view-only account/statistics access; `trading` scope can permit trading and must not be requested. A production connector needs an approved Spotware application, client ID/secret, a registered HTTPS redirect URI, and the account owner's explicit OAuth consent. The account's deal history can then be retrieved and reconciled. The project currently has none of those app credentials or a connected cTrader account.
- **Myfxbook API:** its documented API is for personal account data and watched-account summaries; it is not a general-purpose API for pulling arbitrary provider raw histories. Never send a Myfxbook password/session token in Telegram or a public webhook. A user-authorized read-only session would still need a suitable account and data permissions.
- **MQL5 Signals / Darwinex:** no supported authenticated native connector is configured. Use official exports/API only where the provider and platform grant access; do not scrape private pages or treat screenshots as verification.
- **Generic provider webhook:** suitable for signal transport only. A shared webhook token authenticates the sender, not the trading account or its performance. It cannot independently attest a provider.

Until a trusted adapter is built and authorized by the user, submitted provider figures may be quantitatively screened for research but cannot contribute to consensus or change the trading signal. Never ask for master/investor passwords, MT4/MT5 credentials, or trading permissions.


## cTrader Open API read-only onboarding

The service now exposes an OAuth onboarding flow:

- `GET /copytrade/ctrader/connect` starts cTrader authorization.
- `GET /copytrade/ctrader/callback` validates one-time signed state, exchanges the authorization code and stores the token bundle encrypted.
- `GET /copytrade/ctrader/status` reports token-store status without returning credentials.

The authorization request hard-codes `scope=accounts`; it never requests the `trading` scope. OAuth tokens are encrypted with Fernet and written to the Railway persistent mount at `/data/ctrader_tokens.enc`. OAuth state is one-time, signed, and stored at `/data/ctrader_oauth_states.json`. Both files are created with restrictive file permissions.

### Required Railway configuration

- `CTRADER_CLIENT_ID` - application client ID from the cTrader Open API portal.
- `CTRADER_CLIENT_SECRET` - application secret, entered only in Railway variables.
- `CTRADER_REDIRECT_URI` - exactly `https://day-trader-analysis-production.up.railway.app/copytrade/ctrader/callback`, and the same URI must be registered in the cTrader application.
- `CTRADER_OAUTH_STATE_SECRET` - service-generated signing secret.
- `CTRADER_TOKEN_ENCRYPTION_KEY` - service-generated Fernet key.
- `CTRADER_TOKEN_STORE_PATH=/data/ctrader_tokens.enc`.
- `CTRADER_STATE_STORE_PATH=/data/ctrader_oauth_states.json`.

Attach a persistent Railway volume at `/data` before enabling OAuth. Never commit credentials or paste secrets into Telegram/chat.

**Scope limitation:** completing OAuth proves that the user authorized this application for view-only access to selected cTrader accounts. It does not by itself verify a third-party copy provider, fetch raw deal history, or qualify a provider for consensus. The cTrader Protobuf account/history adapter is a separate next engineering stage. Until that adapter independently reconciles account identity and raw history, `provider_history_verified=false`, native provider connector count remains zero, and copy-trade consensus remains blocked.
