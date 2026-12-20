"""Free, public cross-venue crypto OHLC history with strict provenance.

Historical bars are reference-only. A candle is emitted only when at least
two independent spot venues share its exact UTC open timestamp. This module
never accesses a broker or creates a trading decision.
"""
from __future__ import annotations

import json
import math
import statistics
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

TIMEOUT_SECONDS = 8
MIN_BARS = 60
MAX_BARS = 300
MAX_CLOSE_DISPERSION_PCT = 0.50

PAIRS = {
    "BTCUSD": {
        "binance": "BTCUSDT",
        "coinbase": "BTC-USD",
        "kraken": "XBTUSD",
        "okx": "BTC-USDT",
    },
    "ETHUSD": {
        "binance": "ETHUSDT",
        "coinbase": "ETH-USD",
        "kraken": "ETHUSD",
        "okx": "ETH-USDT",
    },
}
INTERVALS = {
    "1m": (60, "1m", 60, 1),
    "5m": (300, "5m", 300, 5),
    "15m": (900, "15m", 900, 15),
    "1h": (3600, "1h", 3600, 60),
    "4h": (14400, "4h", None, 240),
    "1d": (86400, "1d", 86400, 1440),
}
INTERVALS_BY_KRAKEN_MINUTES = {value[3]: value[0] for value in INTERVALS.values()}

HEADERS = {
    "User-Agent": "day-trader-free-history/1.0",
    "Accept": "application/json",
}


def _get_json(url):
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def _validate_rows(rows, venue, interval_seconds):
    normalized = {}
    for row in rows:
        try:
            stamp = int(row["time"])
            values = {key: float(row[key]) for key in ("open", "high", "low", "close")}
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError(venue + " returned a malformed OHLC candle.") from exc
        if stamp <= 0 or stamp % interval_seconds:
            raise ValueError(venue + " returned an invalid or misaligned candle timestamp.")
        if stamp in normalized:
            raise ValueError(venue + " returned duplicate candle timestamps.")
        if not all(math.isfinite(value) and value > 0 for value in values.values()):
            raise ValueError(venue + " returned non-finite or non-positive OHLC.")
        if values["high"] < max(values["open"], values["close"], values["low"]):
            raise ValueError(venue + " returned invalid candle high.")
        if values["low"] > min(values["open"], values["close"]):
            raise ValueError(venue + " returned invalid candle low.")
        normalized[stamp] = values
    return dict(sorted(normalized.items()))


def _fetch_binance(symbol, interval, limit):
    """Use Binance's public-data-only host first; fall back to the standard REST host."""
    pair = PAIRS[symbol]["binance"]
    params = urllib.parse.urlencode({
        "symbol": pair, "interval": interval, "limit": limit,
    })
    errors = []
    for base_url in ("https://data-api.binance.vision", "https://api.binance.com"):
        try:
            payload = _get_json(base_url + "/api/v3/klines?" + params)
            rows = []
            for item in payload:
                if not isinstance(item, list) or len(item) < 6:
                    raise ValueError("Binance returned a malformed kline.")
                rows.append({
                    "time": int(item[0]) // 1000,
                    "open": item[1], "high": item[2], "low": item[3], "close": item[4],
                })
            return _validate_rows(rows, "Binance spot", INTERVALS[interval][0])
        except Exception as exc:
            errors.append(base_url + ": " + str(exc)[:100])
    raise RuntimeError("Binance public history unavailable: " + " | ".join(errors))


def _fetch_coinbase(symbol, seconds, granularity, limit, now):
    product = PAIRS[symbol]["coinbase"]
    end = now
    start = end - timedelta(seconds=seconds * limit)
    url = "https://api.exchange.coinbase.com/products/" + product + "/candles?" + urllib.parse.urlencode({
        "granularity": granularity,
        "start": start.isoformat().replace("+00:00", "Z"),
        "end": end.isoformat().replace("+00:00", "Z"),
    })
    payload = _get_json(url)
    rows = []
    for item in payload:
        if not isinstance(item, list) or len(item) < 6:
            raise ValueError("Coinbase returned a malformed candle.")
        # Coinbase: [time, low, high, open, close, volume], newest first.
        rows.append({
            "time": int(item[0]), "open": item[3], "high": item[2],
            "low": item[1], "close": item[4],
        })
    return _validate_rows(rows, "Coinbase Exchange spot", seconds)


