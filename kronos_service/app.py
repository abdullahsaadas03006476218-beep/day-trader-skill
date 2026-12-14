"""Isolated CPU-only Kronos-mini inference service.

Accepts public-reference OHLCV candles and returns a numeric forecast only.
It has no broker credentials, broker SDK, order routes, or execution code.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
import threading

SUPPORTED = {"XAUUSDT", "XAUUSD", "BTCUSD", "EURUSD", "GBPUSD", "USDJPY"}
MODEL = None
PREDICTOR = None
MODEL_ERROR = None
MODEL_LOCK = threading.Lock()


def _load_model():
    global MODEL, PREDICTOR, MODEL_ERROR
    if PREDICTOR is not None:
        return PREDICTOR
    with MODEL_LOCK:
        if PREDICTOR is not None:
            return PREDICTOR
        if MODEL_ERROR is not None:
            raise RuntimeError(MODEL_ERROR)
        try:
            from model import Kronos, KronosTokenizer, KronosPredictor
            tokenizer = KronosTokenizer.from_pretrained(
                os.environ.get("KRONOS_TOKENIZER_ID", "NeoQuasar/Kronos-Tokenizer-2k")
            )
            model = Kronos.from_pretrained(
                os.environ.get("KRONOS_MODEL_ID", "NeoQuasar/Kronos-mini")
            )
            model.eval()
            PREDICTOR = KronosPredictor(model, tokenizer, max_context=2048)
            MODEL = model
            return PREDICTOR
        except Exception as exc:
            MODEL_ERROR = "model_load_failed: " + str(exc)[:180]
            raise RuntimeError(MODEL_ERROR) from exc


def _validate(payload):
    if not isinstance(payload, dict):
        raise ValueError("JSON object required.")
    symbol = str(payload.get("symbol", "")).upper()
    if symbol not in SUPPORTED:
        raise ValueError("Unsupported symbol; use one of the six configured markets.")
    if payload.get("interval") != "5m":
        raise ValueError("Only 5m candles are accepted.")
    candles = payload.get("candles")
    if not isinstance(candles, list) or not 55 <= len(candles) <= 2048:
        raise ValueError("Between 55 and 2048 candles are required.")
    normalized = []
    previous = None
    for row in candles:
        if not isinstance(row, dict):
            raise ValueError("Each candle must be an object.")
        stamp = datetime.fromisoformat(str(row["time"]).replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("Candle timestamps must be timezone-aware.")
        stamp = stamp.astimezone(timezone.utc)
        values = {}
        for key in ("open", "high", "low", "close"):
            value = float(row[key])
            if not math.isfinite(value) or value <= 0:
                raise ValueError("OHLC values must be finite and positive.")
            values[key] = value
        if values["high"] < max(values["open"], values["close"], values["low"]):
            raise ValueError("Invalid candle high.")
        if values["low"] > min(values["open"], values["close"]):
            raise ValueError("Invalid candle low.")
        if previous is not None and stamp <= previous:
            raise ValueError("Candles must be strictly chronological.")
        if int(stamp.timestamp()) % 300 != 0:
            raise ValueError("5m candle timestamps must align to a 5-minute boundary.")
        if stamp + timedelta(minutes=5) > datetime.now(timezone.utc):
            raise ValueError("The final candle is not confirmed closed.")
        previous = stamp
        normalized.append({"time": stamp, **values,
                           "volume": max(0.0, float(row.get("volume", 0) or 0)),
                           "amount": max(0.0, float(row.get("amount", 0) or 0))})
    latest_close_time = previous + timedelta(minutes=5)
    age_seconds = (datetime.now(timezone.utc) - latest_close_time).total_seconds()
    if age_seconds < -60 or age_seconds > 15 * 60:
        raise ValueError("Latest public 5m candle is stale; no forecast will be generated.")
    prediction_bars = payload.get("prediction_bars", 12)
    if isinstance(prediction_bars, bool) or prediction_bars != 12:
        raise ValueError("prediction_bars is fixed at 12 for this research adapter.")
    return symbol, normalized


def forecast(payload):
    symbol, candles = _validate(payload)
    import pandas as pd

    predictor = _load_model()
    frame = pd.DataFrame(candles)
    x_timestamp = pd.Series(frame.pop("time"))
    frame = frame[["open", "high", "low", "close", "volume", "amount"]]
    last_time = x_timestamp.iloc[-1]
    y_timestamp = pd.Series([
        last_time + timedelta(minutes=5 * offset) for offset in range(1, 13)
    ])
    predicted = predictor.predict(
        df=frame,
        x_timestamp=x_timestamp,
        y_timestamp=y_timestamp,
        pred_len=12,
        T=1.0,
        top_p=0.9,
        sample_count=1,
    )
    last = predicted.iloc[-1]
    observed_close = float(frame.iloc[-1]["close"])
    forecast_close = float(last["close"])
    if not math.isfinite(forecast_close) or forecast_close <= 0:
        raise RuntimeError("Model returned an invalid forecast.")
    forecast_high = float(predicted["high"].max())
    forecast_low = float(predicted["low"].min())
    return {
        "status": "FORECAST_ONLY",
        "symbol": symbol,
        "model": "Kronos-mini",
        "model_repository": "NeoQuasar/Kronos-mini",
        "tokenizer_repository": "NeoQuasar/Kronos-Tokenizer-2k",
        "input_bars": len(candles),
        "prediction_bars": 12,
        "horizon": "12 x 5-minute bars (nominally 60 minutes)",
        "last_observed_time": candles[-1]["time"].isoformat(),
        "last_observed_close": observed_close,
        "forecast_end_time": y_timestamp.iloc[-1].isoformat(),
        "forecast_close": forecast_close,
        "forecast_return_pct": (forecast_close / observed_close - 1.0) * 100.0,
        "forecast_high_envelope": forecast_high,
        "forecast_low_envelope": forecast_low,
        "probability": None,
        "confidence": None,
        "decision": "WAIT",
        "interpretation": "Model projection only; not a calibrated probability, signal, entry, stop, target, or broker price.",
        "execution": "disabled",
        "orders_placed": False,
    }


class Handler(BaseHTTPRequestHandler):
    def _respond(self, code, payload):
        body = json.dumps(payload, allow_nan=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._respond(200, {
                "ok": True, "service": "kronos-research-sidecar",
                "model": "Kronos-mini", "model_loaded": PREDICTOR is not None,
                "execution": "disabled",
            })
        else:
            self._respond(404, {"error": "not_found", "execution": "disabled"})

    def do_POST(self):
        if self.path != "/forecast":
            self._respond(404, {"error": "not_found", "execution": "disabled"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 2_000_000:
                raise ValueError("Request body must be between 1 byte and 2 MB.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            self._respond(200, forecast(payload))
        except (ValueError, KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._respond(400, {"status": "INVALID_INPUT", "error": str(exc)[:180],
                                "decision": "WAIT", "execution": "disabled"})
        except Exception as exc:
            self._respond(503, {"status": "MODEL_UNAVAILABLE", "error": str(exc)[:180],
                                "decision": "WAIT", "execution": "disabled"})

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
