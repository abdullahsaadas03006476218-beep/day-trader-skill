"""Read-only Exness Trader API client. No order or mutation methods exist here."""
import base64
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

_UINT64_MAX = 2**64 - 1
_EMPTY_BODY_HASH = "47DEQpj8HBSa-_TImW-5JCeuQeRkm5NMpJWZG3hSuFU"


class ExnessAPIError(RuntimeError):
    """Sanitized API failure; never includes request headers or credentials."""

    def __init__(self, message: str, http_status: int | None = None,
                 exness_error_code: int | None = None):
        super().__init__(message)
        self.http_status = http_status
        self.exness_error_code = exness_error_code


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def validate_account_id(value: str) -> str:
    if not re.fullmatch(r"[1-9][0-9]*", str(value or "")) or int(value) > _UINT64_MAX:
        raise ValueError("EXN_ACCOUNT_ID must be a positive uint64 decimal string")
    return str(value)


def validate_base_url(value: str) -> str:
    parsed = urlsplit(str(value or "").strip())
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ValueError("Expected an HTTPS base URL without credentials, path, query or fragment")
    return f"https://{parsed.netloc}"


def load_signing_key(value: str) -> Ed25519PrivateKey:
    text = str(value or "").strip()
    if text.startswith("-----BEGIN PRIVATE KEY-----"):
        key = serialization.load_pem_private_key(text.encode("utf-8"), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("Expected an Ed25519 private key")
        return key
    if not re.fullmatch(r"[0-9a-fA-F]{128}", text):
        raise ValueError("Expected 128 hex characters or unencrypted PKCS#8 PEM")
    raw = bytes.fromhex(text)  # Exness generated key: 32-byte seed + 32-byte public key.
    key = Ed25519PrivateKey.from_private_bytes(raw[:32])
    public = key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    if public != raw[32:]:
        raise ValueError("Private key public half does not match its seed")
    return key


def signed_get_headers(api_key: str, key: Ed25519PrivateKey, path_with_query: str,
                       timestamp_ms: int | None = None) -> dict:
    if not api_key or not path_with_query.startswith("/") or path_with_query.startswith("//"):
        raise ValueError("API key and exact absolute request path are required")
    timestamp = timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)
    payload = json.dumps({
        "api_key": api_key,
        "idempotency_key": "",
        "timestamp": timestamp,
        "sign_version": 1,
        "method": "GET",
        "path": path_with_query,
        "body_hash": _EMPTY_BODY_HASH,
    }, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return {
        "EXN-API-KEY": api_key,
        "EXN-IDEMPOTENCY-KEY": "",
        "EXN-TIMESTAMP": str(timestamp),
        "EXN-SIGN-VERSION": "1",
        "EXN-DATA": _b64url(payload),
        "EXN-SIGN": _b64url(key.sign(payload)),
    }


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # Never forward signed authentication headers to a redirect destination.
        return None


class ExnessReadOnlyClient:
    """Small, bounded-time signed GET client for the selected Exness account."""

    def __init__(self, api_key: str, private_key: str, account_id: str,
                 discovery_base_url: str, timeout: float = 12.0):
        self.api_key = str(api_key).strip()
        if not self.api_key:
            raise ValueError("EXN_API_KEY is required")
        self.key = load_signing_key(private_key)
        self.account_id = validate_account_id(account_id)
        self.gateway = validate_base_url(discovery_base_url)
        self.timeout = min(max(float(timeout), 1.0), 20.0)
        self._opener = urllib.request.build_opener(_NoRedirect())

    @classmethod
    def from_env(cls):
        names = ("EXN_API_KEY", "EXN_PRIVATE_KEY", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL")
        missing = [name for name in names if not os.environ.get(name)]
        if missing:
            raise ValueError("Missing Railway variables: " + ", ".join(missing))
        return cls(*(os.environ[name] for name in names))

    def _get_json(self, host: str, path: str) -> dict:
        request = urllib.request.Request(
            host + path,
            headers=signed_get_headers(self.api_key, self.key, path),
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                if response.status != 200:
                    raise ExnessAPIError(f"Exness returned HTTP {response.status}")
                raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                raise ExnessAPIError("Exness response exceeded the 1 MB safety limit")
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ExnessAPIError("Exness returned an unexpected response shape")
            return payload
        except urllib.error.HTTPError as exc:
            # Read only a bounded JSON error body and expose only a numeric code.
            # Never echo the body or arbitrary upstream strings into logs/API output.
            error_code = None
            try:
                error_body = exc.read(16_384)
                error_payload = json.loads(error_body.decode("utf-8"))
                raw_code = error_payload.get("code") if isinstance(error_payload, dict) else None
                if isinstance(raw_code, int) and not isinstance(raw_code, bool):
                    error_code = raw_code
                elif isinstance(raw_code, str) and re.fullmatch(r"[0-9]{1,8}", raw_code):
                    error_code = int(raw_code)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
            suffix = f" (Exness code {error_code})" if error_code is not None else ""
            raise ExnessAPIError(
                f"Exness returned HTTP {exc.code}{suffix}",
                http_status=exc.code,
                exness_error_code=error_code,
            ) from None
        except urllib.error.URLError:
            raise ExnessAPIError("Could not reach the Exness API host") from None
        except (TimeoutError, OSError):
            raise ExnessAPIError("Exness request timed out or the connection failed") from None
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ExnessAPIError("Exness returned invalid JSON") from None

    def inspect_account(self) -> dict:
        discovery_path = f"/v1/trading/access-point?account_id={self.account_id}"
        discovery = self._get_json(self.gateway, discovery_path)
        access_point_value = discovery.get("access_point")
        access_point = validate_base_url(access_point_value)
        if discovery.get("account_id") not in (None, self.account_id):
            raise ExnessAPIError("Exness discovery returned a different account ID")

        account_path = f"/v1/configuration/accounts/{self.account_id}/account"
        account = self._get_json(access_point, account_path)
        instruments_path = f"/v1/configuration/accounts/{self.account_id}/instruments"
        instruments_response = self._get_json(access_point, instruments_path)
        instruments = instruments_response.get("instruments")
        if not isinstance(instruments, list) or not all(isinstance(item, str) for item in instruments):
            raise ExnessAPIError("Exness instrument list had an unexpected response shape")

        available = set(instruments)
        return {
            "status": "CONNECTED_READ_ONLY",
            "account_id": self.account_id,
            "access_point_resolved": True,
            "account_read_succeeded": True,
            "instrument_list_read_succeeded": True,
            "instrument_count": len(instruments),
            "target_instruments": {
                symbol: {"available": symbol in available}
                for symbol in ("BTCUSD", "XAUUSD")
            },
            "account_fields_returned": sorted(str(key) for key in account.keys()),
            "credentials_exposed": False,
            "trade_execution": "disabled",
            "orders_placed": False,
        }
