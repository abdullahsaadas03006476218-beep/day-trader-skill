"""Read-only Myfxbook API client.

The official API exposes the authenticated user's accounts and watched-account
summaries. Watched accounts are not third-party provider verification.
"""
import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API_BASE = "https://www.myfxbook.com/api"
TIMEOUT_SECONDS = 12


class MyfxbookAPIError(RuntimeError):
    pass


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
        except Exception as exc:
            raise MyfxbookAPIError("Myfxbook request failed: " + type(exc).__name__)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise MyfxbookAPIError("Myfxbook returned invalid JSON")
        if not isinstance(payload, dict) or payload.get("error") is not False:
            message = payload.get("message", "unknown API error") if isinstance(payload, dict) else "invalid response"
            raise MyfxbookAPIError("Myfxbook API rejected request: " + str(message)[:120])
        return payload

    def snapshot(self):
        login = self._request("login", {"email": self.email, "password": self.password})
        session = str(login.get("session") or "").strip()
        if not session:
            raise MyfxbookAPIError("Myfxbook login response did not contain a session")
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