def _fetch_kraken(symbol, interval_minutes):
    pair = PAIRS[symbol]["kraken"]
    url = "https://api.kraken.com/0/public/OHLC?" + urllib.parse.urlencode({
        "pair": pair, "interval": interval_minutes,
    })
    payload = _get_json(url)
    if payload.get("error"):
        raise RuntimeError("Kraken: " + "; ".join(str(item) for item in payload["error"]))
    result = payload.get("result") or {}
    series = [value for key, value in result.items() if key != "last"]
    if not series:
        raise ValueError("Kraken returned no OHLC series.")
    rows = []
    for item in series[0]:
        if not isinstance(item, list) or len(item) < 7:
            raise ValueError("Kraken returned a malformed OHLC candle.")
        rows.append({
            "time": int(float(item[0])), "open": item[1], "high": item[2],
            "low": item[3], "close": item[4],
        })
    return _validate_rows(rows, "Kraken spot", INTERVALS_BY_KRAKEN_MINUTES[interval_minutes])


def _fetch_okx(symbol, interval, limit):
    """Fetch unauthenticated OKX spot candles; return normalized UTC OHLC."""
    instrument = PAIRS[symbol]["okx"]
    bar = {"1m": "1m", "5m": "5m", "15m": "15m",
           "1h": "1H", "4h": "4H", "1d": "1Dutc"}[interval]
    base_url = __import__("os").environ.get("OKX_API_BASE_URL", "https://www.okx.com").rstrip("/")
    url = base_url + "/api/v5/market/candles?" + urllib.parse.urlencode({
        "instId": instrument, "bar": bar, "limit": min(limit, 300),
    })
    payload = _get_json(url)
    if not isinstance(payload, dict) or str(payload.get("code")) != "0":
        raise RuntimeError("OKX returned an unsuccessful market-data response.")
    rows = []
    for item in payload.get("data") or []:
        if not isinstance(item, list) or len(item) < 9:
            raise ValueError("OKX returned a malformed candle.")
        # OKX fields: ts, open, high, low, close, volume..., confirm.
        # Only confirmed (closed) candles are admitted.
        if str(item[8]) != "1":
            continue
        rows.append({
            "time": int(item[0]) // 1000, "open": item[1],
            "high": item[2], "low": item[3], "close": item[4],
        })
    return _validate_rows(rows, "OKX spot", INTERVALS[interval][0])


