"""Scheduled, analysis-only runner for the 11 Day Trader skills.

The Railway volume is mounted at /app/trader. All skill CLIs run from the
repository root so their documented trader/... paths resolve to that volume.
No broker order placement, approval, fill, flatten, cancel, or other execution
command is ever invoked. The broker skill is display-only.
"""
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
import sys
import urllib.error
import urllib.request
from urllib.parse import urlencode
from datetime import datetime, timezone
from pathlib import Path

# Support both `python -m railway_app.runner` and the container's script-path invocation.
_REPO_ROOT = str(Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from railway_app.unified_scan import build_unified_market_scan, CORE_MARKETS, EXTENDED_PUBLIC_MARKETS

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "trader"  # Railway volume mount
STATE = DATA / "state"
STATE.mkdir(parents=True, exist_ok=True)
LOG = STATE / "scheduled-runs.jsonl"
MARKERS = STATE / "schedule-markers.json"
PY = sys.executable
TIMEOUT = int(os.environ.get("SKILL_TIMEOUT_SECONDS", "300"))


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2))
    tmp.replace(path)

def optional_source_unavailable(skill, output):
    """True only for transient SEC/network failures in the optional fundamentals job."""
    if skill != "trader-analyst":
        return False
    message = str(output or "").lower()
    network_errors = (
        "network is unreachable", "network is down", "no route to host",
        "temporary failure in name resolution", "name or service not known",
        "connection timed out", "timed out", "connection reset",
        "remote end closed connection", "could not reach",
    )
    if any(token in message for token in network_errors):
        return True
    import re
    return bool(re.search(r"\bhttp (?:408|425|429|500|502|503|504)\b", message))


def is_expected_orb_session_noop(output):
    """Recognize documented ORB no-op conditions without hiding real scan failures."""
    message = str(output or "").lower()
    return any(token in message for token in (
        "no session on", "market closed", "opening range runs",
        "after your last time for new entries", "no_entries_after",
        "after 15:30", "before 9:50", "before 09:50",
    ))


def run(skill, args, timeout=TIMEOUT, expected_noop=None):
    """Run one allow-listed skill CLI; distinguish normal no-op outcomes."""
    cmd = [PY, str(ROOT / skill / args[0]), *args[1:]]
    started = datetime.now(timezone.utc).isoformat()
    try:
        p = subprocess.run(
            cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout,
            env=os.environ.copy()
        )
        stdout, stderr, code = p.stdout[-12000:], p.stderr[-4000:], p.returncode
        combined = (stdout + "\n" + stderr).lower()
        status = "success" if code == 0 else "failed"
        # Several skills use exit 1 for an ordinary no-signal/no-trigger result.
        if code == 1 and expected_noop and any(token in combined for token in expected_noop):
            status = "no_signal"
        if status == "failed" and optional_source_unavailable(skill, stdout + "\n" + stderr):
            status = "source_unavailable"
        if skill == "trader-news" and code == 1:
            try:
                payload = json.loads(stdout)
                status = "no_signal" if not payload.get("items") and not payload.get("notes") else "failed"
            except Exception:
                status = "failed"
        if skill == "trader-alerts" and code == 1:
            try:
                payload = json.loads(stdout)
                status = "no_signal" if not payload.get("rings") and not payload.get("errors") else "failed"
            except Exception:
                status = "failed"
        if skill == "trader-entry" and code == 1:
            status = "no_signal" if "0 of " in stdout and "error:" not in stdout.lower() else "failed"
        # ORB is intentionally polled every 15m; closed-market / pre-open
        # messages are expected outside the NYSE opening-range window.
        if skill == "trader-scanner" and args[0] == "scan.py" and len(args) > 1 and args[1] == "orb":
            if is_expected_orb_session_noop(combined):
                status = "skipped_outside_session"
        result = {
            "skill": skill, "command": args, "exit_code": code, "status": status,
            "stdout": stdout, "stderr": stderr, "started_at": started,
            "finished_at": datetime.now(timezone.utc).isoformat()
        }
    except subprocess.TimeoutExpired as e:
        timeout_status = (
            "source_unavailable" if optional_source_unavailable(skill, "Timed out") else "timeout"
        )
        result = {
            "skill": skill, "command": args, "exit_code": 124, "status": timeout_status,
            "stdout": (e.stdout or "")[-4000:] if isinstance(e.stdout, str) else "",
            "stderr": "Timed out", "started_at": started,
            "finished_at": datetime.now(timezone.utc).isoformat()
        }
    except Exception as e:
        result = {
            "skill": skill, "command": args, "exit_code": 125, "status": "failed",
            "stdout": "", "stderr": str(e), "started_at": started,
            "finished_at": datetime.now(timezone.utc).isoformat()
        }
    with LOG.open("a") as f:
        f.write(json.dumps(result) + "\n")
    summary = {k: result[k] for k in (
        "skill", "command", "exit_code", "status", "started_at", "finished_at"
    )}
    if result["status"] in ("failed", "timeout", "source_unavailable"):
        summary["diagnostic"] = (result.get("stderr") or result.get("stdout") or "")[-1500:]
    print(json.dumps(summary), flush=True)
    return result


