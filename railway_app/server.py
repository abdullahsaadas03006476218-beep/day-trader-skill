"""Read-only Railway analysis API. Broker execution is intentionally absent."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs
import json, os
from pathlib import Path
from datetime import datetime, timezone
from railway_app.analysis import analyze, fetch_candles
from railway_app.mtf_analysis import multi_timeframe_analysis
from railway_app.market_sources import market_intelligence
from railway_app.risk_gate import configured_risk_cap_usd
from railway_app.backtest import run_backtest
from railway_app.cost_audit import audit_trade_costs
from railway_app.data_quality import assess_public_feed_quality
from railway_app.broker_readiness import broker_readiness_diagnostics
from railway_app.exness_readonly import ExnessReadOnlyClient, ExnessAPIError
from railway_app.exness_market_data import read_market_snapshot, read_instrument_conditions, read_live_tick, ExnessMarketDataError
from railway_app.currency_conversion import convert_jpy_to_usd

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ["trader-scanner","trader-news","trader-entry","trader-exit","trader-timemachine",
          "trader-risk","trader-budget","trader-broker","trader-alerts","trader-analyst","trader-pelosi"]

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
        if parsed.path in ("/", "/health"):
            self.respond(200, {"ok": True, "service": "day-trader-analysis",
                               "timestamp": datetime.now(timezone.utc).isoformat(),
                               "trade_execution": "disabled"})
            return
        if parsed.path == "/status":
            modules = {name: {"present": (ROOT/name/"SKILL.md").is_file(),
                              "python_tools": sorted(p.name for p in (ROOT/name).glob("*.py"))}
                       for name in SKILLS}
            self.respond(200, {"service":"day-trader-analysis","skills":modules,
                               "skills_present":sum(v["present"] for v in modules.values()),
                               "skills_total":len(modules),
                               "market_adapters":{"BTCUSD":"Binance, Coinbase, Kraken public spot + Binance public futures context",
                                                  "XAUUSD":"Yahoo Finance reference + Exness account-scoped quote/conditions", "EURUSD":"Yahoo Finance reference + Exness account-scoped quote/conditions", "USDJPY":"Yahoo Finance reference + Exness account-scoped quote/conditions", "GBPJPY":"Yahoo Finance reference + Exness account-scoped quote/conditions"},
                               "analysis_endpoints":{"/analyze":"single timeframe","/multi-timeframe":"4h/1h/15m/5m confluence","/backtest":"historical cost-aware research with chronological holdout","/cost-audit":"cost-inclusive arithmetic; always fail-closed without broker verification"},
                               "trade_execution":"disabled",
                               "risk_policy":{"max_planned_loss_usd":configured_risk_cap_usd(),"hard_ceiling_usd":0.50,"manual_only":True,"broker_verification_required":True}})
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
        if parsed.path == "/multi-timeframe":
            q = parse_qs(parsed.query)
            symbol = q.get("symbol", ["BTCUSD"])[0].upper()
            try:
                self.respond(200, multi_timeframe_analysis(symbol))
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
                # Validate caller-provided contract size and lot volume against current broker metadata.
                instrument_conditions = read_instrument_conditions(ExnessReadOnlyClient.from_env(), symbol)
                if instrument_conditions.get("contract_spec_verified") is not True:
                    raise ValueError("Current Exness contract conditions are not verified.")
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
                    conversion_quote=conversion_quote,
                    instrument_conditions=instrument_conditions)
                self.respond(200, result)
            except ValueError as exc:
                self.respond(400, {"error": str(exc), "decision": "NO TRADE",
                                   "manual_only": True, "orders_placed": False})
            except Exception as exc:
                self.respond(503, {"error": "cost_audit_unavailable",
                                   "detail": str(exc), "decision": "NO TRADE",
                                   "manual_only": True, "orders_placed": False})
            return
        if parsed.path == "/backtest":
            q = parse_qs(parsed.query)
            required = ("lots", "contract_size", "spread_cost_usd",
                        "commission_cost_usd", "slippage_reserve_usd",
                        "financing_reserve_usd")
            missing = [key for key in required if key not in q]
            if missing:
                self.respond(400, {"error":"missing_required_cost_or_contract_inputs",
                                   "missing":missing,
                                   "note":"Supply broker-matched lots/contract size and round-trip USD cost estimates. No defaults are guessed."})
                return
            symbol = q.get("symbol", ["BTCUSD"])[0].upper()
            interval = q.get("interval", ["5m"])[0]
            try:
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
        self.respond(404, {"error":"not_found"})

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)

if __name__ == "__main__":
    HTTPServer(("0.0.0.0", int(os.environ.get("PORT","8080"))), Handler).serve_forever()
