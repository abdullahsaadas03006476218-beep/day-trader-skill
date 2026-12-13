"""Read-only cTrader OAuth onboarding and encrypted token storage.

This module does not connect to trading operations. OAuth is requested with the
accounts scope only. Account history verification requires a separate adapter.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from cryptography.fernet import Fernet, InvalidToken

AUTH_URL = "https://id.ctrader.com/my/settings/openapi/grantingaccess/"
TOKEN_URL = "https://openapi.ctrader.com/apps/token"
STATE_TTL_SECONDS = 600


def _key_bytes(key):
    if not isinstance(key, str) or not key.strip():
        raise ValueError("OAuth state secret is not configured")
    return key.encode("utf-8")


def _atomic_write(path, content):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".ctrader-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, target)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def issue_state(secret, state_path, now=None):
    timestamp = int(time.time() if now is None else now)
    nonce = secrets.token_urlsafe(24)
    payload = "%d.%s" % (timestamp, nonce)
    signature = hmac.new(_key_bytes(secret), payload.encode(), hashlib.sha256).hexdigest()
    state = payload + "." + signature
    path = Path(state_path)
    pending = {}
    if path.exists():
        try:
            pending = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            pending = {}
    pending = {k: v for k, v in pending.items()
               if isinstance(v, (int, float)) and timestamp - v <= STATE_TTL_SECONDS}
    pending[nonce] = timestamp
    _atomic_write(path, json.dumps(pending, separators=(",", ":")).encode())
    return state


def consume_state(state, secret, state_path, now=None):
    if not isinstance(state, str):
        raise ValueError("OAuth state is invalid")
    parts = state.split(".")
    if len(parts) != 3:
        raise ValueError("OAuth state is invalid")
    timestamp_text, nonce, signature = parts
    payload = timestamp_text + "." + nonce
    expected = hmac.new(_key_bytes(secret), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise ValueError("OAuth state signature is invalid")
    try:
        timestamp = int(timestamp_text)
    except ValueError as exc:
        raise ValueError("OAuth state timestamp is invalid") from exc
    clock = int(time.time() if now is None else now)
    if timestamp > clock + 30 or clock - timestamp > STATE_TTL_SECONDS:
        raise ValueError("OAuth state has expired")
    path = Path(state_path)
    try:
        pending = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("OAuth state was not issued by this service") from exc
    if pending.get(nonce) != timestamp:
        raise ValueError("OAuth state was already used or is unknown")
    del pending[nonce]
    _atomic_write(path, json.dumps(pending, separators=(",", ":")).encode())
    return True


def authorization_url(client_id, redirect_uri, state):
    if not client_id or not redirect_uri:
        raise ValueError("cTrader client ID and redirect URI are required")
    return AUTH_URL + "?" + urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": "accounts",
        "product": "web",
        "state": state,
    })


def exchange_authorization_code(code, client_id, client_secret, redirect_uri, timeout=15):
    if not all((code, client_id, client_secret, redirect_uri)):
        raise ValueError("cTrader OAuth configuration or authorization code is missing")
    query = urlencode({
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "client_secret": client_secret,
    })
    request = Request(TOKEN_URL + "?" + query,
                      headers={"Accept": "application/json"}, method="GET")
    with urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("errorCode") or not payload.get("accessToken") or not payload.get("refreshToken"):
        raise ValueError("cTrader did not return a valid token response")
    return payload


def save_encrypted_tokens(tokens, path, encryption_key):
    if not encryption_key:
        raise ValueError("token encryption key is not configured")
    data = json.dumps({
        "accessToken": tokens["accessToken"],
        "refreshToken": tokens["refreshToken"],
        "tokenType": tokens.get("tokenType", "bearer"),
        "expiresIn": int(tokens.get("expiresIn", 0)),
        "savedAt": int(time.time()),
        "scope": "accounts",
    }, separators=(",", ":")).encode()
    encrypted = Fernet(encryption_key.encode("ascii")).encrypt(data)
    _atomic_write(path, encrypted)


def token_store_status(path, encryption_key):
    target = Path(path)
    if not target.exists():
        return {"oauth_authorized": False, "token_store_configured": bool(encryption_key)}
    try:
        raw = Fernet(encryption_key.encode("ascii")).decrypt(target.read_bytes())
        bundle = json.loads(raw.decode("utf-8"))
        return {
            "oauth_authorized": True,
            "token_store_configured": True,
            "scope": bundle.get("scope"),
            "token_saved_at": bundle.get("savedAt"),
            "token_expires_in_seconds": bundle.get("expiresIn"),
        }
    except (InvalidToken, ValueError, OSError, KeyError, TypeError):
        return {"oauth_authorized": False, "token_store_configured": True,
                "token_store_error": "encrypted token store could not be validated"}