def run_repo_tests(timeout=600):
    """Run the repository's offline unit suite once daily and persist its result."""
    started = datetime.now(timezone.utc).isoformat()
    try:
        p = subprocess.run(
            [PY, "-m", "unittest", "discover", "-s", "tests", "-v"],
            cwd=ROOT, capture_output=True, text=True, timeout=timeout,
            env=os.environ.copy()
        )
        result = {
            "skill": "repo-tests", "command": ["-m", "unittest", "discover", "-s", "tests", "-v"],
            "exit_code": p.returncode, "status": "success" if p.returncode == 0 else "failed",
            "stdout": p.stdout[-12000:], "stderr": p.stderr[-12000:],
            "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat()
        }
    except subprocess.TimeoutExpired:
        result = {
            "skill": "repo-tests", "command": ["-m", "unittest", "discover", "-s", "tests", "-v"],
            "exit_code": 124, "status": "timeout", "stdout": "", "stderr": "Unit test suite timed out",
            "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat()
        }
    except Exception as e:
        result = {
            "skill": "repo-tests", "command": ["-m", "unittest", "discover", "-s", "tests", "-v"],
            "exit_code": 125, "status": "failed", "stdout": "", "stderr": str(e),
            "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat()
        }
    with LOG.open("a") as f:
        f.write(json.dumps(result) + "\n")
    summary = {k: result[k] for k in (
        "skill", "command", "exit_code", "status", "started_at", "finished_at"
    )}
    if result["status"] != "success":
        summary["diagnostic"] = (result.get("stderr") or result.get("stdout") or "")[-1500:]
    print(json.dumps(summary), flush=True)
    return result


def once_per(key, period, now, markers):
    marker = now.strftime("%Y-%m-%d") if period == "day" else now.strftime("%G-W%V")
    if markers.get(key) == marker:
        return False
    markers[key] = marker
    return True


