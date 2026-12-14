"""Unified analysis-only report joining core markets and discovery scans.

The module keeps incomparable asset classes in separate ranking lanes. It
never upgrades scanner matches into trade signals or infers executable prices.
"""
from datetime import datetime, timezone

CORE_MARKETS = ("XAUUSDT", "XAUUSD", "BTCUSD", "EURUSD", "GBPUSD", "USDJPY")
EXTENDED_PUBLIC_MARKETS = ("ETHUSD", "GBPJPY")
SKILLS = (
    "trader-scanner", "trader-news", "trader-entry", "trader-exit",
    "trader-timemachine", "trader-risk", "trader-budget", "trader-broker",
    "trader-alerts", "trader-analyst", "trader-pelosi",
)

def _market_row(symbol, result):
    result = result if isinstance(result, dict) else {}
    quality = str(result.get("quality_status", "UNAVAILABLE"))
    direction = str(result.get("candidate_direction") or "").upper()
    levels = result.get("reference_levels") if isinstance(result.get("reference_levels"), dict) else None
    valid_candidate = direction in ("BUY", "SELL") and quality == "BROKER_VERIFICATION_REQUIRED" and bool(levels)
    return {
        "symbol": symbol,
        "asset_group": "core_markets" if symbol in CORE_MARKETS else "extended_public_markets",
        "status": "RESEARCH_WATCH" if valid_candidate else "WAIT",
        "signal": "WAIT",
        "candidate_direction": direction if valid_candidate else None,
        "quality_status": quality,
        "evidence_points": result.get("evidence_score"),
        "as_of": result.get("as_of"),
        "reference_levels": levels,
        "timeframe_errors": result.get("timeframe_errors") or {},
        "providers": result.get("providers") or {},
        "reasons": result.get("reasons") or [],
        "execution": "DISABLED",
        "broker_access": "NOT_ACCESSED_BY_DESIGN",
    }


def _equity_matches(watchlist):
    watchlist = watchlist if isinstance(watchlist, dict) else {}
    hits = watchlist.get("hits") if isinstance(watchlist.get("hits"), list) else []
    matches = []
    for hit in hits:
        if not isinstance(hit, dict) or not hit.get("symbol"):
            continue
        matches.append({
            "symbol": str(hit["symbol"]).upper(),
            "status": "SCANNER_MATCH",
            "signal": "WAIT",
            "setup": hit.get("setup") or hit.get("setups") or hit.get("pattern"),
            "price": hit.get("price"),
            "volume": hit.get("volume"),
            "matched_at": watchlist.get("as_of"),
            "source": "trader-scanner Yahoo public chart scan",
            "note": "A chart-rule match only; not a directional trade recommendation.",
            "execution": "DISABLED",
        })
    return {
        "mode": watchlist.get("mode"),
        "as_of": watchlist.get("as_of"),
        "universe": watchlist.get("universe"),
        "scanned": watchlist.get("scanned"),
        "failed": watchlist.get("failed"),
        "hit_count": len(matches),
        "matches": matches,
        "coverage_note": "The scheduled scanner is bounded (daily --limit 300; intraday --limit 60 and --max-confirm 8); this is not a claim that every US listing was scanned on each run.",
    }


def build_unified_market_scan(core_results, equity_watchlist=None, skill_runs=None, as_of=None):
    """Build one auditable cross-market report from independent scan outputs."""
    as_of = as_of or datetime.now(timezone.utc).isoformat()
    supplied = {}
    for item in core_results or []:
        if isinstance(item, dict) and item.get("symbol"):
            supplied[str(item["symbol"]).upper()] = item

    core = [_market_row(symbol, supplied.get(symbol, {
        "quality_status": "NOT_SCANNED",
        "reasons": ["No fresh result was supplied for this scan cycle."],
    })) for symbol in CORE_MARKETS]
    extended = [_market_row(symbol, supplied.get(symbol, {
        "quality_status": "NOT_SCANNED",
        "reasons": ["Extended public market not refreshed in this scan cycle."],
    })) for symbol in EXTENDED_PUBLIC_MARKETS]

    # Sort only within the same market lane; evidence points are not probabilities.
    core.sort(key=lambda row: (
        row["status"] != "RESEARCH_WATCH",
        -(float(row["evidence_points"]) if isinstance(row["evidence_points"], (int, float)) else -1),
        row["symbol"],
    ))
    extended.sort(key=lambda row: (
        row["status"] != "RESEARCH_WATCH",
        -(float(row["evidence_points"]) if isinstance(row["evidence_points"], (int, float)) else -1),
        row["symbol"],
    ))

    runs = {}
    for item in skill_runs or []:
        if isinstance(item, dict) and item.get("skill"):
            runs[str(item["skill"])] = {
                "status": item.get("status", "unknown"),
                "finished_at": item.get("finished_at"),
            }
    skill_status = {name: runs.get(name, {"status": "not_run_in_this_cycle"}) for name in SKILLS}

    return {
        "as_of": as_of,
        "report_type": "UNIFIED_CROSS_MARKET_RESEARCH",
        "market_lanes": {
            "core_markets": core,
            "extended_public_markets": extended,
            "us_equity_scanner": _equity_matches(equity_watchlist),
        },
        "coverage": {
            "active_core_public_analysis": list(CORE_MARKETS),
            "additional_public_analysis": ["ETHUSD", "GBPJPY"],
            "us_equity_discovery": "trader-scanner; bounded daily and intraday scans",
            "not_currently_scanned_without_verified_free_intraday_adapter": [
                "broad non-gold commodities and energy", "ETFs", "indices",
                "listed futures", "options", "rates and bonds",
            ],
            "provider_policy": "No paid subscriptions or credentials are enabled by this report. Unavailable feeds remain unavailable; no synthetic prices or inferred candles.",
        },
        "skill_chain": skill_status,
        "kronos": {
            "status": "DESIGN_ONLY_NOT_ACTIVE",
            "role": "informational forecasting input after independent validation",
            "signal_authority": False,
        },
        "ranking_policy": {
            "separate_asset_class_lanes": True,
            "evidence_points_are_probabilities": False,
            "scanner_matches_are_trade_signals": False,
            "missing_or_stale_data_means": "WAIT",
        },
        "safety": {
            "analysis_only": True,
            "trade_execution": "DISABLED",
            "orders_placed": False,
            "exness_access": "NOT_USED",
            "max_planned_loss_usd": 0.50,
            "public_prices_are_executable_quotes": False,
        },
    }
