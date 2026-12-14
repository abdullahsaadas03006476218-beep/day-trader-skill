"""Optional client for the isolated Kronos forecasting sidecar.

The sidecar is disabled unless KRONOS_SERVICE_URL is explicitly configured.
This client sends public-reference candles only and never accesses a broker.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request


_TRANSIENT_HTTP_STATUSES = frozenset((502, 503, 504))
_MAX_ATTEMPTS = 3


def request_kronos_forecast(symbol, candles, interval="5m", timeout=35):
    """Request a numeric research forecast; retry transient sidecar failures."""
    base = os.environ.get("KRONOS_SERVICE_URL", "").strip().rstrip("/")
    if not base:
        return {
            "status": "NOT_CONFIGURED",
            "model": "Kronos-mini",
            "forecast_used_for_signal": False,
            "trade_execution": "disabled",
            "orders_placed": False,
        }
    if interval != "5m" or not isinstance(candles, list) or len(candles) < 55:
        return {
            "status": "INPUT_UNAVAILABLE",
            "reason": "At least 55 public 5-minute candles are required.",
            "forecast_used_for_signal": False,
            "trade_execution": "disabled",
            "orders_placed": False,
        }
    payload = json.dumps({
        "symbol": str(symbol).upper(),
        "interval": interval,
        "candles": candles[-2048:],
        "prediction_bars": 12,
    }).encode("utf-8")
    request = urllib.request.Request(
        base + "/forecast",
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json",
                 "Accept": "application/json",
                 "User-Agent": "day-trader-kronos-client/1.0"},
    )
    last_error = None
    for attempt in range(_MAX_ATTEMPTS):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
            if not isinstance(result, dict) or result.get("status") != "FORECAST_ONLY":
                raise ValueError("Kronos sidecar returned an invalid response.")
            if result.get("symbol") != str(symbol).upper():
                raise ValueError("Kronos sidecar symbol mismatch.")
            result["forecast_used_for_signal"] = False
            result["trade_execution"] = "disabled"
            result["orders_placed"] = False
            result["source_type"] = "PUBLIC_REFERENCE_CANDLES"
            return result
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in _TRANSIENT_HTTP_STATUSES or attempt + 1 >= _MAX_ATTEMPTS:
                break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt + 1 >= _MAX_ATTEMPTS:
                break
        except (ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            break
        # Bounded backoff only for transient transport/availability failures.
        time.sleep(0.25 * (2 ** attempt))

    return {
        "status": "UNAVAILABLE",
        "model": "Kronos-mini",
        "reason": str(last_error)[:180],
        "forecast_used_for_signal": False,
        "trade_execution": "disabled",
        "orders_placed": False,
    }