def once_per_minutes(key, minutes, now, markers):
    """Rate-limit a scan using UTC epoch buckets; safe across runner restarts."""
    bucket = int(now.timestamp() // (int(minutes) * 60))
    if markers.get(key) == bucket:
        return False
    markers[key] = bucket
    return True


def _fetch_public_signal(base, symbol, timeout=60):
    """Fetch one public-only signal-quality result; never call a broker route."""
    url = base.rstrip("/") + "/signal-quality?" + urlencode({"symbol": symbol})
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "day-trader-unified-scan/1.0"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("analysis response was not a JSON object")
        payload["symbol"] = symbol
        payload["scan_transport"] = "public_only_signal_quality"
        return payload
    except Exception as exc:
        return {
            "symbol": symbol, "quality_status": "SOURCE_UNAVAILABLE",
            "reasons": [str(exc)[:180]], "scan_transport": "public_only_signal_quality",
            "signal": "WAIT", "trade_execution": "disabled", "orders_placed": False,
        }


def publish_unified_scan(report, timeout=20):
    """Publish the combined public research report to the analysis API for email retrieval."""
    token = os.environ.get("UNIFIED_SCAN_INGEST_TOKEN", "").strip()
    if not token:
        return {"status": "NOT_CONFIGURED", "reason": "UNIFIED_SCAN_INGEST_TOKEN is missing"}
    base = os.environ.get(
        "ANALYSIS_API_URL", "http://day-trader-analysis.railway.internal:8080"
    ).rstrip("/")
    body = json.dumps(report, separators=(",", ":")).encode("utf-8")
    request = urllib.request.Request(
        base + "/unified-market-scan", data=body, method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Unified-Scan-Token": token,
            "User-Agent": "day-trader-unified-scan/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
        return {"status": result.get("status", "UNKNOWN"), "as_of": result.get("as_of")}
    except Exception as exc:
        return {"status": "PUBLISH_FAILED", "reason": str(exc)[:180]}


def refresh_core_market_scans(timeout=60):
    """Refresh core + explicitly supported extended symbols in parallel."""
    base = os.environ.get(
        "ANALYSIS_API_URL", "http://day-trader-analysis.railway.internal:8080"
    ).rstrip("/")
    symbols = CORE_MARKETS + EXTENDED_PUBLIC_MARKETS
    results = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(_fetch_public_signal, base, symbol, timeout): symbol
                   for symbol in symbols}
        for future in as_completed(futures):
            symbol = futures[future]
            try:
                results[symbol] = future.result()
            except Exception as exc:
                results[symbol] = {
                    "symbol": symbol, "quality_status": "SOURCE_UNAVAILABLE",
                    "reasons": [str(exc)[:180]], "signal": "WAIT",
                }
    return {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "symbols": list(symbols),
        "results": [results[symbol] for symbol in symbols],
        "execution": "disabled",
        "exness_access": "not_used",
    }


def ensure_user_risk_config():
    """Create the user's explicitly approved, analysis-only risk limits once."""
    config_file = DATA / "config.json"
    if config_file.exists():
        return "existing_config_preserved"
    budget = float(os.environ.get("TRADER_BUDGET_USD", "0"))
    max_loss = float(os.environ.get("TRADER_MAX_LOSS_PER_TRADE_USD", "0"))
    if budget <= 0 or max_loss <= 0:
        return "awaiting_user_budget_and_risk"
    if max_loss > budget:
        raise ValueError("max loss per trade cannot exceed the configured budget")
    config = {
        "budget": budget,
        "cash_buffer_pct": 10,
        "max_position_pct": 75,
        "max_order_usd": round(budget * 0.75, 2),
        "min_order_usd": 5,
        "max_loss_per_trade_usd": max_loss,
        "max_daily_loss_usd": max_loss,
        "max_trades_per_day": 1,
        "max_orders_per_day": 1,
        "min_reward_risk": 1.0,
        "require_stop": True,
        "no_entries_before": "09:45",
        "no_entries_after": "15:30",
        "flat_by": "15:55",
        "fractional": False,
        "broker": "alpaca",
        "paper": True,
        "blocked": [],
        "allow_options": False,
        "allow_margin": False,
        "allow_short": False,
        "pdt_guard": False
    }
    write_json(config_file, config)
    return "created_from_user_approved_limits"



def refresh_forward_testing(timeout=180):
    """Ask the analysis service to update its persistent public-reference shadow ledger."""
    base = os.environ.get(
        "ANALYSIS_API_URL",
        "http://day-trader-analysis.railway.internal:8080"
    ).rstrip("/")
    request = urllib.request.Request(
        base + "/forward-test/refresh", data=b"", method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "day-trader-shadow-runner/1.0"}
    )
    started = datetime.now(timezone.utc).isoformat()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
            status = "success" if response.status == 200 and payload.get("status") in (
                "REFRESH_COMPLETE", "REFRESH_COOLDOWN"
            ) else "source_unavailable"
            return {
                "skill": "forward-testing", "status": status,
                "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(),
                "report": payload.get("report", {}),
                "symbols": payload.get("symbols", []),
                "source_errors": payload.get("source_errors", []),
                "execution": "disabled",
            }
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return {
            "skill": "forward-testing", "status": "source_unavailable",
            "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(),
            "diagnostic": str(exc)[:180], "execution": "disabled",
        }



