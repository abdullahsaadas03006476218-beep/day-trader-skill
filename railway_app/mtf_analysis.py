"""Fail-closed multi-timeframe market structure analysis; no order execution."""
from datetime import datetime, timedelta, timezone
import math
from railway_app.analysis import fetch_candles
from railway_app.risk_gate import broker_readiness_gate, configured_risk_cap_usd

TIMEFRAMES = (("4h", 4 * 60 * 60), ("1h", 60 * 60),
              ("15m", 15 * 60), ("5m", 5 * 60))


def _ema(values, period):
    alpha = 2.0 / (period + 1)
    value = values[0]
    for item in values[1:]:
        value = alpha * item + (1 - alpha) * value
    return value



def _wilder_adx(highs, lows, closes, period=14):
    """Wilder ADX and directional indicators from closed OHLC candles."""
    if len(closes) < period * 2 + 1:
        return None, None, None
    tr, plus_dm, minus_dm = [], [], []
    for i in range(1, len(closes)):
        up = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        tr.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
    smooth_tr = sum(tr[:period])
    smooth_plus = sum(plus_dm[:period])
    smooth_minus = sum(minus_dm[:period])
    dx_values = []
    for i in range(period, len(tr)):
        smooth_tr = smooth_tr - smooth_tr / period + tr[i]
        smooth_plus = smooth_plus - smooth_plus / period + plus_dm[i]
        smooth_minus = smooth_minus - smooth_minus / period + minus_dm[i]
        if smooth_tr <= 0:
            dx_values.append(0.0)
            continue
        plus_di = 100.0 * smooth_plus / smooth_tr
        minus_di = 100.0 * smooth_minus / smooth_tr
        denom = plus_di + minus_di
        dx_values.append(100.0 * abs(plus_di - minus_di) / denom if denom else 0.0)
    if len(dx_values) < period:
        return None, None, None
    adx = sum(dx_values[:period]) / period
    for value in dx_values[period:]:
        adx = ((period - 1) * adx + value) / period
    return round(adx, 2), round(plus_di, 2), round(minus_di, 2)


