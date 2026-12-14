"""Bounded, read-only Exness market-data probes for live ticks and instrument rules."""
import json
import math
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode

import websocket

from railway_app.exness_readonly import signed_get_headers, validate_base_url

SUPPORTED = ("BTCUSD", "XAUUSD", "EURUSD", "USDJPY", "GBPJPY")
COMMISSION_FREE_ACCOUNT_TYPES = {"STANDARD", "STANDARD CENT", "PRO"}
MAX_TICK_AGE_SECONDS = 5.0
MAX_FUTURE_SKEW_SECONDS = 2.0
MAX_MESSAGE_BYTES = 65536
CONDITION_FIELDS = (
    "instrument", "description", "international_name", "category",
    "base_currency", "quote_currency", "margin_currency", "point_digits",
    "calc_mode", "exec_mode", "margin_percent", "contract_size",
    "volume_min", "volume_max", "volume_step", "swap_long", "swap_short",
    "swap_multipliers", "trade_mode", "order_types", "filling_modes",
    "trade_sessions", "commission_settings",
)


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


def _valid_commission_settings(value):
    if not isinstance(value, dict):
        return False
    kind = value.get("commission_type")
    amount = (value.get("commission_value") or {}).get("amount")
    currency = (value.get("commission_value") or {}).get("currency")
    if kind not in ("undefined", "per_lot_per_side", "per_lot_per_trade", "per_million_usd"):
        return False
    try:
        amount_number = float(amount)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(amount_number) and amount_number >= 0
            and isinstance(currency, str) and bool(currency.strip())):
        return False
    # "undefined" does not define a fee formula, even when amount is zero.
    return kind in ("per_lot_per_side", "per_lot_per_trade", "per_million_usd")


def _ws_url(base_url, path):
    if not path.startswith("/") or path.startswith("//"):
        raise ValueError("Invalid WebSocket path")
    return "wss://" + base_url.split("://", 1)[1] + path


def _resolve_access_point(client):
    cached = getattr(client, "_market_access_point", None)
    if cached:
        return cached
    path = f"/v1/trading/access-point?account_id={client.account_id}"
    discovery = client._get_json(client.gateway, path)
    if discovery.get("account_id") not in (None, client.account_id):
        raise ExnessMarketDataError("Exness discovery returned a different account ID")
    access_point = validate_base_url(discovery.get("access_point"))
    client._market_access_point = access_point
    return access_point