def build_skill_health(results, conditions):
    """Return an honest per-skill runtime/readiness audit; smoke checks are separate."""
    names = {
        "trader-scanner": "Scanner", "trader-news": "News",
        "trader-entry": "Entry", "trader-exit": "Exit",
        "trader-timemachine": "Time Machine", "trader-risk": "Risk",
        "trader-budget": "Budget", "trader-broker": "Broker",
        "trader-alerts": "Alerts", "trader-analyst": "Analyst",
        "trader-pelosi": "Pelosi",
    }
    gates = {
        "trader-scanner": (True, "scheduled market scanner"),
        "trader-news": (conditions["has_watchlist"], "scanner watchlist has no symbols"),
        "trader-entry": (conditions["has_watchlist"], "scanner watchlist has no symbols"),
        "trader-exit": (conditions["has_entry"], "waiting for a human-created entry plan"),
        "trader-timemachine": (conditions["has_plan"], "waiting for a human-created trade plan"),
        "trader-risk": (conditions["has_plan"] and conditions["has_config"] and conditions["has_orders"],
                        "requires plan.json, user-approved config.json and orders.json"),
        "trader-budget": (conditions["has_plan"] and conditions["has_config"],
                          "requires plan.json and user-approved config.json"),
        "trader-broker": (conditions["has_plan"] and conditions["has_config"] and conditions["has_orders"],
                          "display-only ticket requires plan, approved config and orders"),
        "trader-alerts": (conditions["alerts_enabled"], "no user-defined alert rules"),
        "trader-analyst": (conditions["analyst_configured"], "requires SEC_USER_AGENT and TRADER_TICKERS"),
        "trader-pelosi": (True, "daily public-disclosure index job"),
    }
    audit = []
    for key, name in names.items():
        runs = [r for r in results if r.get("skill") == key
                and (r.get("command") or [])[-1:] != ["--help"]]
        smoke = [r for r in results if r.get("skill") == key
                 and (r.get("command") or [])[-1:] == ["--help"]]
        latest = runs[-1] if runs else None
        if latest:
            state = {
                "success": "running_ok", "no_signal": "running_no_signal",
                "skipped_outside_session": "scheduled_idle",
                "source_unavailable": "source_unavailable",
                "timeout": "timeout", "failed": "failed",
            }.get(latest.get("status"), "unknown")
            reason = latest.get("stderr") or latest.get("stdout") or ""
        elif not gates[key][0]:
            state, reason = "waiting_for_input", gates[key][1]
        elif smoke:
            state, reason = "smoke_test_only", "CLI loaded; no live workflow result in this cycle"
        else:
            state, reason = "not_run", gates[key][1]
        audit.append({
            "skill": name, "module": key, "runtime_status": state,
            "last_runtime_status": latest.get("status") if latest else None,
            "last_runtime_at": latest.get("finished_at") if latest else None,
            "smoke_status": smoke[-1].get("status") if smoke else "not_run",
            "reason": str(reason)[:500],
        })
    return {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "skills": audit,
        "counts": {state: sum(1 for item in audit if item["runtime_status"] == state)
                   for state in sorted({item["runtime_status"] for item in audit})},
        "execution": "analysis_only_no_broker_orders",
    }


