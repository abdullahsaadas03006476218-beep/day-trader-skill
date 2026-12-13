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
        lines.append("Directional bias: %s (observation only)" % candidate)
    lines.append("Quality: %s" % status)
    if score is not None:
        lines.append("Evidence points: %s (not win probability)" % score)
    if reasons:
        lines.append("Checks: " + "; ".join(str(x) for x in reasons[:3]))
    lines.extend(["No entry/SL/TP approved.", "Execution: DISABLED | Exness orders: NONE"])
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

    def _analysis(self, symbol):
        url = "http://127.0.0.1:%d/signal-quality?%s" % (
            self.api_port, urlencode({"symbol": symbol}))
        with urlopen(url, timeout=45) as response:
            return json.loads(response.read().decode("utf-8"))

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
            self.send(chat_id, "Day Trader signal assistant\n/signal BTCUSD - read-only Exness analysis\n/copytrade - copy-provider verification status\n/status - bot and execution status\n/watch BTCUSD - watch for high-evidence observations\n/unwatch BTCUSD - stop watching\n/watchlist - show watched markets\n\nAll outputs remain WAIT/observation-only. No automatic trades.")
            return
        if command == "/status":
            self.send(chat_id, "Telegram bot: running\nSignal source: existing Exness read-only /signal-quality endpoint\nCopy-trade source verification: pending\nExecution: DISABLED\nExness order access: NONE")
            return
        if command == "/copytrade":\n            self.send(chat_id, "COPY-TRADE INTELLIGENCE: RESEARCH ONLY\\nProvider source verification: NOT CONNECTED\\nIndependent live-account evidence: PENDING\\nCandidate platforms to assess: Myfxbook, cTrader Copy, MQL5 Signals, Darwinex (not endorsements).\\nHard gates: >=90 days live history (prefer 12+ months), >=100 closed trades, net profit factor >=1.20, equity max drawdown <=15%, per-trade risk <=1%, positive average R, no martingale/grid.\\nSignal gate: <=180 seconds old, valid entry/stop/target, >=1.5R, two independently verified providers in agreement.\\nCurrent decision: WAIT — no provider is approved. A provider-submitted claim or screenshot is not independent verification.\\nExecution: DISABLED | Exness order access: NONE")\n            return\n        if command == "/signal":
            symbol = parts[1].upper() if len(parts) > 1 else "BTCUSD"
            if symbol not in SYMBOLS:
                self.send(chat_id, "Supported symbols: " + ", ".join(SYMBOLS))
                return
            try:
                result = self._analysis(symbol)
                self.send(chat_id, format_signal_message(symbol, result))
            except Exception:
                self.send(chat_id, "%s - WAIT\nSignal analysis unavailable. No trade is approved." % symbol)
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
