"""Research-only SMC/ICT confluence scanner. Never authorizes execution."""
from datetime import datetime, timedelta, timezone
import math

from railway_app.analysis import fetch_candles
from railway_app.mtf_analysis import TIMEFRAMES, _load_timeframe_candles, _parse_time


def _closed_bars(candles, interval_seconds, now, require_continuity=False):
    if not isinstance(candles, list):
        raise ValueError("Candle feed is not a list.")
    out = []
    for row in candles:
        stamp = _parse_time(row["time"])
        if stamp + timedelta(seconds=interval_seconds) > now:
            continue
        bar = {key: float(row[key]) for key in ("open", "high", "low", "close")}
        if not all(math.isfinite(v) and v > 0 for v in bar.values()):
            raise ValueError("Invalid OHLC values.")
        if bar["high"] < max(bar["open"], bar["close"], bar["low"]) or bar["low"] > min(bar["open"], bar["close"]):
            raise ValueError("Invalid OHLC candle.")
        bar["time"] = stamp.isoformat()
        out.append(bar)
    out.sort(key=lambda x: x["time"])
    if len(out) < 60:
        raise ValueError("At least 60 confirmed closed candles are required.")
    stamps = [_parse_time(row["time"]) for row in out]
    if any(stamps[i] <= stamps[i-1] for i in range(1, len(stamps))):
        raise ValueError("Candle timestamps are duplicated or unordered.")
    age = (now.astimezone(timezone.utc) - (stamps[-1] + timedelta(seconds=interval_seconds))).total_seconds()
    if age < -60 or age > interval_seconds + 60:
        raise ValueError("Latest closed candle is stale.")
    if require_continuity and any(
        (stamps[i] - stamps[i-1]).total_seconds() != interval_seconds
        for i in range(1, len(stamps))
    ):
        raise ValueError("Crypto candles contain missing or irregular intervals.")
    return out


def _swings(bars, left=2, right=2, lookback=80):
    highs, lows = [], []
    start = max(left, len(bars) - lookback)
    end = len(bars) - right
    for i in range(start, end):
        window = bars[i-left:i+right+1]
        if bars[i]["high"] == max(x["high"] for x in window):
            highs.append({"index": i, "price": bars[i]["high"]})
        if bars[i]["low"] == min(x["low"] for x in window):
            lows.append({"index": i, "price": bars[i]["low"]})
    return highs, lows


def analyze_smc_ict_timeframe(bars):
    """Describe confirmed structure using only completed bars."""
    if len(bars) < 60:
        raise ValueError("At least 60 closed bars are required.")
    highs, lows = _swings(bars)
    last = bars[-1]
    prior_highs = [x for x in highs if x["index"] < len(bars)-1]
    prior_lows = [x for x in lows if x["index"] < len(bars)-1]
    swing_high = prior_highs[-1] if prior_highs else None
    swing_low = prior_lows[-1] if prior_lows else None

    bos = "NONE"
    if swing_high and last["close"] > swing_high["price"]:
        bos = "BULLISH_BOS"
    elif swing_low and last["close"] < swing_low["price"]:
        bos = "BEARISH_BOS"

    sweep = "NONE"
    if swing_low and last["low"] < swing_low["price"] and last["close"] > swing_low["price"]:
        sweep = "BULLISH_LIQUIDITY_SWEEP"
    elif swing_high and last["high"] > swing_high["price"] and last["close"] < swing_high["price"]:
        sweep = "BEARISH_LIQUIDITY_SWEEP"

    fvg = None
    # Three-candle imbalance; the middle and final candles are confirmed.
    for i in range(len(bars)-1, max(1, len(bars)-21), -1):
        a, c = bars[i-2], bars[i]
        if a["high"] < c["low"]:
            fvg = {"direction": "BULLISH", "lower": a["high"], "upper": c["low"], "bar_index": i}
            break
        if a["low"] > c["high"]:
            fvg = {"direction": "BEARISH", "lower": c["high"], "upper": a["low"], "bar_index": i}
            break

    ob = None
    if bos != "NONE":
        for i in range(len(bars)-2, max(-1, len(bars)-13), -1):
            b = bars[i]
            opposite = (bos == "BULLISH_BOS" and b["close"] < b["open"]) or (bos == "BEARISH_BOS" and b["close"] > b["open"])
            if opposite:
                ob = {"direction": "BULLISH" if bos == "BULLISH_BOS" else "BEARISH",
                      "low": b["low"], "high": b["high"], "bar_index": i}
                break

    ote = None
    if swing_high and swing_low and swing_high["price"] > swing_low["price"]:
        lo, hi = swing_low["price"], swing_high["price"]
        span = hi - lo
        # Both directional retracement zones are returned as context, not a trigger.
        ote = {
            "bullish": {"lower": round(hi - span * 0.79, 8), "upper": round(hi - span * 0.62, 8)},
            "bearish": {"lower": round(lo + span * 0.62, 8), "upper": round(lo + span * 0.79, 8)},
        }

    return {
        "last_close": last["close"],
        "as_of": last["time"],
        "swing_high": swing_high["price"] if swing_high else None,
        "swing_low": swing_low["price"] if swing_low else None,
        "break_of_structure": bos,
        "liquidity_sweep": sweep,
        "fair_value_gap": fvg,
        "order_block": ob,
        "ote_zone": ote,
        "confirmed_closed_bars": len(bars),
    }