def read_instrument_conditions(client, symbol):
    symbol = str(symbol or "").strip().upper()
    if symbol not in SUPPORTED:
        raise ValueError("Use BTCUSD, XAUUSD, EURUSD, USDJPY or GBPJPY.")
    path = (
        f"/v1/configuration/accounts/{client.account_id}/"
        f"instruments/{symbol}/conditions"
    )
    payload = client._get_json(_resolve_access_point(client), path)
    if str(payload.get("instrument", "")).upper() != symbol:
        raise ExnessMarketDataError("Exness returned conditions for a different instrument")

    conditions = {key: payload[key] for key in CONDITION_FIELDS if key in payload}
    digits = conditions.get("point_digits")
    price_step = (
        10 ** (-digits)
        if isinstance(digits, int) and not isinstance(digits, bool) and 0 <= digits <= 10
        else None
    )
    contract_verified = (
        _positive_number(conditions.get("contract_size")) is not None
        and _positive_number(conditions.get("volume_min")) is not None
        and _positive_number(conditions.get("volume_step")) is not None
        and price_step is not None
        and conditions.get("trade_mode") in ("enabled", "trading_disabled")
    )
    account_path = f"/v1/configuration/accounts/{client.account_id}/account"
    account = client._get_json(_resolve_access_point(client), account_path)
    settings = account.get("settings") if isinstance(account.get("settings"), dict) else {}
    account_currency = settings.get("currency") or account.get("currency")
    account_currency = account_currency.strip().upper() if isinstance(account_currency, str) else None
    account_name = account.get("account_name")
    account_type = account_name.strip().upper() if isinstance(account_name, str) else None

    commission = conditions.get("commission_settings")
    commission_value = commission.get("commission_value", {}) if isinstance(commission, dict) else {}
    commission_currency = commission_value.get("currency") if isinstance(commission_value, dict) else None
    commission_schedule_verified = (
        _valid_commission_settings(commission)
        and isinstance(account_currency, str)
        and isinstance(commission_currency, str)
        and commission_currency.upper() == account_currency
    )
    account_type_commission_free = commission is None and account_type in COMMISSION_FREE_ACCOUNT_TYPES
    fees_verified = bool(commission_schedule_verified or account_type_commission_free)
    if commission_schedule_verified:
        commission_verification_source = "Exness instrument commission_settings"
        fees_verification_reason = "A supported commission formula and amount are present in the account currency."
        commission_policy = None
    elif account_type_commission_free:
        commission_verification_source = "Exness account type policy"
        fees_verification_reason = (
            f"Exness identifies the {account_name} account type as commission-free; "
            "the instrument commission_settings field was omitted."
        )
        commission_policy = {
            "type": "commission_free_account_type",
            "amount": "0",
            "currency": account_currency,
        }
    else:
        commission_verification_source = None
        fees_verification_reason = (
            "Commission schedule is missing, incomplete, unsupported, or denominated "
            "in a different currency; account type does not independently establish zero commission."
        )
        commission_policy = None

    # Exness returns swap values and weekday multipliers, but the public
    # instrument-condition schema available to this integration does not define
    # their calculation unit/formula. Preserve raw values; never convert them
    # into account-currency costs without an authoritative unit definition.
    swap_values_available = (
        conditions.get("swap_long") is not None
        and conditions.get("swap_short") is not None
        and isinstance(conditions.get("swap_multipliers"), list)
    )
    swap_costs_verified = False
    swap_verification_reason = (
        "Raw swap rates and multipliers are present, but their charge unit and "
        "account-currency calculation are not verified from the available API schema."
        if swap_values_available else
        "Swap rates or weekday multipliers are missing."
    )

    quote_currency = conditions.get("quote_currency")
    pnl_rule_verified = (
        _positive_number(conditions.get("contract_size")) is not None
        and isinstance(conditions.get("base_currency"), str)
        and isinstance(quote_currency, str)
        and quote_currency.upper() == "USD"
        and isinstance(account_currency, str)
        and account_currency == "USD"
        and conditions.get("calc_mode") in ("forex", "cfd", "forex_no_leverage", "cfd_leverage")
    )
    return {
        "source": "Exness account instrument-conditions REST endpoint",
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "values": conditions,
        "price_step": price_step,
        "contract_spec_verified": bool(contract_verified),
        "account_currency": account_currency,
        "account_name": account_name,
        "commission_settings_available": isinstance(commission, dict),
        "commission_settings": commission if isinstance(commission, dict) else None,
        "commission_policy": commission_policy,
        "commission_verification_source": commission_verification_source,
        "fees_verified": bool(fees_verified),
        "fees_verification_reason": fees_verification_reason,
        "swap_values_available": bool(swap_values_available),
        "swap_costs_verified": bool(swap_costs_verified),
        "swap_verification_reason": swap_verification_reason,
        "slippage_costs_verified": False,
        "slippage_verification_reason": "Slippage is execution-dependent and cannot be proven from a quote snapshot.",
        "execution_costs_verified": False,
        "execution_costs_verification_reason": "Commission is verified, but swap charging and execution slippage are not fully verified.",
        "risk_budget_verified": False,
        "risk_budget_verification_reason": "The maximum-loss budget cannot be certified until all applicable holding and execution costs are bounded.",
        "pnl_rule_verified": bool(pnl_rule_verified),
        "pnl_calculation": {
            "formula": "price_difference * lots * contract_size",
            "result_currency": quote_currency,
            "account_currency": account_currency,
            "conversion_required": bool(
                isinstance(quote_currency, str) and isinstance(account_currency, str)
                and quote_currency.upper() != account_currency
            ),
            "verification_basis": "Exness contract-size pip-value convention; direct conversion only when quote and account currencies are both USD."
        },
    }



