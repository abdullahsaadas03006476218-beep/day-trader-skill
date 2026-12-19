# TradingView evidence webhook

This integration receives confirmed-bar alerts from a user's TradingView chart. It is an evidence inbox only: it does not create BUY/SELL signals, override the system's WAIT gates, verify an Exness CFD quote, or place orders.

## Endpoint
POST `https://day-trader-analysis-production.up.railway.app/tradingview/webhook`

TradingView sends the shared secret inside the JSON body because TradingView alert webhooks do not provide custom Authorization headers. The backend compares it in constant time, rejects stale/unconfirmed/malformed bars, de-duplicates repeated bars, and stores only a bounded history (last 100) on the existing Railway data volume. The secret is never written to the alert ledger or returned by status.

## Alert setup
1. Set a private Railway service variable named `TV_WEBHOOK_TOKEN` to a long random value. Keep it private.
2. Open TradingView on the chart and timeframe you want to monitor.
3. Add `tradingview/AB_ALVI_TradingView_Evidence_Bridge.pine` to Pine Editor, set its **Private webhook token** input to the same value, and add it to the chart.
4. Create an alert for **Any alert() function call**. Set webhook URL to the endpoint above. The script sends confirmed bars only.
5. Check `/tradingview/status` for received alert count and latest symbol/timeframe.

Use separate alerts for each symbol/timeframe you want. TradingView alert availability and webhook access depend on the user's TradingView plan and account features. If webhook alerts are not available on the account, this bridge cannot receive them.

## Safety and data interpretation
- The symbol/tickerid are TradingView's chart symbols, not proof of an Exness symbol mapping.
- TradingView chart feeds can differ by exchange, broker, CFD contract, session and subscription.
- Alert OHLCV is cross-check evidence, not a broker quote or executable price.
- A TradingView alert alone can never produce a trade decision or position size.
- Missing, stale or duplicate alerts are surfaced as such; they do not trigger a trade.
- Execution remains disabled; Exness is not accessed.