def main():
    config_status = ensure_user_risk_config()
    print("trader risk config: " + config_status, flush=True)
    now = datetime.now(timezone.utc)
    markers = read_json(MARKERS, {})
    results = []

    # Daily CLI smoke test for every installed skill. This verifies each module
    # is present and its argument parser loads, even when user data/config means
    # its live workflow must remain conditional.
    if once_per("skill_cli_smoke", "day", now, markers):
        smoke = [
            ("trader-alerts", "alerts.py"),
            ("trader-analyst", "facts.py"),
            ("trader-broker", "ticket.py"),
            ("trader-budget", "size.py"),
            ("trader-entry", "entry.py"),
            ("trader-exit", "exit.py"),
            ("trader-news", "news.py"),
            ("trader-pelosi", "ptr.py"),
            ("trader-risk", "check.py"),
            ("trader-scanner", "scan.py"),
            ("trader-timemachine", "timemachine.py"),
        ]
        for skill, script in smoke:
            results.append(run(skill, [script, "--help"], 30))

    # Run the full offline unit suite once per day; it never calls a broker or market API.
    if once_per("unit_tests_v2", "day", now, markers):
        test_result = run_repo_tests()
        results.append(test_result)
        if test_result["status"] != "success":
            markers.pop("unit_tests_v2", None)

    # Refresh the US-listed universe weekly, then scan a bounded liquid subset.
    if once_per("universe", "week", now, markers):
        results.append(run("trader-scanner", ["scan.py", "universe"], 300))
    if once_per("daily_scan", "day", now, markers):
        results.append(run("trader-scanner", ["scan.py", "daily", "--limit", "300"], 600))

    # Intraday scan is bounded to avoid repeatedly querying the entire universe.
    results.append(run(
        "trader-scanner",
        ["scan.py", "orb", "--limit", "60", "--max-confirm", "8"],
        420
    ))

    watchlist = read_json(DATA / "watchlist.json", {})
    hits = watchlist.get("hits", []) if isinstance(watchlist, dict) else []
    tickers = sorted({
        str(x.get("symbol", "")).upper() for x in hits
        if isinstance(x, dict) and x.get("symbol")
    })
    if tickers:
        # news.py expects --tickers followed by separate ticker arguments,
        # not a single comma-separated argument.
        results.append(run(
            "trader-news",
            ["news.py", "--tickers", *tickers[:6], "--hours", "12", "--json", "--no-sec"],
            360
        ))
        # Entry polling is capped to the five highest-ranked scanner hits to bound serial Yahoo requests.
        entry_watch = DATA / "state" / "entry-watchlist.json"
        write_json(entry_watch, {"hits": hits[:5]})
        results.append(run(
            "trader-entry",
            ["entry.py", "watchlist", "--watchlist", "trader/state/entry-watchlist.json"],
            240
        ))
    else:
        print("trader-news/trader-entry skipped: scanner watchlist has no symbols", flush=True)

    # No alert rules is a valid configuration state, not a runtime failure.
    alert_rules = read_json(DATA / "alerts.json", {"rules": []})
    if alert_rules.get("rules"):
        results.append(run(
            "trader-alerts", ["alerts.py", "check", "--json"], 180
        ))
    else:
        print("trader-alerts skipped: no user-defined alert rules", flush=True)

    if once_per("pelosi", "day", now, markers):
        results.append(run(
            "trader-pelosi", ["ptr.py", "index", "--member", "pelosi"], 180
        ))

    # SEC analyst requires the user's real SEC-compliant contact User-Agent.
    sec_ua = os.environ.get("SEC_USER_AGENT", "").strip()
    analyst_tickers = os.environ.get("TRADER_TICKERS", "").strip()
    if sec_ua and analyst_tickers:
        for ticker in [x.strip().upper() for x in analyst_tickers.split(",") if x.strip()][:10]:
            results.append(run("trader-analyst", ["facts.py", ticker], 180))
    else:
        print(
            "trader-analyst skipped: SEC_USER_AGENT and TRADER_TICKERS are not configured",
            flush=True
        )

    # Planning/sizing only runs on a human-created plan and explicit config.
    entry_file = DATA / "entry.json"
    if entry_file.exists():
        results.append(run(
            "trader-exit", ["exit.py", "plan", "--write"], 180
        ))

    plan_file = DATA / "plan.json"
    config_file = DATA / "config.json"
    if plan_file.exists():
        results.append(run(
            "trader-timemachine", ["timemachine.py", "run", "--write"], 360
        ))
        if config_file.exists():
            results.append(run("trader-budget", ["size.py", "--write"], 180))
            if (DATA / "orders.json").exists():
                results.append(run("trader-risk", ["check.py"], 180))
                # Display only. Never invoke approve/result/fill/flatten/cancel.
                results.append(run("trader-broker", ["ticket.py", "show"], 90))
        else:
            print(
                "trader-budget/trader-risk/trader-broker skipped: "
                "trader/config.json needs user-approved risk settings",
                flush=True
            )

    # Forward-test only; this calls the public-reference analysis service and cannot trade.
    results.append(refresh_forward_testing())

    # One combined research view: six core markets + validated extended public
    # symbols + the existing bounded US-equity scanner watchlist. Refresh every
    # 15 minutes; the report itself is rebuilt each runner cycle.
    core_state_path = STATE / "core-market-scans.json"
    if once_per_minutes("unified_core_market_scan", 15, now, markers):
        core_state = refresh_core_market_scans()
        write_json(core_state_path, core_state)
    else:
        core_state = read_json(core_state_path, {"results": [], "as_of": None})
    unified = build_unified_market_scan(
        core_state.get("results", []), watchlist, results,
        as_of=datetime.now(timezone.utc).isoformat(),
    )
    write_json(DATA / "unified-market-scan.json", unified)
    publish_result = publish_unified_scan(unified)
    health_conditions = {
        "has_watchlist": bool(tickers),
        "has_entry": entry_file.exists(),
        "has_plan": plan_file.exists(),
        "has_config": config_file.exists(),
        "has_orders": (DATA / "orders.json").exists(),
        "alerts_enabled": bool(alert_rules.get("rules")),
        "analyst_configured": bool(sec_ua and analyst_tickers),
    }
    skill_health = build_skill_health(results, health_conditions)
    health_path = STATE / "skill-health.json"
    previous_health = read_json(health_path, {"history": []})
    history = previous_health.get("history", []) if isinstance(previous_health, dict) else []
    history.append(skill_health)
    write_json(health_path, {"latest": skill_health, "history": history[-100:]})
    print(json.dumps({
        "skill": "skill-health-audit", "status": "success",
        "path": str(health_path), "counts": skill_health["counts"],
        "execution": "disabled",
    }), flush=True)
    print(json.dumps({
        "skill": "unified-market-scan",
        "status": "success",
        "core_markets": len(unified["market_lanes"]["core_markets"]),
        "extended_markets": len(unified["market_lanes"]["extended_public_markets"]),
        "us_equity_matches": unified["market_lanes"]["us_equity_scanner"]["hit_count"],
        "publish_status": publish_result.get("status"),
        "execution": "disabled",
        "exness_access": "not_used",
    }), flush=True)

    write_json(MARKERS, markers)
    counts = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    forward_result = next((item for item in results if item.get("skill") == "forward-testing"), None)
    summary = {
        "as_of": datetime.now(timezone.utc).isoformat(),
        "runs": len(results),
        "status_counts": counts,
        "forward_testing": ({
            "status": forward_result.get("status"),
            "report": forward_result.get("report", {}),
            "symbols": forward_result.get("symbols", []),
            "source_errors": forward_result.get("source_errors", []),
        } if forward_result else {"status": "not_run"}),
        "unified_market_scan": {
            "path": str(DATA / "unified-market-scan.json"),
            "core_markets": len(unified["market_lanes"]["core_markets"]),
            "extended_markets": len(unified["market_lanes"]["extended_public_markets"]),
            "us_equity_matches": unified["market_lanes"]["us_equity_scanner"]["hit_count"],
            "publish_status": publish_result.get("status"),
        },
        "execution": "disabled_no_broker_orders"
    }
    print(json.dumps(summary), flush=True)
    # SEC fundamentals are optional enrichment. A transient SEC/network outage
    # is recorded explicitly and must not cancel unrelated scheduled scans.
    return 0 if all(r["status"] in (
        "success", "no_signal", "skipped_outside_session", "source_unavailable"
    ) for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
