"""Bounded, read-only Exness live tick probe over the account ticks WebSocket."""
import json
import math
import time
from datetime import datetime, timezone

import websocket

from railway_app.exness_readonly import ExnessReadOnlyClient, signed_get_headers


SUPPORTED = ("BTCUSD", "XAUUSD")
MAX_TICK_AGE_SECONDS = 5.0
MAX_FUTURE_SKEW_SECONDS = 2.0
MAX_MESSAGE_BYTES = 65536


class ExnessMarketDataError(RuntimeError):
    """Sanitized market-data failure; never includes signed headers or payloads."""


def _parse_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _positive_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _ws_url(base_url, path):
    if not path.startswith("/") or path.startswith("//"):
        raise ValueError("Invalid WebSocket path")
    return "wss://" + base_url.split("://", 1)[1] + path


def read_live_tick(client, symbol, timeout=8.0, now=None):
    symbol = str(symbol or "").strip().upper()
    if symbol not in SUPPORTED:
        raise ValueError("Use BTCUSD or XAUUSD.")
    timeout = min(max(float(timeout), 2.0), 12.0)

    discovery_path = f"/v1/trading/access-point?account_id={client.account_id}"
    discovery = client._get_json(client.gateway, discovery_path)
    access_point = client.validate_base_url(discovery.get("access_point")) if hasattr(client, "validate_base_url") else None
    if access_point is None:
        from railway_app.exness_readonly import validate_base_url
        access_point = validate_base_url(discovery.get("access_point"))
    if discovery.get("account_id") not in (None, client.account_id):
        raise ExnessMarketDataError("Exness discovery returned a different account ID")

    path = f"/v1/server-events/accounts/{client.account_id}/ws/ticks"
    headers = signed_get_headers(client.api_key, client.key, path)
    ws = None
    deadline = time.monotonic() + timeout
    try:
        ws = websocket.create_connection(
            _ws_url(access_point, path),
            timeout=timeout,
            header=headers,
            subprotocols=["exness-ws-protocol"],
            enable_multithread=False,
        )
        ws.send(json.dumps({
            "id": f"readonly-ticks-{symbol.lower()}",
            "subscribe": {"event": "ticks", "instruments": [symbol]},
        }, separators=(",", ":")))

        while time.monotonic() < deadline:
            ws.settimeout(max(0.2, deadline - time.monotonic()))
            raw = ws.recv()
            if not isinstance(raw, (str, bytes)):
                continue
            if len(raw) > MAX_MESSAGE_BYTES:
                raise ExnessMarketDataError("Exness tick message exceeded the safety limit")
            try:
                message = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(message, dict):
                continue
            candidates = [message]
            if isinstance(message.get("payload"), dict):
                candidates.append(message["payload"])
            tick = next((item for item in candidates
                         if str(item.get("instrument", "")).upper() == symbol
                         and "bid" in item and "ask" in item), None)
            if tick is None:
                continue

            bid = _positive_number(tick.get("bid"))
            ask = _positive_number(tick.get("ask"))
            timestamp = _parse_timestamp(tick.get("timestamp"))
            if bid is None or ask is None or ask < bid or timestamp is None:
                continue
            current = now or datetime.now(timezone.utc)
            if current.tzinfo is None:
                raise ValueError("now must be timezone-aware")
            age = (current.astimezone(timezone.utc) - timestamp).total_seconds()
            fresh = -MAX_FUTURE_SKEW_SECONDS <= age <= MAX_TICK_AGE_SECONDS
            return {
                "status": "LIVE_TICK_RECEIVED",
                "symbol": symbol,
                "account_id": client.account_id,
                "source": "Exness account ticks WebSocket",
                "bid": bid,
                "ask": ask,
                "spread": ask - bid,
                "timestamp": timestamp.isoformat(),
                "received_at": current.astimezone(timezone.utc).isoformat(),
                "age_seconds": round(age, 3),
                "fresh": fresh,
                "broker_quote_verified": bool(fresh),
                "contract_spec_verified": False,
                "decision": "NO TRADE",
                "trade_execution": "disabled",
                "orders_placed": False,
                "credentials_exposed": False,
            }
        raise ExnessMarketDataError("No valid Exness tick arrived before the timeout")
    except ExnessMarketDataError:
        raise
    except Exception:
        raise ExnessMarketDataError("Exness live tick stream unavailable") from None
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
