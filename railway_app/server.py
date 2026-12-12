"""Read-only Railway analysis API. Broker execution is intentionally absent."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs
import json, os
from pathlib import Path
from datetime import datetime, timezone
from railway_app.analysis import analyze
from railway_app.mtf_analysis import multi_timeframe_analysis
from railway_app.market_sources import market_intelligence
from railway_app.risk_gate import configured_risk_cap_usd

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
                               "skills_total":len(SKILLS),
                               "market_adapters":{"BTCUSD":"Binance, Coinbase, Kraken public spot + Binance public futures context",
                                                  "XAUUSD":"Yahoo Finance reference; Exness must be checked separately"},
                               "analysis_endpoints":{"/analyze":"single timeframe","/multi-timeframe":"4h/1h/15m/5m confluence"},
                               "trade_execution":"disabled",
                               "risk_policy":{"max_planned_loss_usd":configured_risk_cap_usd(),"hard_ceiling_usd":0.50,"manual_only":True,"broker_verification_required":True}})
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
