"""Read-only Railway analysis API. Broker execution is intentionally absent."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import json, os, hmac, threading, time
from pathlib import Path
from datetime import datetime, timezone
from railway_app.analysis import analyze, fetch_candles
from railway_app.mtf_analysis import multi_timeframe_analysis, TIMEFRAMES, _load_timeframe_candles
from railway_app.aurix_replay import run_aurix_replay
from railway_app.aurix_rsi_variant_research import run_aurix_rsi_variant_research
from railway_app.market_sources import market_intelligence
from railway_app.advanced_market_resources import build_report as build_advanced_resource_report
from railway_app.universal_market_data import coverage_report, read_quote
from railway_app.market_universe import discover_instruments
from railway_app.free_market_intelligence import free_source_coverage, read_free_reference
from railway_app.free_crypto_history import fetch_crypto_history
from railway_app.risk_gate import configured_risk_cap_usd
from railway_app.backtest import run_backtest
from railway_app.cost_audit import audit_trade_costs
from railway_app.data_quality import assess_public_feed_quality
from railway_app.broker_readiness import broker_readiness_diagnostics
from railway_app.exness_readonly import ExnessReadOnlyClient, ExnessAPIError
from railway_app.exness_market_data import read_market_snapshot, read_instrument_conditions, read_live_tick, read_historical_candles, ExnessMarketDataError
from railway_app.exness_mtf import build_exness_candle_loader
from railway_app.currency_conversion import convert_jpy_to_usd
from railway_app.execution_costs import build_execution_cost_profile
from railway_app.swap_schedule import audit_swap_schedule
from railway_app.swap_unit_calibration import calibrate_swap_units
from railway_app.fixed_signal_sensitivity import build_fixed_signal_cost_sensitivity
from railway_app.market_availability import classify_broker_availability
from railway_app.walk_forward import run_walk_forward
from railway_app.signal_quality import grade_signal_quality
from railway_app.forex_intelligence import analyze_forex_opportunity
from railway_app.copytrade_intel import evaluate_copy_consensus
from railway_app.myfxbook_readonly import (client_from_env as myfxbook_client_from_env, configuration_status as myfxbook_configuration_status, MyfxbookAPIError)
from railway_app.ctrader_oauth import (authorization_url as ctrader_authorization_url, issue_state as ctrader_issue_state, consume_state as ctrader_consume_state, exchange_code as ctrader_exchange_code, save_tokens as ctrader_save_tokens, token_status as ctrader_token_status)
from railway_app.telegram_signal_bot import start_configured_bot, parse_chat_allowlist
from railway_app.forward_testing import (record_prediction, evaluate_predictions, report as forward_test_report, refresh_due as forward_refresh_due, refresh_failed as forward_refresh_failed)
from railway_app.kronos_client import request_kronos_forecast
from railway_app.research_confluence import assess_research_confluence
from railway_app.full_system_scan import build_full_system_scan
from railway_app.smc_ict_research import run_smc_ict_research
from railway_app.ai_providers import provider_status as ai_provider_status, free_first_consensus as ai_free_first_consensus
from railway_app.tradingview_webhook import ingest_tradingview_alert, tradingview_status

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ["trader-scanner","trader-news","trader-entry","trader-exit","trader-timemachine",
          "trader-risk","trader-budget","trader-broker","trader-alerts","trader-analyst","trader-pelosi"]

AI_REQUEST_LOCK = threading.Lock()
AI_LAST_REQUEST_AT = 0.0

MYFXBOOK_DIAGNOSTIC_STATUS = {
    "status": "CHECKING",
    "trade_execution": "disabled",
    "orders_placed": False,
    "exness_access": "not_used",
}


def _run_myfxbook_readonly_diagnostic():
    """Run one read-only credential/API check at process start; publish only safe status."""
    checked_at = datetime.now(timezone.utc).isoformat()
    try:
        snapshot = myfxbook_client_from_env().snapshot()
        MYFXBOOK_DIAGNOSTIC_STATUS.clear()
        MYFXBOOK_DIAGNOSTIC_STATUS.update({
            "status": "LOGIN_SUCCESS",
            "checked_at": checked_at,
            "own_account_count": len(snapshot.get("own_accounts", [])),
            "watched_account_summary_count": len(snapshot.get("watched_accounts", [])),
            "third_party_provider_verification": "NOT_ESTABLISHED",
            "trade_execution": "disabled",
            "orders_placed": False,
            "exness_access": "not_used",
        })
    except MyfxbookAPIError as exc:
        MYFXBOOK_DIAGNOSTIC_STATUS.clear()
        MYFXBOOK_DIAGNOSTIC_STATUS.update({
            "status": "MYFXBOOK_UNAVAILABLE",
            "checked_at": checked_at,
            "stage": exc.stage,
            "reason": exc.reason,
            "http_status": exc.http_status,
            "trade_execution": "disabled",
            "orders_placed": False,
            "exness_access": "not_used",
        })
    except ValueError:
        MYFXBOOK_DIAGNOSTIC_STATUS.clear()
        MYFXBOOK_DIAGNOSTIC_STATUS.update({
            "status": "NOT_CONFIGURED",
            "checked_at": checked_at,
            "trade_execution": "disabled",
            "orders_placed": False,
            "exness_access": "not_used",
        })
    except Exception as exc:
        MYFXBOOK_DIAGNOSTIC_STATUS.clear()
        MYFXBOOK_DIAGNOSTIC_STATUS.update({
            "status": "DIAGNOSTIC_ERROR",
            "checked_at": checked_at,
            "error_type": type(exc).__name__,
            "trade_execution": "disabled",
            "orders_placed": False,
            "exness_access": "not_used",
        })

    # Emit only allowlisted diagnostic fields; never log API messages, credentials, or sessions.
    print("MYFXBOOK_READONLY_DIAGNOSTIC " + json.dumps({
        "status": MYFXBOOK_DIAGNOSTIC_STATUS.get("status"),
        "stage": MYFXBOOK_DIAGNOSTIC_STATUS.get("stage"),
        "reason": MYFXBOOK_DIAGNOSTIC_STATUS.get("reason"),
        "error_type": MYFXBOOK_DIAGNOSTIC_STATUS.get("error_type"),
        "checked_at": MYFXBOOK_DIAGNOSTIC_STATUS.get("checked_at"),
    }, sort_keys=True), flush=True)



def _public_crypto_provider_label(history):
    """Expose whether 4h history used the explicitly quality-gated hourly fallback."""
    label = "Binance/Coinbase/Kraken aligned public spot reference"
    if history.get("fallback_method") == "four_consecutive_closed_cross_venue_1h_bars":
        return label + " (4h aggregated from four consecutive closed cross-venue 1h bars; native 4h failed quality gate)"
    return label


class Handler(BaseHTTPRequestHandler):
    def respond(self, code, payload):
        body = json.dumps(payload, indent=2).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/app":
            try:
                page = Path(__file__).with_name("mobile.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(page)
            except OSError:
                self.respond(503, {"status": "MOBILE_DASHBOARD_UNAVAILABLE", "trade_execution": "disabled"})
            return
        if parsed.path == "/dashboard":
            try:
                page = Path(__file__).with_name("dashboard.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(page)
            except OSError:
                self.respond(503, {"status": "DASHBOARD_UNAVAILABLE", "trade_execution": "disabled"})
            return
        if parsed.path in ("/", "/health"):
            self.respond(200, {"ok": True, "service": "day-trader-analysis",
                               "timestamp": datetime.now(timezone.utc).isoformat(),
                               "trade_execution": "disabled"})
            return
        if parsed.path == "/unified-market-scan":
            report_path = Path(os.environ.get("UNIFIED_SCAN_STORE_PATH", "/data/unified-market-scan.json"))
            try:
                report = json.loads(report_path.read_text())
                self.respond(200, report)
            except FileNotFoundError:
                self.respond(404, {"status": "NOT_PUBLISHED", "message": "No unified scan has been published yet."})
            except Exception:
                self.respond(503, {"status": "REPORT_UNAVAILABLE"})
            return
        if parsed.path == "/status":
            modules = {name: {"present": (ROOT/name/"SKILL.md").is_file(),
                              "python_tools": sorted(p.name for p in (ROOT/name).glob("*.py"))}
                       for name in SKILLS}
            self.respond(200, {"service":"day-trader-analysis","skills":modules,
                               "skills_present":sum(v["present"] for v in modules.values()),
                               "skills_total":len(modules),
                               "market_adapters":{"BTCUSD":"Binance, Coinbase, Kraken public spot + Binance public futures context",
                                                  "XAUUSDT":"Binance USD-M TradFi perpetual public reference",
                                                  "XAUUSD":"Yahoo Finance public reference", "EURUSD":"Yahoo Finance public reference", "USDJPY":"Yahoo Finance public reference", "GBPUSD":"Yahoo Finance public reference", "GBPJPY":"Yahoo Finance public reference"},
                               "analysis_endpoints":{"/forex-intelligence":"public-only 4h/1h/15m/5m forex trend/momentum candidate analysis; BUY_WATCH/SELL_WATCH/WAIT only; no broker access", "/kronos-forecast":"optional isolated Kronos-mini 12x5m numeric research forecast; disabled unless KRONOS_SERVICE_URL is configured", "/signal-quality":"public-only 4h/1h/15m/5m candidate analysis; broker not accessed", "/full-system-scan":"consolidated public-reference market scan; broker risk blocked, news unavailable unless a verified provider is connected", "/analyze":"single timeframe","/multi-timeframe":"broker-backed route; do not use for public-only analysis","/backtest":"historical cost-aware research with chronological holdout","/forward-test/report":"persisted shadow-prediction outcomes, never broker fills","/forward-test/refresh":"rate-limited public-reference shadow testing refresh","/multi-market-risk-report":"five-market broker-minimum-volume risk feasibility research","/cost-audit":"cost-inclusive arithmetic; always fail-closed without broker verification"},
                               "market_intelligence":"/market-intelligence/coverage",
                               "instrument_discovery":"/market-intelligence/universe",
                               "provider_quote":"/market-intelligence/quote?symbol=SYMBOL&asset_class=CLASS",
                               "trade_execution":"disabled",
                               "risk_policy":{"max_planned_loss_usd":configured_risk_cap_usd(),"hard_ceiling_usd":0.50,"manual_only":True,"broker_verification_required":True}})
            return
        if parsed.path == "/ai/providers/status":
            self.respond(200, ai_provider_status())
            return
        if parsed.path == "/advanced-resources":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["BTCUSDT"])[0].upper()
            try:
                if symbol not in ("BTCUSDT", "XAUUSD"):
                    raise ValueError("Choose BTCUSDT or XAUUSD.")
                report = build_advanced_resource_report(symbol)
                quality = (report.get("btc_derivatives") or report.get("gold_macro_context") or {}).get("quality", "PARTIAL")
                self.respond(200 if quality in ("PASS", "PARTIAL") else 503, report)
            except ValueError as exc:
                self.respond(400, {"status": "INVALID_SYMBOL", "error": str(exc),
                                   "trade_execution": "disabled", "orders_placed": False})
            except Exception as exc:
                self.respond(503, {"status": "RESOURCE_UNAVAILABLE", "error_type": type(exc).__name__,
                                   "trade_execution": "disabled", "orders_placed": False})
            return
        if parsed.path == "/market-intelligence/coverage":
            self.respond(200, coverage_report())
            return
        if parsed.path == "/market-intelligence/universe":
            q = parse_qs(parsed.query)
            asset_class = q.get("asset_class", [""])[0] or None
            query = q.get("q", [""])[0] or None
            raw_limit = q.get("limit", ["100"])[0]
            try:
                result = discover_instruments(asset_class=asset_class, query=query, limit=raw_limit)
                code = 200 if result.get("status") in ("OK", "EMPTY") else 503
                self.respond(code, result)
            except ValueError as exc:
                self.respond(400, {"error": str(exc), "decision": "WAIT",
                                   "trade_execution": "disabled", "orders_placed": False})
            return
        if parsed.path == "/market-intelligence/free-sources":
            self.respond(200, free_source_coverage())
            return
        if parsed.path == "/market-intelligence/free-history":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["BTCUSD"])[0]
            interval = q.get("interval", ["15m"])[0]
            raw_limit = q.get("limit", ["200"])[0]
            try:
                limit = int(raw_limit)
                result = fetch_crypto_history(symbol, interval, limit)
                code = 200 if result.get("data_quality") == "PASS" else 503
                self.respond(code, result)
            except ValueError as exc:
                self.respond(400, {
                    "error": str(exc), "decision": "WAIT",
                    "trade_execution": "disabled", "orders_placed": False,
                })
            return
        if parsed.path == "/market-intelligence/free-reference":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", [""])[0]
            asset_class = q.get("asset_class", [""])[0]
            if not symbol or not asset_class:
                self.respond(400, {"error": "symbol_and_asset_class_required",
                    "decision": "WAIT", "trade_execution": "disabled", "orders_placed": False})
                return
            try:
                result = read_free_reference(symbol, asset_class)
                code = 200 if result.get("data_quality") in ("PASS", "DEGRADED") else 503
                self.respond(code, result)
            except ValueError as exc:
                self.respond(400, {"error": str(exc), "decision": "WAIT",
                    "trade_execution": "disabled", "orders_placed": False})
            return
        if parsed.path == "/market-intelligence/quote":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", [""])[0]
            asset_class = q.get("asset_class", [""])[0]
            if not symbol or not asset_class:
                self.respond(400, {
                    "error": "symbol_and_asset_class_required",
                    "example": "/market-intelligence/quote?symbol=AAPL&asset_class=equities",
                    "trade_execution": "disabled",
                    "orders_placed": False,
                })
                return
            try:
                result = read_quote(symbol, asset_class)
                code = 200 if result.get("status") == "ok" else 503
                self.respond(code, result)
            except ValueError as exc:
                self.respond(400, {"error": str(exc), "decision": "WAIT",
                                   "trade_execution": "disabled", "orders_placed": False})
            return
        if parsed.path == "/telegram/status":
            token_configured = bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip())
            allowed = parse_chat_allowlist(os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", ""))
            self.respond(200, {
                "bot": "telegram-signal-assistant",
                "token_configured": token_configured,
                "allowed_chat_count": len(allowed),
                "commands": ["/start", "/help", "/status", "/signal SYMBOL",
                             "/fullscan SYMBOL", "/copytrade", "/watch SYMBOL",
                             "/unwatch SYMBOL", "/watchlist"],
                "watch_scan_interval_seconds": 300,
                "signal_mode": "WAIT_or_observation_only",
                "trade_execution": "disabled",
                "orders_placed": False,
                "exness_order_access": "none"
            })
            return
        if parsed.path == "/copytrade/myfxbook/status":
            self.respond(200, myfxbook_configuration_status())
            return
        if parsed.path == "/copytrade/myfxbook/diagnostic-status":
            self.respond(200, dict(MYFXBOOK_DIAGNOSTIC_STATUS))
            return
        if parsed.path == "/copytrade/myfxbook/test":
            page = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer"><title>Myfxbook read-only connection test</title>
<style>body{font:16px system-ui;max-width:560px;margin:40px auto;padding:0 18px;color:#18212b}input,button{font:inherit;padding:12px;width:100%;box-sizing:border-box;margin:8px 0}button{cursor:pointer}</style></head>
<body><h2>Myfxbook connection test</h2><p>Enter your private webhook token. The form sends it in an HTTPS Authorization header to this same service, never in the URL, request body or browser storage.</p>
<form id="diagnostic-form" autocomplete="off">
<label for="token">Private webhook token</label><input id="token" name="token" type="password" autocomplete="new-password" autocapitalize="off" spellcheck="false" required>
<button id="submit-button" type="submit">Test read-only Myfxbook login</button>
<p id="result" role="status" aria-live="polite"></p>
</form><p>Trading remains disabled. Exness is not used.</p>
<script>
document.getElementById("diagnostic-form").addEventListener("submit", async function(event) {
  event.preventDefault();
  const input = document.getElementById("token");
  const button = document.getElementById("submit-button");
  const result = document.getElementById("result");
  button.disabled = true;
  result.textContent = "Testing read-only connection…";
  try {
    const response = await fetch("/copytrade/myfxbook/test", {
      method: "POST",
      headers: {"Authorization": "Bearer " + input.value},
      cache: "no-store",
      credentials:'same-origin'
    });
    const html = await response.text();
    document.open();
    document.write(html);
    document.close();
  } catch (error) {
    result.textContent = "Request could not reach the diagnostic service. Please retry.";
    button.disabled = false;
  }
});
</script></body></html>"""
            body = page.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/copytrade/myfxbook/snapshot":
            expected = os.environ.get("COPYTRADE_WEBHOOK_TOKEN", "")
            supplied = self.headers.get("Authorization", "")
            if not expected or not hmac.compare_digest(supplied, "Bearer " + expected):
                self.respond(401 if expected else 503, {
                    "error": "authentication_required" if expected else "webhook_not_configured",
                    "trade_execution": "disabled", "orders_placed": False,
                    "exness_access": "not_used",
                })
                return
            try:
                self.respond(200, myfxbook_client_from_env().snapshot())
            except ValueError as exc:
                self.respond(503, {"status": "NOT_CONFIGURED", "error": str(exc)[:160],
                    "trade_execution": "disabled", "orders_placed": False,
                    "exness_access": "not_used", "credentials_exposed": False})
            except Exception as exc:
                # Expose only the exception class, never credential values or raw request data.
                self.respond(503, {"status": "MYFXBOOK_UNAVAILABLE",
                    "error": "MYFXBOOK_API_ERROR",
                    "diagnostic": type(exc).__name__,
                    "trade_execution": "disabled", "orders_placed": False,
                    "exness_access": "not_used", "credentials_exposed": False})
            return
        if parsed.path == "/copytrade/ctrader/connect":
            client_id = os.environ.get("CTRADER_CLIENT_ID", "").strip()
            redirect_uri = os.environ.get("CTRADER_REDIRECT_URI", "").strip()
            state_secret = os.environ.get("CTRADER_OAUTH_STATE_SECRET", "")
            state_path = os.environ.get("CTRADER_STATE_STORE_PATH", "/data/ctrader_oauth_states.json")
            if not all((client_id, redirect_uri, state_secret, os.environ.get("CTRADER_CLIENT_SECRET", ""), os.environ.get("CTRADER_TOKEN_ENCRYPTION_KEY", ""))):
                self.respond(503, {"error": "ctrader_oauth_not_configured",
                    "required_variables": ["CTRADER_CLIENT_ID", "CTRADER_CLIENT_SECRET",
                        "CTRADER_REDIRECT_URI", "CTRADER_OAUTH_STATE_SECRET",
                        "CTRADER_TOKEN_ENCRYPTION_KEY"],
                    "scope": "accounts_only", "trade_execution": "disabled"})
                return
            try:
                state = ctrader_issue_state(state_secret, state_path)
                location = ctrader_authorization_url(client_id, redirect_uri, state)
                self.send_response(302)
                self.send_header("Location", location)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
            except Exception:
                self.respond(503, {"error": "ctrader_oauth_start_failed",
                    "trade_execution": "disabled"})
            return
        if parsed.path == "/copytrade/ctrader/callback":
            q = parse_qs(parsed.query)
            code = q.get("code", [""])[0]
            state = q.get("state", [""])[0]
            state_secret = os.environ.get("CTRADER_OAUTH_STATE_SECRET", "")
            state_path = os.environ.get("CTRADER_STATE_STORE_PATH", "/data/ctrader_oauth_states.json")
            token_path = os.environ.get("CTRADER_TOKEN_STORE_PATH", "/data/ctrader_tokens.enc")
            try:
                if q.get("error"):
                    raise ValueError("cTrader authorization was denied or cancelled")
                ctrader_consume_state(state, state_secret, state_path)
                tokens = ctrader_exchange_code(code,
                    os.environ.get("CTRADER_CLIENT_ID", ""),
                    os.environ.get("CTRADER_CLIENT_SECRET", ""),
                    os.environ.get("CTRADER_REDIRECT_URI", ""))
                ctrader_save_tokens(tokens, token_path,
                    os.environ.get("CTRADER_TOKEN_ENCRYPTION_KEY", ""))
                self.respond(200, {"ok": True, "oauth_authorized": True,
                    "scope": "accounts", "account_history_connected": False,
                    "provider_history_verified": False,
                    "next_step": "Complete the read-only account-history adapter before any provider can count toward consensus.",
                    "trade_execution": "disabled", "orders_placed": False})
            except Exception as exc:
                self.respond(400, {"ok": False, "oauth_authorized": False,
                    "error": str(exc)[:160], "trade_execution": "disabled",
                    "orders_placed": False})
            return
        if parsed.path == "/copytrade/ctrader/status":
            token_path = os.environ.get("CTRADER_TOKEN_STORE_PATH", "/data/ctrader_tokens.enc")
            status = ctrader_token_status(token_path,
                os.environ.get("CTRADER_TOKEN_ENCRYPTION_KEY", ""))
            self.respond(200, {"platform": "cTrader Open API", **status,
                "scope": status.get("scope", "accounts_only"),
                "account_history_connected": False,
                "provider_history_verified": False,
                "native_provider_connector": False,
                "trade_execution": "disabled", "orders_placed": False})
            return
        if parsed.path == "/copytrade/status":
            self.respond(200, {
                "module": "copytrade-intelligence",
                "status": "signal_only",
                "provider_screening": "quantitative_only_unverified_claims",
                "fresh_signal_consensus": "blocked_until_trusted_adapter_attestation",
                "independent_source_verification": "required",
                "ingestion": "authenticated JSON webhook; sender authentication does not verify provider identity or performance",
                "native_platform_connectors": ["Myfxbook read-only personal-account API"],
                "myfxbook_status": "/copytrade/myfxbook/status",
                "myfxbook_snapshot": "/copytrade/myfxbook/snapshot (authenticated; read-only)",
                "myfxbook_third_party_provider_verification": "NOT_AVAILABLE_FROM_PERSONAL_API_ALONE",
                "ctrader_oauth_onboarding": "/copytrade/ctrader/connect",
                "ctrader_oauth_status": "/copytrade/ctrader/status",
                "ctrader_oauth_scope": "accounts_only",
                "ctrader_account_history_adapter": "not_connected",
                "independently_verified_provider_count": 0,
                "provider_verification": {
                    "status": "NO_INDEPENDENTLY_VERIFIED_PROVIDERS",
                    "native_platform_adapters_connected": False,
                    "required_evidence": ["platform_account_identity", "official_live_account_status",
                        "raw_closed_trade_history", "trusted_read_only_adapter_attestation"],
                    "self_asserted_metrics_are_not_verification": True,
                },
                "supported_integration_path": "A platform-specific read-only provider-history adapter is required; cTrader account OAuth alone does not verify strategy-provider history.",
                "minimum_provider_history_days": 90,
                "minimum_closed_trades": 100,
                "minimum_profit_factor": 1.20,
                "maximum_historical_drawdown_pct": 15.0,
                "maximum_provider_risk_per_trade_pct": 1.0,
                "minimum_consensus_providers": 2,
                "signal_execution": "disabled",
                "trade_execution": "disabled",
                "orders_placed": False,
                "exness_access": "not_used"
            })
            return
        if parsed.path == "/data-quality":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["BTCUSD"])[0].upper()
            try:
                payload = market_intelligence(symbol)
                self.respond(200, assess_public_feed_quality(symbol, payload))
            except ValueError as exc:
                self.respond(400, {"error": str(exc), "trade_decision": "NO TRADE",
                                   "trade_execution": "disabled"})
            except Exception as exc:
                self.respond(503, {"error": "public_feed_quality_unavailable",
                                   "detail": str(exc)[:180], "trade_decision": "NO TRADE",
                                   "trade_execution": "disabled"})
            return
        if parsed.path == "/exness-connection":
            required = ("EXN_API_KEY", "EXN_PRIVATE_KEY", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL")
            missing = [name for name in required if not os.environ.get(name)]
            if missing:
                self.respond(503, {
                    "status": "NOT_CONFIGURED",
                    "missing_variables": missing,
                    "trade_execution": "disabled",
                    "orders_placed": False,
                    "credentials_exposed": False,
                })
                return
            try:
                result = ExnessReadOnlyClient.from_env().inspect_account()
                self.respond(200, result)
            except (ValueError, ExnessAPIError) as exc:
                payload = {
                    "status": "CONNECTION_FAILED",
                    "error": str(exc)[:220],
                    "trade_execution": "disabled",
                    "orders_placed": False,
                    "credentials_exposed": False,
                }
                if isinstance(exc, ExnessAPIError):
                    payload["http_status"] = exc.http_status
                    payload["exness_error_code"] = exc.exness_error_code
                self.respond(503, payload)
            except Exception:
                self.respond(503, {
                    "status": "CONNECTION_FAILED",
                    "error": "Unexpected read-only Exness connection failure",
                    "trade_execution": "disabled",
                    "orders_placed": False,
                    "credentials_exposed": False,
                })
            return
        if parsed.path == "/exness-instrument-conditions":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["BTCUSD"])[0].upper()
            try:
                conditions = read_instrument_conditions(ExnessReadOnlyClient.from_env(), symbol)
                self.respond(200, {
                    "status": "INSTRUMENT_CONDITIONS_RECEIVED",
                    "symbol": symbol,
                    "instrument_conditions": conditions,
                    "decision": "NO TRADE",
                    "trade_execution": "disabled",
                    "orders_placed": False,
                    "credentials_exposed": False,
                })
            except ValueError as exc:
                self.respond(400, {
                    "error": str(exc), "decision": "NO TRADE",
                    "trade_execution": "disabled", "orders_placed": False,
                    "credentials_exposed": False,
                })
            except (ExnessAPIError, ExnessMarketDataError):
                self.respond(503, {
                    "status": "INSTRUMENT_CONDITIONS_UNAVAILABLE",
                    "symbol": symbol, "decision": "NO TRADE",
                    "trade_execution": "disabled", "orders_placed": False,
                    "credentials_exposed": False,
                })
            except Exception:
                self.respond(503, {
                    "status": "INSTRUMENT_CONDITIONS_UNAVAILABLE",
                    "symbol": symbol, "decision": "NO TRADE",
                    "trade_execution": "disabled", "orders_placed": False,
                    "credentials_exposed": False,
                })
            return
        if parsed.path == "/exness-swap-unit-calibration":
            q = parse_qs(parsed.query)
            required = ("symbol", "calculator_symbol", "pip_value_usd", "calculator_swap_long_usd",
                        "calculator_swap_short_usd", "calculator_checked_at")
            missing = [key for key in required if key not in q]
            if missing:
                self.respond(400, {
                    "status": "INVALID_INPUT",
                    "error": "missing_calibration_reference_fields",
                    "missing": missing,
                    "required_note": "Use the official Exness Trading Calculator for this account, instrument and volume. Enter its USD pip value and one-standard-overnight long/short amounts; normalize triple-swap days first.",
                    "decision": "NO TRADE", "trade_execution": "disabled",
                    "orders_placed": False,
                })
                return
            try:
                symbol = q["symbol"][0].strip().upper()
                calculator_symbol = q["calculator_symbol"][0].strip().upper()
                if calculator_symbol != symbol:
                    raise ValueError("Calculator instrument must exactly match the connected Exness API instrument; suffix variants are not interchangeable.")
                conditions = read_instrument_conditions(ExnessReadOnlyClient.from_env(), symbol)
                values = conditions.get("values", {})
                if values.get("swap_long") is None or str(values.get("swap_long")).strip() == "":
                    raise ValueError("Current Exness swap_long value is unavailable.")
                if values.get("swap_short") is None or str(values.get("swap_short")).strip() == "":
                    raise ValueError("Current Exness swap_short value is unavailable.")
                result = calibrate_swap_units(
                    symbol=symbol,
                    calculator_symbol=calculator_symbol,
                    swap_long=values.get("swap_long"),
                    swap_short=values.get("swap_short"),
                    pip_value_usd=q["pip_value_usd"][0],
                    calculator_swap_long_usd=q["calculator_swap_long_usd"][0],
                    calculator_swap_short_usd=q["calculator_swap_short_usd"][0],
                    calculator_checked_at=q["calculator_checked_at"][0],
                )
                result["api_conditions_source"] = "fresh account-scoped Exness instrument conditions"
                result["account_currency"] = "USD"
                result["credentials_exposed"] = False
                self.respond(200, result)
            except ValueError as exc:
                self.respond(400, {
                    "status": "INVALID_INPUT", "error": str(exc),
                    "decision": "NO TRADE", "trade_execution": "disabled",
                    "orders_placed": False, "credentials_exposed": False,
                })
            except (ExnessAPIError, ExnessMarketDataError):
                self.respond(503, {
                    "status": "SWAP_CALIBRATION_UNAVAILABLE",
                    "decision": "NO TRADE", "trade_execution": "disabled",
                    "orders_placed": False, "credentials_exposed": False,
                })
            except Exception:
                self.respond(503, {
                    "status": "SWAP_CALIBRATION_UNAVAILABLE",
                    "decision": "NO TRADE", "trade_execution": "disabled",
                    "orders_placed": False, "credentials_exposed": False,
                })
            return
        if parsed.path == "/exness-jpy-usd-conversion":
            q = parse_qs(parsed.query)
            try:
                amount_values = q.get("amount_jpy")
                if not amount_values:
                    self.respond(400, {
                        "status": "INVALID_INPUT",
                        "error": "amount_jpy is required; use a signed JPY P/L amount.",
                        "decision": "NO TRADE",
                        "trade_execution": "disabled",
                        "orders_placed": False,
                    })
                    return
                amount_jpy = float(amount_values[0])
                tick = read_live_tick(ExnessReadOnlyClient.from_env(), "USDJPY")
                result = convert_jpy_to_usd(
                    amount_jpy,
                    usd_jpy_bid=tick["bid"],
                    usd_jpy_ask=tick["ask"],
                    quote_verified=bool(tick.get("broker_quote_verified") and tick.get("fresh")),
                )
                result.update({
                    "status": result["status"],
                    "conversion_quote": {
                        "symbol": "USDJPY",
                        "bid": tick["bid"],
                        "ask": tick["ask"],
                        "timestamp": tick["timestamp"],
                        "age_seconds": tick["age_seconds"],
                        "source": tick["source"],
                    },
                    "credentials_exposed": False,
                })
                self.respond(200, result)
            except ValueError as exc:
                self.respond(400, {"status": "INVALID_INPUT", "error": str(exc),
                                   "decision": "NO TRADE", "trade_execution": "disabled",
                                   "orders_placed": False, "credentials_exposed": False})
            except (ExnessAPIError, ExnessMarketDataError):
                self.respond(503, {"status": "CONVERSION_QUOTE_UNAVAILABLE",
                                   "decision": "NO TRADE", "trade_execution": "disabled",
                                   "orders_placed": False, "credentials_exposed": False})
            except Exception:
                self.respond(503, {"status": "CONVERSION_UNAVAILABLE",
                                   "decision": "NO TRADE", "trade_execution": "disabled",
                                   "orders_placed": False, "credentials_exposed": False})
            return
        if parsed.path == "/exness-market-data":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["BTCUSD"])[0].upper()
            try:
                result = read_market_snapshot(ExnessReadOnlyClient.from_env(), symbol)
                self.respond(200, result)
            except ValueError as exc:
                self.respond(400, {
                    "error": str(exc),
                    "decision": "NO TRADE",
                    "trade_execution": "disabled",
                    "orders_placed": False,
                    "credentials_exposed": False,
                })
            except (ExnessAPIError, ExnessMarketDataError):
                self.respond(503, {
                    "status": "MARKET_DATA_UNAVAILABLE",
                    "symbol": symbol,
                    "decision": "NO TRADE",
                    "broker_quote_verified": False,
                    "contract_spec_verified": False,
                    "trade_execution": "disabled",
                    "orders_placed": False,
                    "credentials_exposed": False,
                })
            except Exception:
                self.respond(503, {
                    "status": "MARKET_DATA_UNAVAILABLE",
                    "symbol": symbol,
                    "decision": "NO TRADE",
                    "broker_quote_verified": False,
                    "contract_spec_verified": False,
                    "trade_execution": "disabled",
                    "orders_placed": False,
                    "credentials_exposed": False,
                })
            return
        if parsed.path == "/broker-readiness":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["BTCUSD"])[0].upper()
            try:
                self.respond(200, broker_readiness_diagnostics(symbol))
            except ValueError as exc:
                self.respond(400, {"error": str(exc), "decision": "NO TRADE",
                                   "trade_execution": "disabled", "orders_placed": False})
            except Exception:
                self.respond(503, {"error": "broker_readiness_unavailable",
                                   "decision": "NO TRADE", "trade_execution": "disabled",
                                   "orders_placed": False})
            return
        if parsed.path == "/market-intelligence":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["BTCUSD"])[0].upper()
            try:
                self.respond(200, market_intelligence(symbol))
            except ValueError as exc:
                self.respond(400, {"error":str(exc),"trade_execution":"disabled"})
            return
        if parsed.path == "/forward-test/report":
            self.respond(200, forward_test_report())
            return
        if parsed.path == "/kronos-forecast":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["BTCUSD"])[0].upper()
            if symbol not in ("XAUUSDT", "XAUUSD", "BTCUSD", "EURUSD", "GBPUSD", "USDJPY"):
                self.respond(400, {"status": "INVALID_INPUT", "symbol": symbol,
                    "error": "Use XAUUSDT, XAUUSD, BTCUSD, EURUSD, GBPUSD or USDJPY.",
                    "decision": "WAIT", "trade_execution": "disabled", "orders_placed": False})
                return
            if not os.environ.get("KRONOS_SERVICE_URL", "").strip():
                self.respond(200, {
                    "status": "NOT_CONFIGURED", "symbol": symbol, "model": "Kronos-mini",
                    "integration": "optional_isolated_research_sidecar",
                    "forecast_used_for_signal": False, "decision": "WAIT",
                    "trade_execution": "disabled", "orders_placed": False,
                    "next_step": "Deploy the separate kronos_service and set KRONOS_SERVICE_URL to its private Railway URL."
                })
                return
            try:
                if symbol == "BTCUSD":
                    history = fetch_crypto_history(symbol, "5m", 200)
                    if history.get("data_quality") != "PASS":
                        raise RuntimeError("Independent cross-venue BTC 5m reference history failed its quality gate.")
                    candles = history["candles"]
                    provider = _public_crypto_provider_label(history)
                else:
                    candles, provider = fetch_candles(symbol, "5m")
                    now = datetime.now(timezone.utc)
                    closed = []
                    for candle in candles:
                        stamp = datetime.fromisoformat(str(candle["time"]).replace("Z", "+00:00"))
                        if stamp.tzinfo is None or stamp.utcoffset() is None:
                            raise ValueError("Public candle timestamps must be timezone-aware.")
                        if stamp.astimezone(timezone.utc).timestamp() + 300 <= now.timestamp():
                            closed.append(candle)
                    candles = closed
                if len(candles) < 55:
                    raise RuntimeError("Fewer than 55 confirmed closed 5m public-reference candles are available.")
                result = request_kronos_forecast(symbol, candles, interval="5m")
                result.update({
                    "symbol": symbol, "provider": provider,
                    "analysis_only": True, "broker_access": "not_used",
                    "warning": "Kronos output is a model projection, not a calibrated probability, BUY/SELL signal, Exness quote, or trade approval."
                })
                if result.get("status") == "FORECAST_ONLY":
                    research = assess_research_confluence(candles, result)
                    result["research_intelligence"] = research
                    result["decision"] = research.get("decision", "NO_VALID_SETUP")
                    result["signal_status"] = research.get("signal_status", "NO_VALID_SETUP")
                    result["trade_plan"] = research.get("trade_plan")
                    result["analysis_only"] = True
                    result["trade_execution"] = "disabled"
                    result["orders_placed"] = False
                status_code = 200 if result.get("status") == "FORECAST_ONLY" else 503
                self.respond(status_code, result)
            except ValueError as exc:
                self.respond(400, {"status": "INVALID_INPUT", "symbol": symbol,
                    "error": str(exc)[:180], "decision": "WAIT",
                    "trade_execution": "disabled", "orders_placed": False})
            except Exception:
                self.respond(503, {"status": "REFERENCE_OR_MODEL_UNAVAILABLE",
                    "symbol": symbol, "decision": "WAIT",
                    "trade_execution": "disabled", "orders_placed": False,
                    "broker_access": "not_used"})
            return
        if parsed.path == "/forex-intelligence":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["EURUSD"])[0].upper()
            try:
                result = analyze_forex_opportunity(symbol)
                self.respond(200, result)
            except ValueError as exc:
                self.respond(400, {"status": "INVALID_INPUT", "symbol": symbol,
                    "decision": "WAIT", "error": str(exc)[:180],
                    "trade_execution": "disabled", "orders_placed": False})
            except Exception:
                self.respond(503, {"status": "REFERENCE_DATA_UNAVAILABLE",
                    "symbol": symbol, "decision": "WAIT",
                    "error": "Forex public-reference analysis unavailable or failed quality checks.",
                    "trade_execution": "disabled", "orders_placed": False,
                    "exness_access": "not_used"})
            return
        if parsed.path == "/smc-ict-research":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["XAUUSD"])[0].strip().upper()
            try:
                result = run_smc_ict_research(symbol)
                self.respond(200, result)
            except ValueError as exc:
                self.respond(400, {"status": "INVALID_INPUT", "error": str(exc)[:180],
                    "decision": "WAIT", "execution": "DISABLED", "orders_placed": False})
            except Exception:
                self.respond(503, {"status": "SOURCE_UNAVAILABLE", "symbol": symbol,
                    "decision": "WAIT", "execution": "DISABLED", "orders_placed": False,
                    "error": "SMC/ICT reference candles unavailable or failed quality checks."})
            return
        if parsed.path == "/full-system-scan":
            q = parse_qs(parsed.query)
            raw_symbols = q.get("symbols", [None])[0]
            if raw_symbols:
                symbols = [item.strip().upper() for item in raw_symbols.split(",") if item.strip()]
            else:
                symbols = [q.get("symbol", ["EURUSD"])[0].strip().upper()]
            try:
                result = build_full_system_scan(symbols)
                self.respond(200, result)
            except ValueError as exc:
                self.respond(400, {
                    "status": "INVALID_INPUT", "error": str(exc)[:180],
                    "decision": "WAIT", "trade_execution": "disabled", "orders_placed": False,
                })
            except Exception:
                self.respond(503, {
                    "status": "SCAN_UNAVAILABLE", "decision": "WAIT",
                    "trade_execution": "disabled", "orders_placed": False,
                    "exness_access": "not_used",
                })
            return
        if parsed.path == "/aurix-rsi-variant-research":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["EURUSD"])[0].strip().upper()
            try:
                folds = int(q.get("folds", ["4"])[0])
                max_hold_bars = int(q.get("max_hold_bars", ["24"])[0])
                providers = {}
                def public_history_loader(requested_symbol, interval):
                    if requested_symbol in ("BTCUSD", "ETHUSD"):
                        history = fetch_crypto_history(requested_symbol, interval, 200)
                        if history.get("data_quality") != "PASS":
                            diagnostic = {
                                "symbol": requested_symbol, "interval": interval,
                                "common_closed_bars": history.get("common_closed_bars"),
                                "selected_source_venues": history.get("selected_source_venues"),
                                "available_source_count": history.get("available_source_count"),
                                "missing_interval_count": history.get("missing_interval_count"),
                                "latest_bar_age_seconds": history.get("latest_bar_age_seconds"),
                                "max_close_dispersion_pct": history.get("max_close_dispersion_pct"),
                                "source_errors": history.get("source_errors", []),
                            }
                            raise RuntimeError("Cross-venue public history failed quality checks: " + json.dumps(diagnostic, sort_keys=True)[:1400])
                        return history["candles"], _public_crypto_provider_label(history)
                    return fetch_candles(requested_symbol, interval)
                frames = {}
                for interval, _seconds in TIMEFRAMES:
                    if symbol == "XAUUSDT" and interval == "4h":
                        candles, provider = public_history_loader(symbol, interval)
                    else:
                        candles, provider = _load_timeframe_candles(symbol, interval, public_history_loader)
                    frames[interval] = candles
                    providers[interval] = provider
                result = run_aurix_rsi_variant_research(
                    frames, symbol=symbol, folds=folds, max_hold_bars=max_hold_bars,
                    as_of=datetime.now(timezone.utc))
                result["providers"] = providers
                result["data_source_notice"] = "Research-only public reference data. Production rules remain unchanged; no broker or order access."
                self.respond(200, result)
            except ValueError as exc:
                self.respond(400, {"status": "INVALID_RESEARCH_INPUT", "symbol": symbol,
                    "error": str(exc)[:200], "decision": "NO TRADE",
                    "research_only": True, "trade_execution": "disabled", "orders_placed": False})
            except Exception as exc:
                self.respond(503, {"status": "RESEARCH_DATA_UNAVAILABLE", "symbol": symbol,
                    "error": str(exc)[:200], "decision": "NO TRADE",
                    "research_only": True, "trade_execution": "disabled", "orders_placed": False})
            return
        if parsed.path == "/aurix-historical-replay":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["EURUSD"])[0].strip().upper()
            try:
                folds = int(q.get("folds", ["4"])[0])
                max_hold_bars = int(q.get("max_hold_bars", ["24"])[0])
                providers = {}
                def public_history_loader(requested_symbol, interval):
                    if requested_symbol in ("BTCUSD", "ETHUSD"):
                        history = fetch_crypto_history(requested_symbol, interval, 200)
                        if history.get("data_quality") != "PASS":
                            diagnostic = {
                                "symbol": requested_symbol, "interval": interval,
                                "common_closed_bars": history.get("common_closed_bars"),
                                "selected_source_venues": history.get("selected_source_venues"),
                                "available_source_count": history.get("available_source_count"),
                                "missing_interval_count": history.get("missing_interval_count"),
                                "latest_bar_age_seconds": history.get("latest_bar_age_seconds"),
                                "max_close_dispersion_pct": history.get("max_close_dispersion_pct"),
                                "source_errors": history.get("source_errors", []),
                            }
                            raise RuntimeError("Cross-venue public history failed quality checks: " + json.dumps(diagnostic, sort_keys=True)[:1400])
                        return history["candles"], _public_crypto_provider_label(history)
                    return fetch_candles(requested_symbol, interval)
                frames = {}
                for interval, _seconds in TIMEFRAMES:
                    if symbol == "XAUUSDT" and interval == "4h":
                        candles, provider = public_history_loader(symbol, interval)
                    else:
                        candles, provider = _load_timeframe_candles(symbol, interval, public_history_loader)
                    frames[interval] = candles
                    providers[interval] = provider
                result = run_aurix_replay(frames, symbol=symbol, folds=folds, max_hold_bars=max_hold_bars, as_of=datetime.now(timezone.utc))
                result["providers"] = providers
                result["data_source_notice"] = "Public reference data only. This route does not access Exness, broker credentials, order APIs or account state."
                self.respond(200, result)
            except ValueError as exc:
                self.respond(400, {"status": "INVALID_REPLAY_INPUT", "symbol": symbol, "error": str(exc)[:200], "decision": "NO TRADE", "trade_execution": "disabled", "orders_placed": False})
            except Exception as exc:
                self.respond(503, {"status": "REPLAY_DATA_UNAVAILABLE", "symbol": symbol, "error": str(exc)[:200], "decision": "NO TRADE", "trade_execution": "disabled", "orders_placed": False})
            return
        if parsed.path == "/signal-quality":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["BTCUSD"])[0].upper()
            try:
                # BTC/ETH use aligned public spot history from independent venues.
                # This route intentionally never instantiates or accesses Exness.
                if symbol in ("BTCUSD", "ETHUSD"):
                    def public_crypto_loader(requested_symbol, interval):
                        history = fetch_crypto_history(requested_symbol, interval, 200)
                        if history.get("data_quality") != "PASS":
                            raise RuntimeError(
                                "Cross-venue public history failed quality checks: "
                                + "bars=" + str(history.get("common_closed_bars"))
                                + ", sources=" + str(history.get("source_count"))
                                + ", gaps_discarded=" + str(history.get("missing_interval_count"))
                                + ", latest_age_seconds=" + str(history.get("latest_bar_age_seconds"))
                                + ", dispersion_pct=" + str(history.get("max_close_dispersion_pct"))
                            )
                        return history["candles"], _public_crypto_provider_label(history)
                    public_crypto_loader.returns_closed_candles = True
                    analysis = multi_timeframe_analysis(symbol, candle_loader=public_crypto_loader)
                else:
                    analysis = multi_timeframe_analysis(symbol)
                result = grade_signal_quality(analysis, broker_quote_verified=False, contract_spec_verified=False)
                result.update({
                    "symbol": symbol, "as_of": analysis.get("as_of"),
                    "timeframes": analysis.get("timeframes", {}),
                    "timeframe_errors": analysis.get("timeframe_errors", {}),
                    "alignment": analysis.get("alignment", {}),
                    "risk_gate": {"status": "NOT_CHECKED", "reason": "Broker was intentionally not accessed."},
                    "broker_verification": {"quote_verified": False, "contract_spec_verified": False,
                        "source": "NOT_ACCESSED_BY_DESIGN", "fees_verified": False,
                        "swap_costs_verified": False, "slippage_costs_verified": False,
                        "risk_budget_verified": False,
                        "error": "No broker account or quote was accessed. Levels are public-reference research only."},
                    "trade_execution": "disabled", "orders_placed": False,
                    "warning": "Public-reference analysis only. Candidate entry/SL/TP levels are indicative and are not Exness prices, verified executable quotes, or a trade approval."
                })
                self.respond(200, result)
            except ValueError as exc:
                self.respond(400, {"symbol": symbol, "signal": "WAIT", "quality_status": "INVALID_INPUT", "reasons": [str(exc)], "trade_execution": "disabled", "orders_placed": False})
            except Exception:
                self.respond(503, {"symbol": symbol, "signal": "WAIT", "quality_status": "ANALYSIS_UNAVAILABLE", "reasons": ["Public-reference analysis is unavailable."], "trade_execution": "disabled", "orders_placed": False})
            return
        if parsed.path == "/multi-timeframe":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["BTCUSD"])[0].upper()
            try:
                client = ExnessReadOnlyClient.from_env()
                analysis = multi_timeframe_analysis(
                    symbol, candle_loader=build_exness_candle_loader(client)
                )
                self.respond(200, analysis)
            except ValueError as exc:
                self.respond(400, {"error":str(exc),"trade_execution":"disabled"})
            except Exception as exc:
                self.respond(503, {"error":"multi_timeframe_data_unavailable","detail":str(exc),
                                   "trade_execution":"disabled"})
            return
        if parsed.path == "/cost-audit":
            q = parse_qs(parsed.query)
            required = ("symbol", "side", "entry", "stop", "lots", "contract_size",
                        "spread_cost_usd", "commission_cost_usd",
                        "slippage_reserve_usd", "financing_reserve_usd")
            missing = [key for key in required if key not in q]
            if missing:
                self.respond(400, {
                    "error": "missing_required_cost_audit_inputs",
                    "missing": missing,
                    "note": "Provide the proposed entry/stop, broker-matched lots/contract size and conservative round-trip USD cost estimates. No defaults are guessed."
                })
                return
            try:
                symbol = q["symbol"][0].upper()
                conversion_quote = None
                if symbol in ("USDJPY", "GBPJPY"):
                    # Never accept a caller-supplied verification flag or FX rate.
                    # Retrieve the conversion quote directly from the read-only Exness stream.
                    conversion_quote = read_live_tick(ExnessReadOnlyClient.from_env(), "USDJPY")
                result = audit_trade_costs(
                    symbol=symbol, side=q["side"][0],
                    entry=q["entry"][0], stop=q["stop"][0],
                    lots=q["lots"][0], contract_size=q["contract_size"][0],
                    spread_cost_usd=q["spread_cost_usd"][0],
                    commission_cost_usd=q["commission_cost_usd"][0],
                    slippage_reserve_usd=q["slippage_reserve_usd"][0],
                    financing_reserve_usd=q["financing_reserve_usd"][0],
                    conversion_quote=conversion_quote)
                self.respond(200, result)
            except ValueError as exc:
                self.respond(400, {"error": str(exc), "decision": "NO TRADE",
                                   "manual_only": True, "orders_placed": False})
            except Exception as exc:
                self.respond(503, {"error": "cost_audit_unavailable",
                                   "detail": str(exc), "decision": "NO TRADE",
                                   "manual_only": True, "orders_placed": False})
            return
        if parsed.path == "/multi-market-risk-report":
            q = parse_qs(parsed.query)
            interval = q.get("interval", ["1h"])[0].lower()
            days = int(q.get("days", ["30"])[0])
            timeframe_map = {"1m":"M1","5m":"M5","15m":"M15","30m":"M30",
                             "1h":"H1","2h":"H2","4h":"H4","1d":"D1"}
            if interval not in timeframe_map:
                self.respond(400, {"error":"unsupported_interval",
                                   "allowed_intervals":list(timeframe_map),
                                   "trade_execution":"disabled","orders_placed":False})
                return
            if not 7 <= days <= 90:
                self.respond(400, {"error":"days_must_be_between_7_and_90",
                                   "trade_execution":"disabled","orders_placed":False})
                return
            try:
                client = ExnessReadOnlyClient.from_env()
                from datetime import timedelta
                end = datetime.now(timezone.utc)
                start = end - timedelta(days=days)
                timeframe = timeframe_map[interval]
                symbols = ("BTCUSD", "XAUUSD", "EURUSD", "USDJPY", "GBPJPY")
                market_cache = {}
                reports = []
                risk_cap = configured_risk_cap_usd()
                for symbol in symbols:
                    try:
                        conditions = read_instrument_conditions(client, symbol)
                        values = conditions.get("values", {})
                        if not conditions.get("contract_spec_verified"):
                            raise ValueError("Exness contract specification is not verified.")
                        min_lots = float(values.get("volume_min") or 0)
                        contract_size = float(values.get("contract_size") or 0)
                        if min_lots <= 0 or contract_size <= 0:
                            raise ValueError("Exness minimum volume or contract size is unavailable.")
                        if symbol not in market_cache:
                            market_cache[symbol] = read_historical_candles(
                                client, symbol, timeframe, start.isoformat(), end.isoformat(),
                                price_type="both", max_total_candles=5000)
                        market = market_cache[symbol]
                        broker_candles = market["candles"]
                        if len(broker_candles) < 160:
                            reports.append({
                                "symbol":symbol, "status":"INSUFFICIENT_HISTORICAL_CANDLES",
                                "source_candles":len(broker_candles), "required_candles":160,
                                "shortfall":160-len(broker_candles),
                                "trade_mode":values.get("trade_mode"),
                                "decision":"NO TRADE"})
                            continue
                        mid_candles = [{"time":c["time"],
                            **{field:(float(c["bid"][field])+float(c["ask"][field]))/2
                               for field in ("open","high","low","close")}}
                            for c in broker_candles]
                        conversion_quotes = None
                        if symbol in ("USDJPY", "GBPJPY"):
                            if "USDJPY" not in market_cache:
                                market_cache["USDJPY"] = read_historical_candles(
                                    client, "USDJPY", timeframe, start.isoformat(), end.isoformat(),
                                    price_type="both", max_total_candles=5000)
                            fx_by_time = {c["time"]:c for c in market_cache["USDJPY"]["candles"]}
                            conversion_quotes = []
                            for candle in broker_candles:
                                quote = fx_by_time.get(candle["time"])
                                if quote is None:
                                    raise ValueError("Missing timestamp-matched USDJPY conversion candle.")
                                conversion_quotes.append({
                                    "time":candle["time"],
                                    "bid":float(quote["bid"]["close"]),
                                    "ask":float(quote["ask"]["close"]),
                                    "bid_low":float(quote["bid"]["low"]),
                                    "ask_high":float(quote["ask"]["high"]),
                                })
                        # Fixed, predeclared stop-distance sensitivity. This is diagnostic only:
                        # no multiplier is selected or promoted as a trading recommendation.
                        stop_multipliers = (0.5, 0.75, 1.0, 1.25, 1.5)
                        sensitivity = []
                        result = None
                        for stop_multiplier in stop_multipliers:
                            candidate = run_backtest(
                                mid_candles, symbol=symbol, interval=interval,
                                lots=min_lots, contract_size=contract_size, min_lots=min_lots,
                                spread_cost_usd=0, commission_cost_usd=0,
                                slippage_reserve_usd=0, financing_reserve_usd=0,
                                max_loss_usd=risk_cap, stop_atr=stop_multiplier,
                                historical_usdjpy_quotes=conversion_quotes,
                                bid_ask_candles=broker_candles)
                            candidate_diagnostics = candidate.get("signal_diagnostics", {})
                            candidate_train = candidate_diagnostics.get("train", {}).get(
                                "minimum_volume_feasibility", {})
                            candidate_oos = candidate_diagnostics.get("out_of_sample", {}).get(
                                "minimum_volume_feasibility", {})
                            sensitivity.append({
                                "stop_atr":stop_multiplier,
                                "train":candidate_train,
                                "out_of_sample":candidate_oos,
                                "sensitivity_only":True,
                                "not_a_trade_recommendation":True,
                            })
                            if stop_multiplier == 1.5:
                                result = candidate
                        if result is None:
                            raise ValueError("Baseline 1.5 ATR sensitivity result was not produced.")
                        execution_cost_profile = build_execution_cost_profile(
                            symbol=symbol, bid_ask_candles=broker_candles,
                            contract_size=contract_size, lots=min_lots,
                            conversion_quotes=conversion_quotes)
                        slippage_risk_stress = []
                        for scenario in execution_cost_profile["slippage_stress_scenarios"]:
                            stressed = run_backtest(
                                mid_candles, symbol=symbol, interval=interval,
                                lots=min_lots, contract_size=contract_size, min_lots=min_lots,
                                spread_cost_usd=0, commission_cost_usd=0,
                                slippage_reserve_usd=scenario["hypothetical_round_trip_slippage_reserve_usd"],
                                financing_reserve_usd=0, max_loss_usd=risk_cap,
                                stop_atr=1.5, historical_usdjpy_quotes=conversion_quotes,
                                bid_ask_candles=broker_candles)
                            stressed_diag = stressed.get("signal_diagnostics", {})
                            slippage_risk_stress.append({
                                "adverse_slippage_per_fill_as_p95_spread_multiple":
                                    scenario["adverse_slippage_per_fill_as_p95_spread_multiple"],
                                "hypothetical_round_trip_slippage_reserve_usd":
                                    scenario["hypothetical_round_trip_slippage_reserve_usd"],
                                "train": stressed_diag.get("train", {}).get("minimum_volume_feasibility", {}),
                                "out_of_sample": stressed_diag.get("out_of_sample", {}).get("minimum_volume_feasibility", {}),
                                "sensitivity_only": True,
                                "not_a_bound_or_guarantee": True,
                            })
                        execution_cost_profile["risk_feasibility_stress"] = slippage_risk_stress
                        execution_cost_profile["fixed_signal_combined_cost_sensitivity"] = (
                            build_fixed_signal_cost_sensitivity(
                                candles=mid_candles,
                                bid_ask_candles=broker_candles,
                                symbol=symbol,
                                lots=min_lots,
                                contract_size=contract_size,
                                risk_cap_usd=risk_cap,
                                slippage_scenarios=execution_cost_profile["slippage_stress_scenarios"],
                                conversion_quotes=conversion_quotes,
                            )
                        )
                        execution_cost_profile["swap_schedule_audit"] = audit_swap_schedule(
                            symbol=symbol,
                            swap_multipliers=values.get("swap_multipliers"),
                        )
                        execution_cost_profile["swap_unit_status"] = "UNVERIFIED_UNDOCUMENTED"
                        execution_cost_profile["swap_unit_note"] = (
                            "No swap conversion is applied: the Exness instrument-conditions API response "
                            "does not document the units of swap_long/swap_short."
                        )
                        if symbol in ("EURUSD", "USDJPY"):
                            try:
                                walk_forward_validation = run_walk_forward(
                                    mid_candles, symbol=symbol, interval=interval,
                                    lots=min_lots, contract_size=contract_size, min_lots=min_lots,
                                    spread_cost_usd=0, commission_cost_usd=0,
                                    slippage_reserve_usd=0, financing_reserve_usd=0,
                                    max_loss_usd=risk_cap, stop_atr=1.5,
                                    historical_usdjpy_quotes=conversion_quotes,
                                    bid_ask_candles=broker_candles, folds=4,
                                    initial_train_fraction=0.50,
                                )
                            except Exception as walk_forward_error:
                                walk_forward_validation = {
                                    "status":"WALK_FORWARD_UNAVAILABLE",
                                    "error":str(walk_forward_error)[:180],
                                    "decision":"NO TRADE", "trade_execution":"disabled",
                                    "orders_placed":False,
                                }
                        else:
                            walk_forward_validation = {
                                "status":"NOT_RUN_BY_RESEARCH_PRIORITY",
                                "reason":"Initial walk-forward validation is scoped to EURUSD and USDJPY.",
                                "decision":"NO TRADE", "trade_execution":"disabled",
                                "orders_placed":False,
                            }
                        diagnostics = result.get("signal_diagnostics", {})
                        train = diagnostics.get("train", {}).get("minimum_volume_feasibility", {})
                        oos = diagnostics.get("out_of_sample", {}).get("minimum_volume_feasibility", {})
                        statuses = (train.get("status"), oos.get("status"))
                        if "MIN_VOLUME_EXCEEDS_RISK_BUDGET" in statuses:
                            feasibility_status = "MIN_VOLUME_EXCEEDS_RISK_BUDGET"
                        elif statuses == ("MIN_VOLUME_WITHIN_RISK_BUDGET",
                                          "MIN_VOLUME_WITHIN_RISK_BUDGET"):
                            feasibility_status = "MIN_VOLUME_WITHIN_RISK_BUDGET"
                        else:
                            feasibility_status = "INSUFFICIENT_SIGNALS_OR_MIXED"

                        # Explicit blockers explain why the full execution-cost
                        # risk gate cannot pass for this assessed market.
                        risk_verification_blockers = []
                        if not conditions.get("fees_verified", False):
                            risk_verification_blockers.append("COMMISSION_COST_NOT_VERIFIED")
                        if not conditions.get("swap_costs_verified", False):
                            risk_verification_blockers.append("SWAP_UNITS_OR_CONVERSION_NOT_VERIFIED")
                        if not conditions.get("slippage_costs_verified", False):
                            risk_verification_blockers.append("SLIPPAGE_NOT_BOUNDED")
                        if not conditions.get("risk_budget_verified", False):
                            risk_verification_blockers.append("FULL_EXECUTION_COST_RISK_BUDGET_NOT_VERIFIED")
                        if feasibility_status == "MIN_VOLUME_EXCEEDS_RISK_BUDGET":
                            risk_verification_blockers.append("BROKER_MINIMUM_VOLUME_EXCEEDS_RISK_CAP")
                        elif feasibility_status == "INSUFFICIENT_SIGNALS_OR_MIXED":
                            risk_verification_blockers.append("HISTORICAL_SIGNAL_FEASIBILITY_INCOMPLETE")
                        broker_availability = classify_broker_availability(values.get("trade_mode"))
                        reports.append({
                            "symbol":symbol, "status":"ASSESSED",
                            "risk_feasibility_status":feasibility_status,
                            "market_status_at_snapshot":values.get("trade_mode"),
                            "broker_availability":broker_availability,
                            "broker_minimum_lots":min_lots,
                            "contract_size":contract_size,
                            "contract_spec_verified":True,
                            "source_candles":len(broker_candles),
                            "train":train, "out_of_sample":oos,
                            "execution_cost_profile":execution_cost_profile,
                            "stop_distance_sensitivity":sensitivity,
                            "walk_forward_validation":walk_forward_validation,
                            "sensitivity_disclaimer":"Alternative ATR stop distances are research-only diagnostics. They are not optimized, validated, or recommended; all runs retain the $0.50 hard cap and zero-cost placeholders.",
                            "risk_verification_blockers":risk_verification_blockers,
                            "cost_verification":{
                                "commission_verified":conditions.get("fees_verified",False),
                                "swap_verified":conditions.get("swap_costs_verified",False),
                                "slippage_verified":conditions.get("slippage_costs_verified",False),
                                "risk_budget_verified":conditions.get("risk_budget_verified",False),
                                "zero_cost_inputs_are_placeholders":True,
                            },
                            "decision":"NO TRADE",
                        })
                    except Exception as exc:
                        reports.append({
                            "symbol":symbol, "status":"DATA_UNAVAILABLE",
                            "error":str(exc)[:180], "decision":"NO TRADE"})
                self.respond(200, {
                    "status":"MULTI_MARKET_RISK_REPORT",
                    "generated_at":datetime.now(timezone.utc).isoformat(),
                    "interval":interval, "source_timeframe":timeframe,
                    "requested_days":days, "risk_cap_usd":risk_cap,
                    "markets":reports,
                    "summary":{
                        "markets_requested":len(symbols),
                        "markets_assessed":sum(1 for item in reports if item.get("status")=="ASSESSED"),
                        "markets_with_data_errors":sum(1 for item in reports if item.get("status")=="DATA_UNAVAILABLE"),
                        "markets_with_insufficient_history":sum(1 for item in reports if item.get("status")=="INSUFFICIENT_HISTORICAL_CANDLES"),
                        "markets_exceeding_risk_budget":sum(1 for item in reports if item.get("risk_feasibility_status")=="MIN_VOLUME_EXCEEDS_RISK_BUDGET"),
                        "broker_reports_enabled":sum(1 for item in reports if item.get("broker_availability", {}).get("status")=="BROKER reports ENABLED"),
                        "broker_reports_disabled":sum(1 for item in reports if item.get("broker_availability", {}).get("status")=="BROKER reports DISABLED"),
                        "broker_availability_unknown":sum(1 for item in reports if item.get("broker_availability", {}).get("status")=="AVAILABILITY UNKNOWN"),
                    },
                    "research_status":"RESEARCH_ONLY",
                    "decision":"NO TRADE",
                    "trade_execution":"disabled",
                    "manual_only":True,
                    "orders_placed":False,
                    "credentials_exposed":False,
                })
            except Exception as exc:
                self.respond(503, {"status":"MULTI_MARKET_RISK_REPORT_UNAVAILABLE",
                                   "error":str(exc)[:180], "decision":"NO TRADE",
                                   "trade_execution":"disabled","orders_placed":False,
                                   "credentials_exposed":False})
            return
        if parsed.path == "/backtest":
            q = parse_qs(parsed.query)
            required = ("lots", "contract_size", "commission_cost_usd",
                        "slippage_reserve_usd", "financing_reserve_usd")
            source = q.get("source", ["reference"])[0].lower()
            if source not in ("reference", "exness", "free_crypto"):
                self.respond(400, {"error":"source_must_be_reference_exness_or_free_crypto",
                                   "trade_execution":"disabled"})
                return
            if source in ("reference", "free_crypto"):
                required = required + ("spread_cost_usd",)
            missing = [key for key in required if key not in q]
            if missing:
                self.respond(400, {"error":"missing_required_cost_or_contract_inputs",
                                   "missing":missing,
                                   "note":"Exness two-sided mode models spread in bid/ask fills; do not add a separate spread charge. Commission, slippage and financing reserves remain explicit."})
                return
            symbol = q.get("symbol", ["BTCUSD"])[0].upper()
            interval = q.get("interval", ["1h"])[0].lower()
            try:
                if source == "exness":
                    timeframe_map = {"1m":"M1","5m":"M5","15m":"M15","30m":"M30",
                                     "1h":"H1","2h":"H2","4h":"H4","1d":"D1"}
                    if interval not in timeframe_map:
                        raise ValueError("Exness historical backtest interval must be one of 1m, 5m, 15m, 30m, 1h, 2h, 4h or 1d.")
                    days = int(q.get("days", ["30"])[0])
                    if not 7 <= days <= 90:
                        raise ValueError("Exness historical backtest days must be from 7 to 90.")
                    client = ExnessReadOnlyClient.from_env()
                    instrument_conditions = read_instrument_conditions(client, symbol)
                    condition_values = instrument_conditions.get("values", {})
                    if not instrument_conditions.get("contract_spec_verified"):
                        raise ValueError("Verified Exness contract specifications are required for minimum-volume risk assessment.")
                    broker_min_lots = float(condition_values.get("volume_min") or 0)
                    broker_contract_size = float(condition_values.get("contract_size") or 0)
                    if broker_min_lots <= 0 or broker_contract_size <= 0:
                        raise ValueError("Exness minimum volume or contract size is unavailable.")
                    requested_contract_size = float(q["contract_size"][0])
                    if abs(requested_contract_size - broker_contract_size) > max(1e-10, broker_contract_size * 1e-8):
                        raise ValueError("contract_size does not match the verified Exness instrument specification.")
                    from datetime import timedelta
                    end = datetime.now(timezone.utc)
                    start = end - timedelta(days=days)
                    timeframe = timeframe_map[interval]
                    market = read_historical_candles(client, symbol, timeframe, start.isoformat(),
                                                     end.isoformat(), price_type="both",
                                                     max_total_candles=5000)
                    broker_candles = market["candles"]
                    if len(broker_candles) < 160:
                        candle_times = [
                            candle.get("time") for candle in broker_candles
                            if isinstance(candle, dict) and isinstance(candle.get("time"), str)
                        ]
                        self.respond(400, {
                            "status": "INSUFFICIENT_HISTORICAL_CANDLES",
                            "error": "At least 160 candles are required for warmup and holdout.",
                            "symbol": symbol,
                            "interval": interval,
                            "source_timeframe": timeframe,
                            "requested_days": days,
                            "requested_from": start.isoformat(),
                            "requested_to_exclusive": end.isoformat(),
                            "source_candles": len(broker_candles),
                            "required_candles": 160,
                            "shortfall": 160 - len(broker_candles),
                            "oldest_candle_time": candle_times[0] if candle_times else None,
                            "latest_candle_time": candle_times[-1] if candle_times else None,
                            "complete_request": bool(market.get("complete_request")),
                            "decision": "NO TRADE",
                            "trade_execution": "disabled",
                            "orders_placed": False,
                            "credentials_exposed": False,
                        })
                        return
                    mid_candles = [{"time":c["time"],
                        **{field:(float(c["bid"][field])+float(c["ask"][field]))/2
                           for field in ("open","high","low","close")}}
                        for c in broker_candles]
                    conversion_quotes = None
                    if symbol in ("USDJPY", "GBPJPY"):
                        fx = market if symbol == "USDJPY" else read_historical_candles(
                            client, "USDJPY", timeframe, start.isoformat(), end.isoformat(),
                            price_type="both", max_total_candles=5000)
                        fx_by_time = {c["time"]:c for c in fx["candles"]}
                        conversion_quotes = []
                        for candle in broker_candles:
                            quote = fx_by_time.get(candle["time"])
                            if quote is None:
                                raise ValueError("Missing timestamp-matched Exness USDJPY conversion candle; JPY backtest blocked.")
                            conversion_quotes.append({"time":candle["time"],
                                "bid":float(quote["bid"]["close"]),
                                "ask":float(quote["ask"]["close"]),
                                "bid_low":float(quote["bid"]["low"]),
                                "ask_high":float(quote["ask"]["high"])})
                    result = run_backtest(
                        mid_candles, symbol=symbol, interval=interval,
                        lots=q["lots"][0], contract_size=broker_contract_size,
                        min_lots=broker_min_lots,
                        spread_cost_usd=0,
                        commission_cost_usd=q["commission_cost_usd"][0],
                        slippage_reserve_usd=q["slippage_reserve_usd"][0],
                        financing_reserve_usd=q["financing_reserve_usd"][0],
                        max_loss_usd=configured_risk_cap_usd(),
                        historical_usdjpy_quotes=conversion_quotes,
                        bid_ask_candles=broker_candles)
                    result["instrument_conditions"] = {
                        "contract_spec_verified": True,
                        "broker_minimum_lots": broker_min_lots,
                        "broker_contract_size": broker_contract_size,
                    }
                    result["provider"] = "Exness account-scoped historical bid/ask candles"
                    result["source_candles"] = market["count"]
                    result["source_timeframe"] = timeframe
                    result["spread_treatment"] = "embedded_in_side_correct_bid_ask_fills"
                elif source == "free_crypto":
                    if symbol not in ("BTCUSD", "ETHUSD"):
                        raise ValueError("free_crypto backtests currently support BTCUSD and ETHUSD.")
                    history_limit = int(q.get("limit", ["200"])[0])
                    if history_limit < 160:
                        raise ValueError("free_crypto backtests require at least 160 requested candles.")
                    history = fetch_crypto_history(symbol, interval, history_limit)
                    if history.get("data_quality") != "PASS":
                        self.respond(503, {
                            "status": "REFERENCE_HISTORY_QUALITY_FAILED",
                            "symbol": symbol, "interval": interval,
                            "source_count": history.get("source_count", 0),
                            "common_closed_bars": history.get("common_closed_bars", 0),
                            "source_errors": history.get("source_errors", []),
                            "decision": "NO TRADE", "trade_execution": "disabled",
                            "orders_placed": False,
                            "warning": "Cross-venue public history failed quality checks; no backtest was run.",
                        })
                        return
                    candles = history["candles"]
                    if len(candles) < 160:
                        self.respond(503, {
                            "status": "INSUFFICIENT_COMMON_CLOSED_BARS",
                            "source_candles": len(candles),
                            "required_candles": 160,
                            "decision": "NO TRADE", "trade_execution": "disabled",
                            "orders_placed": False,
                            "warning": "Not enough aligned closed public bars for warmup and chronological holdout; no backtest was run.",
                        })
                        return
                    result = run_backtest(
                        candles, symbol=symbol, interval=interval,
                        lots=q["lots"][0], contract_size=q["contract_size"][0],
                        spread_cost_usd=q["spread_cost_usd"][0],
                        commission_cost_usd=q["commission_cost_usd"][0],
                        slippage_reserve_usd=q["slippage_reserve_usd"][0],
                        financing_reserve_usd=q["financing_reserve_usd"][0],
                        max_loss_usd=configured_risk_cap_usd())
                    result["provider"] = "Binance/Coinbase/Kraken aligned public spot OHLC composite"
                    result["historical_reference"] = {
                        "status": history["data_quality"],
                        "source_count": history["source_count"],
                        "sources": history["sources"],
                        "source_errors": history["source_errors"],
                        "common_closed_bars": history["common_closed_bars"],
                        "max_close_dispersion_pct": history["max_close_dispersion_pct"],
                        "received_at": history["received_at"],
                        "quote_currency_caveat": "Binance leg is USDT-quoted; the composite is not a true USD or broker CFD price.",
                    }
                    result["source_candles"] = history["common_closed_bars"]
                else:
                    candles, provider = fetch_candles(symbol, interval)
                    result = run_backtest(
                        candles, symbol=symbol, interval=interval,
                        lots=q["lots"][0], contract_size=q["contract_size"][0],
                        spread_cost_usd=q["spread_cost_usd"][0],
                        commission_cost_usd=q["commission_cost_usd"][0],
                        slippage_reserve_usd=q["slippage_reserve_usd"][0],
                        financing_reserve_usd=q["financing_reserve_usd"][0],
                        max_loss_usd=configured_risk_cap_usd())
                    result["provider"] = provider
                self.respond(200, result)
            except ValueError as exc:
                self.respond(400, {"error":str(exc),"trade_execution":"disabled"})
            except Exception as exc:
                self.respond(503, {"error":"backtest_data_unavailable","detail":str(exc),
                                   "trade_execution":"disabled"})
            return
        if parsed.path == "/analyze":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["XAUUSD"])[0].upper()
            interval = q.get("interval", ["15m"])[0]
            try:
                self.respond(200, analyze(symbol, interval))
            except ValueError as exc:
                self.respond(400, {"error":str(exc),"trade_execution":"disabled"})
            except Exception as exc:
                self.respond(503, {"error":"market_data_unavailable","detail":str(exc),
                                   "trade_execution":"disabled"})
            return
        if parsed.path == "/tradingview/status":
            self.respond(200, tradingview_status())
            return
        self.respond(404, {"error":"not_found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/tradingview/webhook":
            expected = os.environ.get("TV_WEBHOOK_TOKEN", "").strip()
            if not expected:
                self.respond(503, {"status": "WEBHOOK_NOT_CONFIGURED",
                    "trade_execution": "disabled", "orders_placed": False})
                return
            try:
                raw_length = self.headers.get("Content-Length", "")
                length = int(raw_length)
                if length <= 0 or length > 16384:
                    raise ValueError("payload_size_invalid")
                if "application/json" not in self.headers.get("Content-Type", "").lower():
                    raise ValueError("application_json_required")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                result = ingest_tradingview_alert(payload, expected)
                self.respond(202, result)
            except PermissionError:
                self.respond(401, {"status": "UNAUTHORIZED",
                    "trade_execution": "disabled", "orders_placed": False})
            except (ValueError, json.JSONDecodeError) as exc:
                self.respond(400, {"status": "REJECTED", "reason": str(exc)[:100],
                    "trade_execution": "disabled", "orders_placed": False})
            except Exception:
                self.respond(503, {"status": "INGEST_UNAVAILABLE",
                    "trade_execution": "disabled", "orders_placed": False})
            return
        if parsed.path == "/copytrade/myfxbook/test":
            stage = "read_authorization_header"
            try:
                supplied_token = self.headers.get("Authorization", "")
                expected_token = os.environ.get("COPYTRADE_WEBHOOK_TOKEN", "")
                if not expected_token or not hmac.compare_digest(supplied_token, "Bearer " + expected_token):
                    status_code = 401 if expected_token else 503
                    heading = "TOKEN_REJECTED" if expected_token else "WEBHOOK_NOT_CONFIGURED"
                    detail = "The private webhook token was not accepted." if expected_token else "The webhook token is not configured on the service."
                else:
                    try:
                        snapshot = myfxbook_client_from_env().snapshot()
                        status_code = 200
                        heading = "LOGIN_SUCCESS"
                        detail = ("Read-only Myfxbook login succeeded. Own accounts returned: "
                                  + str(len(snapshot.get("own_accounts", [])))
                                  + ". Watched-account summaries: "
                                  + str(len(snapshot.get("watched_accounts", [])))
                                  + ". Third-party provider verification is not established.")
                    except ValueError:
                        status_code = 503
                        heading = "NOT_CONFIGURED"
                        detail = "Myfxbook credentials are not configured correctly."
                    except MyfxbookAPIError as exc:
                        status_code = 503
                        heading = "MYFXBOOK_UNAVAILABLE"
                        detail = ("Diagnostic: MyfxbookAPIError | stage=" + exc.stage
                                  + " | reason=" + exc.reason
                                  + (" | http=" + str(exc.http_status) if exc.http_status else ""))
                    except Exception as exc:
                        status_code = 503
                        heading = "MYFXBOOK_UNAVAILABLE"
                        detail = "Diagnostic: " + type(exc).__name__
            except Exception as exc:
                status_code = 400
                heading = "REQUEST_INVALID"
                safe_reason = str(exc) if isinstance(exc, ValueError) and str(exc) in {
                    "content_length_missing_or_invalid", "form_size_out_of_range",
                    "incomplete_form_body", "token_field_missing"
                } else type(exc).__name__
                detail = "Form processing failed at " + stage + " (" + safe_reason + ")."
            page = ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
                    "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                    "<meta name='referrer' content='no-referrer'><title>Myfxbook test result</title>"
                    "<style>body{font:16px system-ui;max-width:560px;margin:40px auto;padding:0 18px;color:#18212b}"
                    "pre{white-space:pre-wrap;background:#f3f5f7;padding:14px;border-radius:8px}</style></head>"
                    "<body><h2>Myfxbook connection test</h2><pre>" + heading + "\\n" + detail
                    + "\\nTrading: disabled | Exness: not used</pre>"
                    "<p><a href='/copytrade/myfxbook/test'>Return to diagnostic</a></p></body></html>")
            body = page.encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/unified-market-scan":
            expected = os.environ.get("UNIFIED_SCAN_INGEST_TOKEN", "")
            supplied = self.headers.get("X-Unified-Scan-Token", "")
            if not expected or not supplied or not hmac.compare_digest(expected, supplied):
                self.respond(401, {"status": "UNAUTHORIZED"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 2_000_000:
                    raise ValueError("invalid_payload_size")
                report = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(report, dict) or report.get("report_type") != "UNIFIED_CROSS_MARKET_RESEARCH":
                    raise ValueError("invalid_report_type")
                if report.get("safety", {}).get("trade_execution") != "DISABLED":
                    raise ValueError("unsafe_execution_state")
                if report.get("safety", {}).get("exness_access") != "NOT_USED":
                    raise ValueError("broker_access_not_allowed")
                report_path = Path(os.environ.get("UNIFIED_SCAN_STORE_PATH", "/data/unified-market-scan.json"))
                report_path.parent.mkdir(parents=True, exist_ok=True)
                temp_path = report_path.with_suffix(".json.tmp")
                temp_path.write_text(json.dumps(report, separators=(",", ":")))
                os.chmod(temp_path, 0o600)
                temp_path.replace(report_path)
                self.respond(200, {"status": "PUBLISHED", "as_of": report.get("as_of"),
                    "report_type": report.get("report_type"), "trade_execution": "disabled"})
            except (ValueError, json.JSONDecodeError) as exc:
                self.respond(400, {"status": "REJECTED", "reason": str(exc)[:120]})
            except Exception:
                self.respond(503, {"status": "PUBLISH_FAILED"})
            return
        if parsed.path == "/forward-test/refresh":
            try:
                if not forward_refresh_due():
                    self.respond(200, {
                        "status": "REFRESH_COOLDOWN", "decision": "NO TRADE",
                        "report": forward_test_report(), "trade_execution": "disabled",
                        "orders_placed": False,
                    })
                    return
                results, errors = [], []
                for symbol in ("BTCUSD", "ETHUSD"):
                    try:
                        def public_crypto_loader(requested_symbol, interval):
                            history = fetch_crypto_history(requested_symbol, interval, 200)
                            if history.get("data_quality") != "PASS":
                                raise RuntimeError(
                                    "Cross-venue history quality gate failed for " + interval
                                    + ": bars=" + str(history.get("common_closed_bars"))
                                    + ", sources=" + str(history.get("source_count"))
                                    + ", gaps_discarded=" + str(history.get("missing_interval_count"))
                                    + ", latest_age_seconds=" + str(history.get("latest_bar_age_seconds"))
                                    + ", dispersion_pct=" + str(history.get("max_close_dispersion_pct"))
                                )
                            return history["candles"], _public_crypto_provider_label(history)
                        public_crypto_loader.returns_closed_candles = True
                        analysis = multi_timeframe_analysis(symbol, candle_loader=public_crypto_loader)
                        graded = grade_signal_quality(
                            analysis, broker_quote_verified=False, contract_spec_verified=False
                        )
                        levels = graded.get("reference_levels")
                        direction = graded.get("candidate_direction")
                        candidate = "BUY" if direction == "BULLISH" else "SELL" if direction == "BEARISH" else None
                        if (graded.get("quality_status") == "BROKER_VERIFICATION_REQUIRED"
                                and candidate in ("BUY", "SELL") and levels):
                            saved = record_prediction(
                                symbol=symbol, candidate_signal=candidate, levels=levels,
                                as_of=levels.get("as_of"),
                                source_provenance={
                                    "timeframes": analysis.get("providers", {}),
                                    "timeframe_observations": analysis.get("timeframes", {}),
                                    "source_count_minimum": 2,
                                    "public_spot_only": True,
                                    "quality_status": graded.get("quality_status"),
                                },
                                evidence_score=graded.get("evidence_score"),
                            )
                        else:
                            saved = {"recorded": False, "reason": graded.get("quality_status", "NO_QUALIFIED_CANDIDATE")}
                        history_5m = fetch_crypto_history(symbol, "5m", 200)
                        if history_5m.get("data_quality") != "PASS":
                            raise RuntimeError("5m outcome history quality gate failed.")
                        evaluated = evaluate_predictions(symbol, history_5m["candles"])
                        results.append({
                            "symbol": symbol, "quality_status": graded.get("quality_status"),
                            "candidate": candidate or "WAIT", "prediction": saved,
                            "outcomes_updated": evaluated["updated"],
                            "source_count": history_5m.get("source_count"),
                            "timeframe_errors": analysis.get("timeframe_errors", {}),
                            "timeframe_observations": analysis.get("timeframes", {}),
                            "alignment": analysis.get("alignment", {}),
                            "providers": analysis.get("providers", {}),
                            "evidence_score": graded.get("evidence_score"),
                            "evidence": graded.get("evidence", []),
                            "reasons": graded.get("reasons", []),
                        })
                    except Exception as exc:
                        errors.append({"symbol": symbol, "status": "unavailable", "reason": str(exc)[:180]})
                if not results and errors:
                    # A total upstream outage should not impose the full 15-minute
                    # success cooldown; permit a bounded retry after 60 seconds.
                    forward_refresh_failed()
                report = forward_test_report()
                refresh_status = "REFRESH_COMPLETE" if results else "REFRESH_UNAVAILABLE"
                # Emit compact, credential-free observability. HTTP 200 alone does
                # not mean a shadow candidate was recorded or data quality passed.
                print("FORWARD_TEST_REFRESH " + json.dumps({
                    "status": refresh_status,
                    "symbols_processed": len(results),
                    "symbols_unavailable": len(errors),
                    "predictions_recorded": sum(
                        1 for item in results
                        if (item.get("prediction") or {}).get("recorded") is True
                    ),
                    "total_predictions": report.get("total_predictions", 0),
                    "closed_predictions": report.get("closed", 0),
                    "quality_statuses": {
                        item.get("symbol", "UNKNOWN"): item.get("quality_status", "UNKNOWN")
                        for item in results
                    },
                    "trade_execution": "disabled",
                    "orders_placed": False,
                    "exness_access": "not_used",
                }, sort_keys=True), flush=True)
                self.respond(200, {
                    "status": refresh_status,
                    "symbols": results, "source_errors": errors,
                    "report": report, "decision": "NO TRADE",
                    "trade_execution": "disabled", "orders_placed": False,
                    "exness_access": "not_used",
                })
            except Exception:
                self.respond(503, {
                    "status": "FORWARD_TEST_REFRESH_UNAVAILABLE",
                    "decision": "NO TRADE", "trade_execution": "disabled",
                    "orders_placed": False,
                })
            return
        if parsed.path == "/ai/research":
            global AI_LAST_REQUEST_AT
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 16384:
                    raise ValueError("request body must be between 1 and 16384 bytes")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                prompt = payload.get("prompt") if isinstance(payload, dict) else None
                if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8000:
                    raise ValueError("prompt must be a non-empty string up to 8000 characters")
                with AI_REQUEST_LOCK:
                    now = time.monotonic()
                    if now - AI_LAST_REQUEST_AT < 30:
                        self.respond(429, {"status": "RATE_LIMITED", "retry_after_seconds": 30,
                                           "trade_execution": "disabled", "orders_placed": False})
                        return
                    AI_LAST_REQUEST_AT = now
                result = ai_free_first_consensus(prompt.strip())
                code = 200 if result.get("status") == "ok" else 503
                self.respond(code, result)
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                self.respond(400, {"status": "REJECTED", "error": str(exc)[:160],
                                   "trade_execution": "disabled", "orders_placed": False})
            except Exception:
                self.respond(503, {"status": "AI_RESEARCH_UNAVAILABLE",
                                   "trade_execution": "disabled", "orders_placed": False})
            return
        if parsed.path != "/copytrade/evaluate":
            self.respond(404, {"error": "not_found"})
            return
        expected = os.environ.get("COPYTRADE_WEBHOOK_TOKEN", "")
        supplied = self.headers.get("Authorization", "")
        if not expected or not hmac.compare_digest(supplied, "Bearer " + expected):
            self.respond(401 if expected else 503, {
                "error": "webhook_authentication_required" if expected else "webhook_not_configured",
                "decision": "WAIT", "trade_execution": "disabled", "orders_placed": False
            })
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 262144:
                raise ValueError("request body must be between 1 and 262144 bytes")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            result = evaluate_copy_consensus(payload)
            self.respond(200, result)
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self.respond(400, {"error": str(exc)[:180], "decision": "WAIT",
                               "trade_execution": "disabled", "orders_placed": False})
        except Exception:
            self.respond(503, {"error": "copytrade_analysis_unavailable", "decision": "WAIT",
                               "trade_execution": "disabled", "orders_placed": False})

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)

if __name__ == "__main__":
    start_configured_bot()
    threading.Thread(target=_run_myfxbook_readonly_diagnostic, daemon=True,
                     name="myfxbook-readonly-diagnostic").start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT","8080"))), Handler).serve_forever()
