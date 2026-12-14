# Kronos research integration

This repository adds an optional, isolated Kronos-mini inference sidecar based on
[shiyu-coder/Kronos](https://github.com/shiyu-coder/Kronos) (MIT license).

## Design

- Model: `NeoQuasar/Kronos-mini` (4.1M parameters) with
  `NeoQuasar/Kronos-Tokenizer-2k`.
- Input: closed public-reference 5-minute OHLCV candles for
  XAUUSDT, XAUUSD, BTCUSD, EURUSD, GBPUSD and USDJPY.
- Output: a numeric 12-bar (nominally 60-minute) OHLC forecast.
- It is an independent research feature. It does not create BUY/SELL signals,
  calibrated probabilities, entries, stop-losses, take-profits, position sizes,
  or trade approvals.
- The existing signal-quality score does not consume Kronos output. It must
  first be evaluated in shadow mode against the existing forecasts and later
  against closed outcomes before it can be considered as evidence.
- The sidecar contains no broker SDK, credentials, or execution endpoints.
  Exness remains untouched and trade execution remains disabled.

## Deploying the sidecar separately

Create a separate Railway service from this repository and set its root
directory to `kronos_service`. It builds from `kronos_service/Dockerfile`
and listens on port 8080. The image installs CPU PyTorch and downloads the
public Kronos-mini weights from Hugging Face on first inference.

Only after verifying the separate service's memory/CPU allocation and health,
set `KRONOS_SERVICE_URL` on the analysis service to the sidecar's private
Railway URL. Do not expose the sidecar publicly. Do not add a GPU or paid
market-data provider. The existing analysis service will remain unchanged
when this variable is absent.

## Important limits

Kronos is a forecasting model, not an execution model. Its published benchmark
results are not evidence of profitability on these six instruments, on these
specific public feeds, or at this 5-minute horizon. Forecasts are not
probabilities and must not be presented as certainty. Public reference candles
are not Exness CFD quotes and do not model broker spread, commissions,
financing, slippage, contract size, or fills.