HISTORICAL_TIMEFRAME_SECONDS = {
    "S1": 1, "S5": 5, "S15": 15,
    "M1": 60, "M3": 180, "M5": 300, "M10": 600,
    "M15": 900, "M30": 1800,
    "H1": 3600, "H2": 7200, "H4": 14400,
    "D1": 86400, "W1": 604800,
}


def read_historical_candles(client, symbol, timeframe, start, end,
                            price_type="both", max_total_candles=5000):
    """Read bounded, timestamped Exness candles; never falls back to public data."""
    symbol = str(symbol or "").strip().upper()
    timeframe = str(timeframe or "").strip().upper()
    price_type = str(price_type or "").strip().lower()
    if symbol not in SUPPORTED:
        raise ValueError("Use BTCUSD, XAUUSD, EURUSD, USDJPY or GBPJPY.")
    if timeframe not in HISTORICAL_TIMEFRAME_SECONDS:
        raise ValueError("Unsupported historical candle timeframe.")
    if price_type not in ("bid", "ask", "both"):
        raise ValueError("price_type must be bid, ask or both.")
    if (isinstance(max_total_candles, bool) or
            not isinstance(max_total_candles, int) or
            not 1 <= max_total_candles <= 10000):
        raise ValueError("max_total_candles must be an integer from 1 to 10000.")
    start_time, end_time = _parse_timestamp(start), _parse_timestamp(end)
    if start_time is None or end_time is None or start_time >= end_time:
        raise ValueError("Historical candle range must use timezone-aware start/end with start before end.")

    # Exness candles are timestamped at the opening of each timeframe. Align
    # the requested start down to that UTC boundary so the first candle that
    # overlaps the requested interval is not incorrectly rejected as early.
    timeframe_seconds = HISTORICAL_TIMEFRAME_SECONDS[timeframe]
    start_epoch = int(start_time.timestamp())
    aligned_start_epoch = (start_epoch // timeframe_seconds) * timeframe_seconds
    start_time = datetime.fromtimestamp(aligned_start_epoch, tz=timezone.utc)

    # Exness currently documents a 1,000-candle per-request maximum.
    # Chunk by 999 timeframe slots to respect the limit and avoid boundary overlap.
    chunk_seconds = HISTORICAL_TIMEFRAME_SECONDS[timeframe] * 999
    access_point = _resolve_access_point(client)
    path_prefix = f"/v1/market-data/accounts/{client.account_id}/candles"
    all_candles = []
    cursor = start_time
    previous_time = None
    while cursor < end_time:
        chunk_end = min(end_time, cursor + timedelta(seconds=chunk_seconds))
        params = {
            "instrument": symbol,
            "price_type": price_type,
            "timeframe": timeframe,
            "from": cursor.isoformat(),
            "to": chunk_end.isoformat(),
        }
        path = path_prefix + "?" + urlencode(params)
        payload = client._get_json(access_point, path)
        candles = payload.get("candles") if isinstance(payload, dict) else None
        if not isinstance(candles, list):
            raise ExnessMarketDataError("Exness historical candle response had an unexpected shape.")
        if len(candles) > 1000:
            raise ExnessMarketDataError("Exness exceeded the documented candle request limit.")
        for candle in candles:
            if not isinstance(candle, dict):
                raise ExnessMarketDataError("Exness returned a malformed historical candle.")
            stamp = _parse_timestamp(candle.get("time"))
            if stamp is None:
                raise ExnessMarketDataError(
                    "Exness returned a candle with an invalid or timezone-naive timestamp.")
            if stamp < start_time or stamp >= end_time:
                raise ExnessMarketDataError(
                    "Exness returned a candle outside the requested time range "
                    f"(candle_time={stamp.isoformat()}, "
                    f"requested_from={start_time.isoformat()}, "
                    f"requested_to_exclusive={end_time.isoformat()}, "
                    f"timeframe={timeframe}).")
            if previous_time is not None and stamp <= previous_time:
                raise ExnessMarketDataError("Exness historical candles are not strictly chronological.")
            if price_type == "both":
                bid, ask = candle.get("bid"), candle.get("ask")
                if not isinstance(bid, dict) or not isinstance(ask, dict):
                    raise ExnessMarketDataError("Exness bid/ask candle is missing one price side.")
                for field in ("open", "high", "low", "close"):
                    bid_value = _positive_number(bid.get(field))
                    ask_value = _positive_number(ask.get(field))
                    if bid_value is None or ask_value is None or ask_value < bid_value:
                        raise ExnessMarketDataError("Exness returned invalid or crossed bid/ask candle prices.")
            else:
                for field in ("open", "high", "low", "close"):
                    if _positive_number(candle.get(field)) is None:
                        raise ExnessMarketDataError("Exness returned invalid historical OHLC prices.")
            volume = candle.get("volume")
            try:
                volume_value = float(volume)
            except (TypeError, ValueError):
                raise ExnessMarketDataError("Exness returned invalid candle volume.") from None
            if not math.isfinite(volume_value) or volume_value < 0:
                raise ExnessMarketDataError("Exness returned invalid candle volume.")
            previous_time = stamp
            all_candles.append(candle)
            if len(all_candles) > max_total_candles:
                raise ValueError("Historical request exceeds max_total_candles.")
        cursor = chunk_end
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "price_type": price_type,
        "source": "Exness account-scoped historical candle REST endpoint",
        "candles": all_candles,
        "count": len(all_candles),
        "from": start_time.isoformat(),
        "to": end_time.isoformat(),
        "complete_request": True,
        "trade_execution": "disabled",
        "orders_placed": False,
    }

