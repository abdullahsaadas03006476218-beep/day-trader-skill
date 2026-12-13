"""Telegram command and alert bot for read-only trading analysis.

No broker order APIs are imported or called. The bot reports WAIT/candidate context only.
"""
import json
import os
import re
import threading
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from railway_app.data_quality import assess_public_feed_quality

SYMBOLS = ("BTCUSD", "XAUUSD", "EURUSD", "USDJPY", "GBPJPY")
SCAN_INTERVAL_SECONDS = 300


def parse_chat_allowlist(value):
    return {item.strip() for item in (value or "").split(",") if item.strip()}


def format_signal_message(symbol, result):
    signal = str(result.get("signal", "WAIT")).upper()
    candidate = result.get("candidate_direction")
    status = result.get("quality_status", "UNKNOWN")
    score = result.get("evidence_score")
    reasons = result.get("reasons") or []
    lines = ["%s - %s" % (symbol, signal)]
    if candidate:
        lines.append("Candidate: %s (research-only; not an approved trade)" % candidate)
    levels = result.get("reference_levels") or {}
    if levels:
        lines.append("Reference Entry: %s | SL: %s | TP: %s" % (
            levels.get("entry_reference"), levels.get("stop_loss_reference"),
            levels.get("take_profit_reference")))
        lines.append("Indicative R:R: %s | %s" % (
            levels.get("risk_reward"), levels.get("status", "research-only")))
    lines.append("Quality: %s" % status)
    if score is not None:
        lines.append("Evidence points: %s (not win probability)" % score)
    broker = result.get("broker_verification") or {}
    quote = broker.get("quote") or {}
    if quote:
        lines.append("Exness bid/ask: %s / %s | spread: %s" % (
            quote.get("bid"), quote.get("ask"), quote.get("spread")))
        lines.append("Quote age: %ss | quote verified: %s | contract verified: %s" % (
            quote.get("age_seconds"), broker.get("quote_verified"),
            broker.get("contract_spec_verified")))
    frames = result.get("timeframes") or {}
    if frames:
        lines.append("MTF: " + " | ".join(
            "%s=%s" % (frame, (frames.get(frame) or {}).get("bias", "missing"))
            for frame in ("4h", "1h", "15m", "5m")))
    if reasons:
        lines.append("Checks: " + "; ".join(str(x) for x in reasons[:3]))
    if not levels:
        lines.append("Reference Entry/SL/TP: unavailable - insufficient aligned reference data.")
    lines.extend(["Public-reference prices only; not Exness prices. Broker was not accessed.",
                  "Execution: DISABLED | Broker orders: NONE"])
    return "\n".join(lines)


