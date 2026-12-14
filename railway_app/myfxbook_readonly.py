"""Read-only Myfxbook API client.

The official API exposes the authenticated user's accounts and watched-account
summaries. Watched accounts are not third-party provider verification.
"""
import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import socket

API_BASE = "https://www.myfxbook.com/api"
TIMEOUT_SECONDS = 12


class MyfxbookAPIError(RuntimeError):
    def __init__(self, stage, reason, http_status=None):
        super().__init__("Myfxbook API operation failed")
        self.stage = stage
        self.reason = reason
        self.http_status = http_status


class MyfxbookReadOnlyClient:
    def __init__(self, email, password, opener=None):
        self.email = str(email or "").strip()
        self.password = str(password or "")
        self.opener = opener or urlopen
        if not self.email or not self.password:
            raise ValueError("MYFXBOOK_EMAIL and MYFXBOOK_PASSWORD are required")

    def _request(self, method, params):
        request = Request(API_BASE + "/" + method + ".json?" + urlencode(params),
                          headers={"Accept": "application/json",
                                   "User-Agent": "day-trader-research/1.0"})
        try:
            with self.opener(request, timeout=TIMEOUT_SECONDS) as response:
                raw = response.read(2_000_000)
        except HTTPError as exc:
            raise MyfxbookAPIError(method, "http_error", getattr(exc, "code", None))
        except (URLError, TimeoutError, socket.timeout):
            raise MyfxbookAPIError(method, "network_error")
        except Exception:
            raise MyfxbookAPIError(method, "transport_error")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise MyfxbookAPIError(method, "invalid_json")
        if not isinstance(payload, dict):
            raise MyfxbookAPIError(method, "invalid_response")
        if payload.get("error") is not False:
            # Classify only the API's error category; never persist or expose its
            # raw message because upstream text can contain account details.
            message = str(payload.get("message", "")).strip().lower()
            if any(term in message for term in (
                "invalid password", "invalid email", "invalid login",
                "wrong password", "wrong email", "wrong credentials",
                "incorrect password", "incorrect email", "email or password",
                "password or email", "wrong username", "incorrect username",
            )):
                reason = "credentials_rejected"
            elif "session" in message:
                reason = "session_rejected"
            elif any(term in message for term in (
                "captcha", "two factor", "two-factor", "2fa",
                "verify your account", "verification required",
                "login manually", "log in manually", "physical login",
            )):
                reason = "manual_login_required"
            elif any(term in message for term in (
                "too many", "rate limit", "temporarily blocked",
                "try again later",
            )):
                reason = "rate_limited"
            elif any(term in message for term in (
                "required field", "missing parameter", "parameter missing",
            )):
                reason = "request_fields_rejected"
            elif "disabled" in message or "not enabled" in message:
                reason = "api_access_disabled"
            else:
                reason = "api_rejected"
            raise MyfxbookAPIError(method, reason)
        return payload

    def snapshot(self):
        login = self._request("login", {"email": self.email, "password": self.password})
        session = str(login.get("session") or "").strip()
        if not session:
            raise MyfxbookAPIError("login", "session_missing")
        try:
            mine = self._request("get-my-accounts", {"session": session})
            watched = self._request("get-watched-accounts", {"session": session})
            own_accounts = []
            accounts = mine.get("accounts", [])
            for account in accounts if isinstance(accounts, list) else []:
                if not isinstance(account, dict):
                    continue
                own_accounts.append({
                    "account_id": str(account.get("accountId") or account.get("id") or ""),
                    "name": str(account.get("name") or ""),
                    "account_type": "DEMO" if account.get("demo") is True else (
                        "LIVE" if account.get("demo") is False else "UNKNOWN"),
                    "gain_pct": account.get("gain"),
                    "drawdown_pct": account.get("drawdown"),
                    "profit_factor": account.get("profitFactor"),
                    "first_trade_date": account.get("firstTradeDate"),
                    "created_at": account.get("creationDate"),
                    "last_update": account.get("lastUpdateDate"),
                    "tracking_days": account.get("tracking"),
                    "public_invitation_url": account.get("invitationUrl"),
                    "verification_scope": "AUTHENTICATED_OWNER_ACCOUNT_DATA",
                    "provider_eligibility": "NOT_A_THIRD_PARTY_PROVIDER_ATTESTATION",
                })
            watched_accounts = []
            accounts = watched.get("accounts", [])
            for account in accounts if isinstance(accounts, list) else []:
                if not isinstance(account, dict):
                    continue
                watched_accounts.append({
                    "name": str(account.get("name") or ""),
                    "account_type": "DEMO" if account.get("demo") is True else (
                        "LIVE" if account.get("demo") is False else "UNKNOWN"),
                    "gain_pct": account.get("gain"),
                    "drawdown_pct": account.get("drawdown"),
                    "change_pct": account.get("change"),
                    "verification_scope": "WATCHED_ACCOUNT_SUMMARY_ONLY",
                    "provider_eligibility": "UNVERIFIED_RAW_HISTORY_NOT_AVAILABLE",
                })
            return {
                "status": "CONNECTED_READ_ONLY",
                "platform": "Myfxbook",
                "api_version_documented": "1.38",
                "own_accounts": own_accounts,
                "watched_accounts": watched_accounts,
                "independently_verified_third_party_provider_count": 0,
                "limitations": [
                    "Official API documentation limits API access to personal information.",
                    "Watched accounts expose summary fields only through this method.",
                    "The account-history endpoint is limited to the last 50 transactions.",
                    "This adapter does not prove a watched provider's identity or complete raw history.",
                ],
                "trade_execution": "disabled",
                "orders_placed": False,
                "exness_access": "not_used",
                "credentials_exposed": False,
            }
        finally:
            try:
                self._request("logout", {"session": session})
            except Exception:
                pass


def client_from_env():
    return MyfxbookReadOnlyClient(os.environ.get("MYFXBOOK_EMAIL", ""),
                                  os.environ.get("MYFXBOOK_PASSWORD", ""))


def configuration_status():
    return {
        "platform": "Myfxbook",
        "configured": bool(os.environ.get("MYFXBOOK_EMAIL", "").strip()
                           and os.environ.get("MYFXBOOK_PASSWORD", "")),
        "mode": "READ_ONLY",
        "api_access_scope": "PERSONAL_INFORMATION_ONLY",
        "provider_verification": "NOT_ESTABLISHED_FOR_THIRD_PARTIES",
        "trade_execution": "disabled",
        "orders_placed": False,
        "exness_access": "not_used",
        "credentials_exposed": False,
    }