def read_live_tick(client, symbol, timeout=8.0, now=None):
    symbol = str(symbol or "").strip().upper()
    if symbol not in SUPPORTED:
        raise ValueError("Use BTCUSD, XAUUSD, EURUSD, USDJPY or GBPJPY.")
    timeout = min(max(float(timeout), 2.0), 12.0)
    access_point = _resolve_access_point(client)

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
            redirect_limit=0,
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


def read_market_snapshot(client, symbol, timeout=8.0, now=None):
    symbol = str(symbol or "").strip().upper()
    if symbol not in SUPPORTED:
        raise ValueError("Use BTCUSD, XAUUSD, EURUSD, USDJPY or GBPJPY.")
    conditions = read_instrument_conditions(client, symbol)
    try:
        tick = read_live_tick(client, symbol, timeout=timeout, now=now)
    except ExnessMarketDataError:
        # Keep independently retrieved broker contract conditions visible even
        # when the live tick stream is unavailable (for example, during a
        # market closure). A missing tick must never invalidate verified
        # contract metadata or be represented as an executable quote.
        return {
            "status": "MARKET_DATA_UNAVAILABLE",
            "symbol": symbol,
            "tick_unavailable_reason": (
                "No valid Exness account tick was received within the bounded request window."
            ),
            "broker_quote_verified": False,
            "contract_spec_verified": conditions["contract_spec_verified"],
            "instrument_conditions": conditions,
            "fees_verified": conditions["fees_verified"],
            "pnl_rule_verified": conditions["pnl_rule_verified"],
            "decision": "NO TRADE",
            "trade_execution": "disabled",
            "orders_placed": False,
            "credentials_exposed": False,
        }
    tick["instrument_conditions"] = conditions
    tick["contract_spec_verified"] = conditions["contract_spec_verified"]
    tick["fees_verified"] = conditions["fees_verified"]
    tick["pnl_rule_verified"] = conditions["pnl_rule_verified"]
    tick["decision"] = "NO TRADE"
    return tick