class TelegramSignalBot:
    def __init__(self, token, allowed_chat_ids, api_port=8080):
        self.token = token
        self.allowed_chat_ids = set(allowed_chat_ids)
        self.api_port = int(api_port)
        self.offset = 0
        self.watchlists = {}
        self.last_alerts = {}
        self.last_scan = 0.0
        self.stop_event = threading.Event()
        self.thread = None
        self.base = "https://api.telegram.org/bot" + token + "/"

    def _telegram(self, method, payload=None, timeout=25):
        body = json.dumps(payload or {}).encode("utf-8")
        request = Request(self.base + method, data=body,
                          headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
        if not result.get("ok"):
            raise RuntimeError("Telegram API request failed")
        return result.get("result")

    def send(self, chat_id, text):
        return self._telegram("sendMessage", {
            "chat_id": str(chat_id), "text": text[:3900],
            "disable_web_page_preview": True,
        }, timeout=15)

    def _local_json(self, path, symbol, timeout=45):
        url = "http://127.0.0.1:%d/%s?%s" % (
            self.api_port, path, urlencode({"symbol": symbol}))
        with urlopen(url, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def _analysis(self, symbol):
        return self._local_json("signal-quality", symbol)

    def _fullscan(self, symbol):
        """Join broker-grade signal evidence, public market context and copy-trade status."""
        signal = self._local_json("signal-quality", symbol, timeout=55)
        market = self._local_json("market-intelligence", symbol, timeout=25)
        copytrade = self._local_json("copytrade/status", symbol, timeout=15)
        # Deliberately do not call broker-readiness: this scan must not access Exness.
        data_quality = assess_public_feed_quality(symbol, market)
        lines = ["FULL EVIDENCE SCAN - " + symbol, format_signal_message(symbol, signal)]
        sources = market.get("sources") or []
        if sources:
            lines.append("Independent public BTC context:")
            for item in sources:
                lines.append("- %s: %s" % (
                    item.get("source", "source"), item.get("status", "unknown")))
            cross = market.get("cross_exchange_check") or {}
            if cross:
                lines.append("Cross-exchange median reference: %s (not Exness execution price)" %
                             cross.get("median_reference_price"))
        else:
            lines.append("Public context: %s" % market.get(
                "available_reference", market.get("status", "not available")))
        lines.append("Public-feed quality: %s | usable reference context: %s" % (
            data_quality.get("quality", "UNKNOWN"),
            data_quality.get("usable_for_reference_context", False)))
        if data_quality.get("available_spot_sources") is not None:
            lines.append("Independent BTC spot sources: %s | max dispersion: %s%%" % (
                data_quality.get("available_spot_sources"),
                data_quality.get("max_reference_dispersion_percent")))
        lines.append("Broker / Exness: NOT ACCESSED by this scan.")
        lines.append("Copy-trade providers: %s | verified native connectors: %s" % (
            copytrade.get("status", "unknown"),
            len(copytrade.get("native_platform_connectors") or [])))
        lines.append("Copy-trade evidence is not counted as a signal until source and raw history are independently verified.")
        lines.append("Final status remains WAIT; candidate levels are public-reference research only, not executable prices.")
        return "\n".join(lines)

    def _authorized(self, chat_id):
        return str(chat_id) in self.allowed_chat_ids

    def _handle(self, message):
        chat_id = str(message.get("chat", {}).get("id", ""))
        text = str(message.get("text", "")).strip()
        if not chat_id or not text.startswith("/"):
            return
        parts = text.split()
        command = parts[0].split("@", 1)[0].lower()
        if command == "/start" and not self._authorized(chat_id):
            self.send(chat_id, "Signal bot setup is pending. Your chat ID is: %s\nAdd this ID to Railway variable TELEGRAM_ALLOWED_CHAT_IDS, then restart the service. This bot cannot execute trades." % chat_id)
            return
        if not self._authorized(chat_id):
            return
        if command in ("/start", "/help"):
            self.send(chat_id, "Day Trader signal assistant\n/signal BTCUSD - concise Exness read-only analysis\n/fullscan BTCUSD - joined broker, timeframe, public-market and copy-trade evidence\n/copytrade - copy-provider verification status\n/status - bot and execution status\n/watch BTCUSD - watch for high-evidence observations\n/unwatch BTCUSD - stop watching\n/watchlist - show watched markets\n\nAll outputs remain WAIT/observation-only. No automatic trades.")
            return
        if command == "/status":
            self.send(chat_id, "Telegram bot: running\nSignal source: Exness read-only /signal-quality\nFull scan: broker + MTF + public context + copy-trade status\nCopy-trade source verification: pending\nExecution: DISABLED\nExness order access: NONE")
            return
        if command == "/copytrade":
            self.send(chat_id, "COPY-TRADE INTELLIGENCE: RESEARCH ONLY\nProvider source verification: NOT CONNECTED\ncTrader view-only onboarding: https://day-trader-analysis-production.up.railway.app/copytrade/ctrader/connect\nConnection status: https://day-trader-analysis-production.up.railway.app/copytrade/ctrader/status\nOAuth requests accounts-only permission; account-history verification remains a separate pending adapter.\nOther platforms to assess: Myfxbook, MQL5 Signals, Darwinex (not endorsements).\nHard gates: >=90 days live history (prefer 12+ months), >=100 closed trades, net profit factor >=1.20, equity max drawdown <=15%, per-trade risk <=1%, positive average R, no martingale/grid.\nSignal gate: <=180 seconds old, valid entry/stop/target, >=1.5R, two independently verified providers in agreement.\nCurrent decision: WAIT - no provider is approved. A provider-submitted claim or screenshot is not independent verification.\nExecution: DISABLED | Exness order access: NONE")
            return
        if command in ("/signal", "/fullscan"):
            symbol = parts[1].upper() if len(parts) > 1 else "BTCUSD"
            if symbol not in SYMBOLS:
                self.send(chat_id, "Supported symbols: " + ", ".join(SYMBOLS))
                return
            try:
                result = self._fullscan(symbol) if command == "/fullscan" else format_signal_message(symbol, self._analysis(symbol))
                self.send(chat_id, result)
            except Exception:
                self.send(chat_id, "%s - WAIT\nEvidence scan unavailable or incomplete. No trade is approved." % symbol)
            return
        if command == "/watch":
            if len(parts) < 2:
                self.send(chat_id, "Usage: /watch BTCUSD")
                return
            symbol = parts[1].upper()
            if symbol not in SYMBOLS:
                self.send(chat_id, "Supported symbols: " + ", ".join(SYMBOLS))
                return
            self.watchlists.setdefault(chat_id, set()).add(symbol)
            self.send(chat_id, "Watching %s. I will alert only when its evidence status changes to a high-evidence observation. This is not a trade instruction." % symbol)
            return
        if command == "/unwatch":
            if len(parts) < 2:
                self.send(chat_id, "Usage: /unwatch BTCUSD")
                return
            symbol = parts[1].upper()
            self.watchlists.setdefault(chat_id, set()).discard(symbol)
            self.last_alerts.pop((chat_id, symbol), None)
            self.send(chat_id, "Stopped watching %s." % symbol)
            return
        if command == "/watchlist":
            items = sorted(self.watchlists.get(chat_id, set()))
            self.send(chat_id, "Watching: " + (", ".join(items) if items else "no markets yet"))
            return
        self.send(chat_id, "Unknown command. Send /help.")

    def _scan_watchlists(self):
        for chat_id, symbols in list(self.watchlists.items()):
            if not self._authorized(chat_id):
                continue
            for symbol in sorted(symbols):
                try:
                    result = self._analysis(symbol)
                    if result.get("quality_status") != "HIGH_EVIDENCE_CANDIDATE":
                        continue
                    fingerprint = (result.get("candidate_direction"), result.get("evidence_score"),
                                   result.get("as_of"))
                    key = (chat_id, symbol)
                    if self.last_alerts.get(key) == fingerprint:
                        continue
                    self.last_alerts[key] = fingerprint
                    self.send(chat_id, "HIGH-EVIDENCE OBSERVATION - %s\n%s\n%s\nWAIT ONLY: no entry, stop or target is approved.\nExecution: DISABLED." % (
                        symbol, result.get("candidate_direction", "UNKNOWN"),
                        format_signal_message(symbol, result)))
                except Exception:
                    continue

    def run(self):
        while not self.stop_event.is_set():
            try:
                updates = self._telegram("getUpdates", {
                    "offset": self.offset, "timeout": 20,
                    "allowed_updates": ["message"],
                }, timeout=30) or []
                for update in updates:
                    self.offset = max(self.offset, int(update.get("update_id", 0)) + 1)
                    message = update.get("message")
                    if isinstance(message, dict):
                        try:
                            self._handle(message)
                        except Exception:
                            # Do not leak tokens, credentials, or exception details to chat/logs.
                            pass
            except Exception:
                self.stop_event.wait(5)
            now = time.time()
            if now - self.last_scan >= SCAN_INTERVAL_SECONDS:
                self.last_scan = now
                self._scan_watchlists()

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self.run, name="telegram-signal-bot", daemon=True)
        self.thread.start()


def start_configured_bot():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        return None
    allowed = parse_chat_allowlist(os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", ""))
    bot = TelegramSignalBot(token, allowed, int(os.environ.get("PORT", "8080")))
    bot.start()
    return bot