def _aggregate_four_hour_from_hourly(symbol, limit, now):
    """Build 4h candles from four consecutive, closed, cross-venue 1h composite bars."""
    hourly = fetch_crypto_history(symbol, "1h", MAX_BARS, now)
    if hourly.get("data_quality") != "PASS":
        return {
            "symbol": symbol, "asset_class": "crypto",
            "instrument_type": "independent spot-exchange OHLC reference composite",
            "interval": "4h", "status": "degraded", "decision": "WAIT",
            "data_quality": "FAIL", "source_count": hourly.get("source_count", 0),
            "required_source_count": 2, "sources": hourly.get("sources", []),
            "source_errors": hourly.get("source_errors", []),
            "common_closed_bars": 0, "continuity_pass": False,
            "missing_interval_count": hourly.get("missing_interval_count"),
            "discarded_before_latest_contiguous_run": hourly.get("discarded_before_latest_contiguous_run", 0),
            "latest_bar_open": None, "latest_bar_age_seconds": None,
            "max_close_dispersion_pct": None,
            "close_dispersion_limit_pct": MAX_CLOSE_DISPERSION_PCT,
            "received_at": now.isoformat(),
            "timestamp_semantics": "UTC 4h interval-open time; aggregated from four closed 1h composites.",
            "candles": [],
            "limitations": ["4h history unavailable because the underlying 1h cross-venue history did not pass quality checks."],
            "analysis_only": True, "trade_execution": "disabled",
            "orders_placed": False, "exness_access": "not_used",
        }

    groups = {}
    for candle in hourly["candles"]:
        stamp = int(datetime.fromisoformat(candle["time"]).timestamp())
        bucket = stamp - (stamp % 14400)
        groups.setdefault(bucket, []).append(candle)

    candles, dispersions = [], []
    for bucket, rows in sorted(groups.items()):
        rows = sorted(rows, key=lambda row: row["time"])
        stamps = [int(datetime.fromisoformat(row["time"]).timestamp()) for row in rows]
        if stamps != [bucket + offset * 3600 for offset in range(4)]:
            continue
        source_count = min(int(row.get("source_count", 0)) for row in rows)
        if source_count < 2:
            continue
        dispersion = max(float(row.get("close_dispersion_pct", 0.0)) for row in rows)
        dispersions.append(dispersion)
        candles.append({
            "time": datetime.fromtimestamp(bucket, timezone.utc).isoformat(),
            "open": rows[0]["open"],
            "high": max(row["high"] for row in rows),
            "low": min(row["low"] for row in rows),
            "close": rows[-1]["close"],
            "source_count": source_count,
            "source_venues": sorted(set.intersection(*[
                set(row.get("source_venues", [])) for row in rows
            ])),
            "close_dispersion_pct": round(dispersion, 6),
        })

    if len(candles) > limit:
        candles = candles[-limit:]
        dispersions = dispersions[-limit:]
    seconds = 14400
    latest_open = datetime.fromisoformat(candles[-1]["time"]) if candles else None
    latest_age = (now - (latest_open + timedelta(seconds=seconds))).total_seconds() if latest_open else None
    gap_count = sum(
        1 for index in range(1, len(candles))
        if (datetime.fromisoformat(candles[index]["time"]) -
            datetime.fromisoformat(candles[index - 1]["time"])).total_seconds() != seconds
    )
    continuity_pass = bool(candles) and gap_count == 0
    dispersion_pass = bool(dispersions) and max(dispersions) <= MAX_CLOSE_DISPERSION_PCT
    freshness_pass = latest_age is not None and 0 <= latest_age <= seconds * 3
    source_count = hourly.get("source_count", 0)
    quality_pass = (
        source_count >= 2 and len(candles) >= MIN_BARS
        and continuity_pass and dispersion_pass and freshness_pass
    )
    return {
        "symbol": symbol, "asset_class": "crypto",
        "instrument_type": "independent spot-exchange OHLC reference composite",
        "interval": "4h", "status": "ok" if quality_pass else "degraded",
        "decision": "REFERENCE_ONLY" if quality_pass else "WAIT",
        "data_quality": "PASS" if quality_pass else "FAIL",
        "source_count": source_count, "required_source_count": 2,
        "sources": hourly.get("sources", []),
        "source_errors": hourly.get("source_errors", []),
        "common_closed_bars": len(candles),
        "continuity_pass": continuity_pass, "missing_interval_count": gap_count,
        "discarded_before_latest_contiguous_run": hourly.get("discarded_before_latest_contiguous_run", 0),
        "underlying_hourly_missing_interval_count": hourly.get("missing_interval_count", 0),
        "latest_bar_open": candles[-1]["time"] if candles else None,
        "latest_bar_age_seconds": round(latest_age, 3) if latest_age is not None else None,
        "max_close_dispersion_pct": round(max(dispersions), 6) if dispersions else None,
        "close_dispersion_limit_pct": MAX_CLOSE_DISPERSION_PCT,
        "received_at": now.isoformat(),
        "timestamp_semantics": "UTC 4h interval-open time; aggregated from four consecutive closed 1h composites.",
        "candles": candles,
        "limitations": [
            "Each 4h OHLC bar is aggregated from four consecutive, closed, cross-venue 1h composite bars.",
            "At least two independent venues are required for every constituent hourly bar.",
            "Public spot references are not Exness CFD or executable prices.",
            "USDT/USD basis, spread, fees, financing and slippage are not modelled.",
        ],
        "analysis_only": True, "trade_execution": "disabled",
        "orders_placed": False, "exness_access": "not_used",
    }