def _parse_time(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Candle timestamps must include an explicit timezone.")
    return parsed.astimezone(timezone.utc)


def _timeframe_snapshot(candles, interval_seconds, now, require_continuity=False):
    if not isinstance(candles, list) or len(candles) < 60:
        raise ValueError("At least 60 candles are required per timeframe.")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Analysis clock must include an explicit timezone.")
    now = now.astimezone(timezone.utc)

    # Provider APIs commonly include the currently-forming bar, but some
    # return only completed bars. Determine closure from each bar's own
    # open-time + interval instead of blindly discarding the final row.
    closed, stamps = [], []
    for candle in candles:
        try:
            stamp = _parse_time(candle["time"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Every candle needs a timezone-aware timestamp.") from exc
        if stamp > now + timedelta(seconds=60):
            raise ValueError("Candle timestamp is future-dated: " + stamp.isoformat())
        if stamp + timedelta(seconds=interval_seconds) <= now:
            closed.append(candle)
            stamps.append(stamp)
    if len(closed) < 55:
        raise ValueError("Insufficient closed candle history after excluding unfinished bars.")
    opens, closes, highs, lows = [], [], [], []
    for candle in closed:
        try:
            o, h, l, c = (float(candle[key]) for key in ("open", "high", "low", "close"))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Every closed candle needs valid OHLC values.") from exc
        if not all(math.isfinite(value) and value > 0 for value in (o, h, l, c)):
            raise ValueError("Candle OHLC prices must be finite and positive.")
        if h < max(o, c, l) or l > min(o, c):
            raise ValueError("Invalid OHLC candle.")
        opens.append(o)
        highs.append(h)
        lows.append(l)
        closes.append(c)
    if any(stamps[i] <= stamps[i - 1] for i in range(1, len(stamps))):
        raise ValueError("Candle timestamps must be strictly chronological.")
    if require_continuity and any(
        (stamps[i] - stamps[i - 1]).total_seconds() != interval_seconds
        for i in range(1, len(stamps))
    ):
        raise ValueError("Continuous crypto timeframe contains missing or irregular candle intervals.")
    stamp = stamps[-1]
    bar_close_time = stamp + timedelta(seconds=interval_seconds)
    age = (now - bar_close_time).total_seconds()
    # A closed candle should be no older than one full timeframe plus a
    # small transport/clock-skew allowance. The previous 3x window could let
    # several missing bars pass as current market context.
    max_closed_bar_age = interval_seconds + 60
    if age < -60 or age > max_closed_bar_age:
        raise ValueError(
            "Latest closed candle is stale: latest_open=" + stamp.isoformat()
            + ", latest_close=" + bar_close_time.isoformat()
            + ", age_seconds=" + str(round(age))
            + ", max_age_seconds=" + str(max_closed_bar_age)
        )
    last_close = closes[-1]
    ema20 = _ema(closes[-20:], 20)
    ema50 = _ema(closes[-50:], 50)
    changes = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(v, 0.0) for v in changes[-14:]]
    losses = [max(-v, 0.0) for v in changes[-14:]]
    avg_gain, avg_loss = sum(gains) / 14, sum(losses) / 14
    rsi = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
    tr = []
    for i in range(len(closed) - 14, len(closed)):
        previous = closes[i - 1]
        tr.append(max(highs[i] - lows[i], abs(highs[i] - previous),
                      abs(lows[i] - previous)))
    atr = sum(tr) / len(tr)
    adx, plus_di, minus_di = _wilder_adx(highs, lows, closes)
    if last_close > ema20 > ema50 and rsi >= 52:
        bias = "bullish"
    elif last_close < ema20 < ema50 and rsi <= 48:
        bias = "bearish"
    else:
        bias = "neutral"
    recent_high = max(highs[-20:])
    recent_low = min(lows[-20:])
    return {
        "bias": bias, "as_of": bar_close_time.isoformat(),
        "bar_open_time": stamp.isoformat(), "age_seconds": round(age),
        "close": round(last_close, 5), "ema20": round(ema20, 5),
        "ema50": round(ema50, 5), "rsi14": round(rsi, 2),
        "adx14": adx, "plus_di14": plus_di, "minus_di14": minus_di,
        "atr14": round(atr, 5), "range_high_20": round(recent_high, 5),
        "range_low_20": round(recent_low, 5), "closed_candles": len(closed)
    }


def _load_timeframe_candles(symbol, interval, loader):
    """Use broker loaders verbatim; only public Yahoo gold needs local H4 aggregation."""
    if getattr(loader, "exness_account_scoped", False):
        return loader(symbol, interval)
    if symbol in ("BTCUSD", "ETHUSD") or interval != "4h":
        return loader(symbol, interval)
    hourly, provider = loader(symbol, "1h")
    buckets = {}
    for candle in hourly:
        stamp = _parse_time(candle["time"])
        epoch = int(stamp.timestamp())
        bucket = epoch - (epoch % (4 * 60 * 60))
        buckets.setdefault(bucket, []).append(candle)
    aggregated = []
    for bucket in sorted(buckets):
        rows = sorted(buckets[bucket], key=lambda item: _parse_time(item["time"]))
        stamps = [_parse_time(item["time"]) for item in rows]
        if len(rows) != 4 or any((stamps[i] - stamps[i-1]).total_seconds() != 3600
                                 for i in range(1, 4)):
            continue
        aggregated.append({
            "time": datetime.fromtimestamp(bucket, timezone.utc).isoformat(),
            "open": float(rows[0]["open"]),
            "high": max(float(item["high"]) for item in rows),
            "low": min(float(item["low"]) for item in rows),
            "close": float(rows[-1]["close"]),
            "volume": sum(float(item.get("volume", 0) or 0) for item in rows)
        })
    if len(aggregated) < 60:
        raise ValueError("Insufficient complete aggregated 4h gold candles.")
    return aggregated, provider + " (hourly candles aggregated into UTC 4h bars)"


def multi_timeframe_analysis(symbol="BTCUSD", candle_loader=None, now=None):
    """Build 4h/1h/15m/5m context and always fail closed on missing evidence."""
    symbol = str(symbol or "").strip().upper()
    supported_symbols = (
        "BTCUSD", "ETHUSD", "XAUUSD", "XAUUSDT", "EURUSD", "USDJPY",
        "GBPUSD", "GBPJPY", "WTI", "BRENT", "NATGAS", "HEATINGOIL",
        "GASOLINE", "SPX", "NDX", "DJI", "RUT", "DXY",
    )
    if symbol not in supported_symbols:
        raise ValueError("Unsupported symbol. Supported research references: " + ", ".join(supported_symbols) + ".")
    loader = candle_loader or fetch_candles
    now = now or datetime.now(timezone.utc)
    frames, providers, errors = {}, {}, {}
    for interval, seconds in TIMEFRAMES:
        try:
            candles, provider = _load_timeframe_candles(symbol, interval, loader)
            providers[interval] = provider
            frames[interval] = _timeframe_snapshot(
                candles, seconds, now,
                require_continuity=symbol in ("BTCUSD", "ETHUSD")
            )
        except Exception as exc:
            errors[interval] = str(exc)[:180]
    biases = [frames[key]["bias"] for key, _ in TIMEFRAMES if key in frames]
    all_frames = len(frames) == len(TIMEFRAMES)
    # Hierarchical qualification: 1h establishes direction; 4h may confirm
    # or remain neutral, but must never oppose it. 15m validates the setup
    # and 5m times the entry. Missing/stale frames still fail closed.
    direction = frames["1h"]["bias"] if all_frames else "neutral"
    directional = direction in ("bullish", "bearish")
    higher_timeframe_ok = (
        directional and frames["4h"]["bias"] in (direction, "neutral")
    )
    setup_confirmed = (
        higher_timeframe_ok and frames["15m"]["bias"] == direction
    )
    entry_confirmed = setup_confirmed and frames["5m"]["bias"] == direction
    aligned = bool(entry_confirmed)
    setup = "watch_only" if aligned else "none"
    reasons = []
    if errors:
        reasons.append("One or more timeframe feeds failed or returned stale/incomplete data.")
    if not all_frames:
        reasons.append("All four timeframes are required before setup evaluation.")
    elif not aligned:
        reasons.append("Hierarchical filters failed: 1h direction, non-opposing 4h context, 15m setup and 5m entry confirmation are required.")
    risk_gate = broker_readiness_gate(symbol)
    reasons.append("This analysis stage does not itself verify a live quote or contract; the signal-quality route performs those checks separately.")
    exness_source = all(str(providers.get(key, "")).startswith("Exness account-scoped")
                         for key, _ in TIMEFRAMES) and all_frames
    return {
        "symbol": symbol,
        "candle_source": "EXNESS_ACCOUNT_SCOPED" if exness_source else "PUBLIC_REFERENCE",
        "as_of": now.astimezone(timezone.utc).isoformat(),
        "timeframes": frames,
        "providers": providers,
        "timeframe_errors": errors,
        "alignment": {"complete": all_frames, "direction": direction,
                      "all_four_aligned": bool(aligned), "observed_biases": biases,
                      "direction_source": "1h", "higher_timeframe_ok": bool(higher_timeframe_ok),
                      "setup_confirmed_15m": bool(setup_confirmed),
                      "entry_confirmed_5m": bool(entry_confirmed)},
        "setup": setup,
        "decision": "NO TRADE" if not aligned or risk_gate["status"] != "PASS FOR MANUAL REVIEW" else "WAIT",
        "reasons": reasons,
        "risk_gate": risk_gate,
        "risk_policy": {"max_planned_loss_usd": configured_risk_cap_usd(),
                        "hard_ceiling_usd": 0.50, "manual_only": True,
                        "orders_placed": False, "risk_sizing_permitted": False},
        "execution": "read_only_analysis_no_orders",
        "warning": ("Exness bid/ask candles are converted to midpoint indicators; live quote and contract checks remain separate." if exness_source else "Public candles are reference data, not verified Exness bid/ask execution quotes.") + " This endpoint never creates an entry, stop, target, lot size or broker order."
    }