def run_smc_ict_research(symbol, now=None, candle_loader=None):
    """Read-only 4h/1h/15m/5m SMC/ICT research; every final decision remains WAIT."""
    symbol = str(symbol or "").strip().upper()
    supported_symbols = {
        "BTCUSD", "ETHUSD", "XAUUSD", "XAUUSDT", "EURUSD", "USDJPY",
        "GBPUSD", "GBPJPY", "WTI", "BRENT", "NATGAS", "HEATINGOIL",
        "GASOLINE", "SPX", "NDX", "DJI", "RUT", "DXY",
    }
    if symbol not in supported_symbols:
        raise ValueError("Unsupported symbol. Use a market from the AB ALVI BOT watchlist.")
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Analysis clock must be timezone-aware.")
    loader = candle_loader or fetch_candles
    reports, providers = {}, {}
    for timeframe, seconds in TIMEFRAMES:
        candles, provider = _load_timeframe_candles(symbol, timeframe, loader)
        closed = _closed_bars(candles, seconds, now, require_continuity=symbol in ("BTCUSD", "ETHUSD"))
        reports[timeframe] = analyze_smc_ict_timeframe(closed)
        providers[timeframe] = provider

    h1, h4, m15, m5 = (reports[k] for k in ("1h", "4h", "15m", "5m"))
    def direction(report):
        if report["break_of_structure"] != "NONE":
            return "BULLISH" if "BULLISH" in report["break_of_structure"] else "BEARISH"
        if report["liquidity_sweep"] != "NONE":
            return "BULLISH" if "BULLISH" in report["liquidity_sweep"] else "BEARISH"
        return "NONE"
    d1, d4, d15, d5 = map(direction, (h1, h4, m15, m5))
    checks = {
        "one_hour_structure": d1,
        "four_hour_context": d4,
        "fifteen_minute_setup": d15,
        "five_minute_confirmation": d5,
    }
    aligned = d1 in ("BULLISH", "BEARISH") and d4 in ("NONE", d1) and d15 == d1 and d5 == d1
    direction_label = d1 if d1 in ("BULLISH", "BEARISH") else "NONE"
    return {
        "status": "RESEARCH_CANDIDATE" if aligned else "WAIT",
        "symbol": symbol,
        "as_of": now.astimezone(timezone.utc).isoformat(),
        "candidate_direction": direction_label,
        "timeframe_structure": reports,
        "timeframe_checks": checks,
        "confluence": {
            "higher_timeframe_not_opposing": d1 in ("BULLISH", "BEARISH") and d4 in ("NONE", d1),
            "15m_setup_matches_1h": d15 == d1 and d1 != "NONE",
            "5m_confirmation_matches_1h": d5 == d1 and d1 != "NONE",
            "all_structure_gates_pass": bool(aligned),
        },
        "providers": providers,
        "decision": "WAIT",
        "execution": "DISABLED",
        "orders_placed": False,
        "warning": "SMC/ICT structures are heuristic research observations, not validated signals. BOS/sweeps/FVG/order blocks/OTE can be ambiguous and repaint until bars close. Public reference candles are not broker quotes. Manual review only.",
    }