def fetch_crypto_history(symbol, interval="15m", limit=200, now=None):
    """Fetch aligned closed bars from >=2 spot venues; always reference-only."""
    symbol = str(symbol or "").strip().upper()
    interval = str(interval or "").strip()
    if symbol not in PAIRS:
        raise ValueError("Free historical coverage currently supports BTCUSD and ETHUSD.")
    if interval not in INTERVALS:
        raise ValueError("Supported intervals: " + ", ".join(INTERVALS) + ".")
    if isinstance(limit, bool) or not isinstance(limit, int) or not MIN_BARS <= limit <= MAX_BARS:
        raise ValueError("limit must be an integer from %d to %d." % (MIN_BARS, MAX_BARS))
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware.")
    now = now.astimezone(timezone.utc)
    seconds, binance_interval, coinbase_granularity, kraken_interval = INTERVALS[interval]
    observations, errors = {}, []
    fetchers = [
        ("binance", lambda: _fetch_binance(symbol, binance_interval, limit)),
        ("kraken", lambda: _fetch_kraken(symbol, kraken_interval)),
    ]
    fetchers.append(("okx", lambda: _fetch_okx(symbol, interval, limit)))
    if coinbase_granularity is not None:
        fetchers.append(("coinbase", lambda: _fetch_coinbase(
            symbol, seconds, coinbase_granularity, limit, now)))
    else:
        errors.append({
            "venue": "coinbase", "status": "unsupported_interval",
            "error": "Coinbase Exchange does not publish native 4h candles.",
        })
    for venue, fetch in fetchers:
        try:
            data = fetch()
            if not data:
                errors.append({"venue": venue, "status": "no_data", "error": "Venue returned no usable OHLC bars."})
                continue
            observations[venue] = data
        except Exception as exc:
            errors.append({"venue": venue, "status": "unavailable", "error": str(exc)[:180]})

    # Select the largest independent venue group with >=MIN_BARS of exact,
    # closed timestamps whose closes agree within the dispersion limit. A single
    # divergent venue must not poison two agreeing independent sources.
    import itertools
    selected_venues = ()
    common_times = set()
    best_qualified_bars = 0
    venue_names = sorted(observations)
    candidates = []
    for group_size in range(len(venue_names), 1, -1):
        for group in itertools.combinations(venue_names, group_size):
            overlap = set.intersection(*(set(observations[name]) for name in group))
            closed_overlap = sorted(stamp for stamp in overlap if stamp + seconds <= now.timestamp())
            qualified = set()
            dispersions_for_group = []
            for stamp in closed_overlap:
                closes = [observations[name][stamp]["close"] for name in group]
                median_close = statistics.median(closes)
                dispersion = (max(closes) - min(closes)) / median_close * 100.0
                if dispersion <= MAX_CLOSE_DISPERSION_PCT:
                    qualified.add(stamp)
                    dispersions_for_group.append(dispersion)
            median_dispersion = statistics.median(dispersions_for_group) if dispersions_for_group else float("inf")
            candidates.append((len(qualified), len(group), -median_dispersion, group, qualified))
    if candidates:
        best = max(candidates, key=lambda item: (item[0], item[1], item[2]))
        best_qualified_bars = best[0]
        if best_qualified_bars >= MIN_BARS:
            _, _, _, selected_venues, common_times = best
    if not selected_venues:
        errors.append({
            "venue": "cross_venue_consensus",
            "status": "quality_gate_failed",
            "error": "No group of at least two independent venues produced %d closed bars with <=%.2f%% close dispersion; best qualifying count was %d." % (
                MIN_BARS, MAX_CLOSE_DISPERSION_PCT, best_qualified_bars
            ),
        })
    selected_observations = {venue: observations[venue] for venue in selected_venues}
    candles, dispersions = [], []
    for stamp in sorted(common_times):
        # Exclude an interval that has not fully closed on the UTC clock.
        if stamp + seconds > now.timestamp():
            continue
        values = {venue: data[stamp] for venue, data in selected_observations.items()}
        closes = [bar["close"] for bar in values.values()]
        median_close = statistics.median(closes)
        dispersion = ((max(closes) - min(closes)) / median_close * 100.0)
        dispersions.append(dispersion)
        candles.append({
            "time": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
            "open": round(statistics.median(bar["open"] for bar in values.values()), 10),
            "high": round(max(bar["high"] for bar in values.values()), 10),
            "low": round(min(bar["low"] for bar in values.values()), 10),
            "close": round(median_close, 10),
            "source_count": len(values),
            "source_venues": sorted(values),
            "close_dispersion_pct": round(dispersion, 6),
        })
    if len(candles) > limit:
        candles = candles[-limit:]
        dispersions = dispersions[-limit:]
    latest_open = datetime.fromisoformat(candles[-1]["time"]) if candles else None
    latest_age = (now - (latest_open + timedelta(seconds=seconds))).total_seconds() if latest_open else None
    source_count = len(selected_observations)
    # Crypto trades continuously. Keep only the newest uninterrupted run:
    # older gaps must never be bridged, but one stale gap far back in the bounded
    # lookback should not invalidate a newer, fully continuous analysis window.
    gap_indices = [
        index for index in range(1, len(candles))
        if (datetime.fromisoformat(candles[index]["time"]) -
            datetime.fromisoformat(candles[index - 1]["time"])).total_seconds() != seconds
    ]
    gap_count = len(gap_indices)
    discarded_before_latest_contiguous_run = gap_indices[-1] if gap_indices else 0
    if gap_indices:
        candles = candles[discarded_before_latest_contiguous_run:]
        dispersions = dispersions[discarded_before_latest_contiguous_run:]
    continuity_pass = bool(candles) and all(
        (datetime.fromisoformat(candles[index]["time"]) -
         datetime.fromisoformat(candles[index - 1]["time"])).total_seconds() == seconds
        for index in range(1, len(candles))
    )
    dispersion_pass = bool(dispersions) and max(dispersions) <= MAX_CLOSE_DISPERSION_PCT
    freshness_pass = latest_age is not None and 0 <= latest_age <= seconds * 3
    quality_pass = (
        source_count >= 2 and len(candles) >= MIN_BARS
        and continuity_pass and dispersion_pass and freshness_pass
    )
    result = {
        "symbol": symbol,
        "asset_class": "crypto",
        "instrument_type": "independent spot-exchange OHLC reference composite",
        "interval": interval,
        "status": "ok" if quality_pass else "degraded",
        "decision": "REFERENCE_ONLY" if quality_pass else "WAIT",
        "data_quality": "PASS" if quality_pass else "FAIL",
        "source_count": source_count,
        "required_source_count": 2,
        "sources": [
            {"venue": venue, "provider_symbol": PAIRS[symbol][venue],
             "status": "ok", "bars_received": len(data)}
            for venue, data in selected_observations.items()
        ],
        "available_source_count": len(observations),
        "selected_source_venues": list(selected_venues),
        "source_errors": errors,
        "common_closed_bars": len(candles),
        "continuity_pass": continuity_pass,
        "missing_interval_count": gap_count,
        "discarded_before_latest_contiguous_run": discarded_before_latest_contiguous_run,
        "latest_bar_open": candles[-1]["time"] if candles else None,
        "latest_bar_age_seconds": round(latest_age, 3) if latest_age is not None else None,
        "max_close_dispersion_pct": round(max(dispersions), 6) if dispersions else None,
        "close_dispersion_limit_pct": MAX_CLOSE_DISPERSION_PCT,
        "received_at": now.isoformat(),
        "timestamp_semantics": "Candle time is UTC interval-open time; forming bars are excluded.",
        "candles": candles,
        "limitations": [
            "Composite OHLC is a public spot reference, not an Exness CFD or executable quote.",
            "Binance uses USDT-quoted spot pairs; a USDT/USD basis can differ from a true USD quote.",
            "Venue highs/lows are combined conservatively; volume is omitted because venue units differ.",
            "At least two independent venues must agree within 0.50% on at least 60 consecutive closed bars; divergent venues are excluded rather than averaged into the reference.",
            "Historical reference bars do not verify spread, fees, slippage, financing or contract specifications.",
        ],
        "analysis_only": True,
        "trade_execution": "disabled",
        "orders_placed": False,
        "exness_access": "not_used",
    }

    # Native 4h endpoints can temporarily diverge in availability. If they do,
    # use only four consecutive, already-closed 1h composites that independently
    # passed the same multi-venue quality gate. Never relax source or continuity
    # requirements to manufacture a 4h candle.
    if interval == "4h" and result["data_quality"] != "PASS":
        fallback = _aggregate_four_hour_from_hourly(symbol, limit, now)
        if fallback.get("data_quality") == "PASS":
            fallback["fallback_method"] = "four_consecutive_closed_cross_venue_1h_bars"
            fallback["native_4h_fallback"] = {
                "data_quality": result["data_quality"],
                "source_count": result["source_count"],
                "source_errors": result["source_errors"],
            }
            fallback["source_errors"] = [
                *fallback.get("source_errors", []),
                {
                    "venue": "native_4h",
                    "status": "fallback_used",
                    "error": "Native 4h history failed quality checks; validated hourly composites were used.",
                },
            ]
            fallback["limitations"].append(
                "Native 4h history failed its quality gate; 4h bars were rebuilt from four consecutive closed 1h cross-venue composites."
            )
            return fallback
        result["hourly_fallback_data_quality"] = fallback.get("data_quality", "FAIL")
        result["hourly_fallback_source_errors"] = fallback.get("source_errors", [])
    return result
