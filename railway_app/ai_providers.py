"""Optional multi-provider AI analysis. Free tiers are used where available.

Providers are disabled unless their own public endpoint is usable. No credentials are
invented, no secrets are exposed, and this module has no broker/order functionality.
"""
from __future__ import annotations

import json
import os
import urllib.request
import urllib.error
from datetime import datetime, timezone

PROVIDERS = {
    "gemini": {"env": "GEMINI_API_KEY", "model_env": "GEMINI_MODEL",
               "default_model": "gemini-3.8-flash", "endpoint": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"},
    "groq": {"env": "GROQ_API_KEY", "model_env": "GROQ_MODEL",
             "default_model": "llama-4-scout-17b-16e-instruct", "endpoint": "https://api.groq.com/openai/v1/chat/completions"},
    "huggingface": {"env": "HF_TOKEN", "model_env": "HF_MODEL",
                    "default_model": "Qwen/Qwen3-4B-Instruct-2507", "endpoint": "https://router.huggingface.co/v1/chat/completions"},
    "openai": {"env": "OPENAI_API_KEY", "model_env": "OPENAI_MODEL",
               "default_model": "gpt-6.3-astra", "endpoint": "https://api.openai.com/v1/responses"},
    "anthropic": {"env": "ANTHROPIC_API_KEY", "model_env": "ANTHROPIC_MODEL",
                  "default_model": "claude-sonnet-5-5", "endpoint": "https://api.anthropic.com/v1/messages"},
    "llm7": {"env": None, "model_env": "LLM7_MODEL", "default_model": "gpt-oss:20b",
             "endpoint": "https://api.llm7.io/v1/chat/completions", "anonymous": True},
}

def provider_status():
    rows = []
    for name, cfg in PROVIDERS.items():
        configured = bool(os.getenv(cfg["env"])) if cfg.get("env") else False
        anonymous = bool(cfg.get("anonymous"))
        rows.append({"provider": name, "model": os.getenv(cfg["model_env"], cfg["default_model"]),
                     "status": "configured" if configured else ("anonymous_endpoint" if anonymous else "not_configured"),
                     "free_tier_possible": name in ("gemini", "groq", "huggingface", "llm7"),
                     "credential_required": not anonymous})
    return {"providers": rows, "configured_count": sum(x["status"] == "configured" for x in rows),
            "anonymous_provider_count": sum(1 for x in rows if x["status"] == "anonymous_endpoint"),
            "policy": "free-tier-first; no paid fallback; analysis-only; no broker execution",
            "trade_execution": "disabled", "orders_placed": False, "exness_access": "not_used"}

def _request(url, headers, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={**headers, "Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=25) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # Keep provider diagnostics actionable without exposing request headers or secrets.
        detail = exc.read(1200).decode("utf-8", errors="replace")
        raise RuntimeError(f"provider_http_{exc.code}: {detail[:800]}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"provider_connection_error: {str(exc.reason)[:240]}") from None

def ask_provider(name, prompt):
    """Call one explicitly configured provider; never silently substitute a paid model."""
    if name not in PROVIDERS:
        raise ValueError("Unsupported AI provider")
    cfg = PROVIDERS[name]
    key = os.getenv(cfg["env"]) if cfg.get("env") else None
    if not key and not cfg.get("anonymous"):
        return {"provider": name, "status": "not_configured", "model": None, "text": None}
    model = os.getenv(cfg["model_env"], cfg["default_model"])
    if name == "llm7":
        data = _request(cfg["endpoint"], {},
                        {"model": model, "messages": [{"role": "user", "content": prompt}],
                         "temperature": 0.1, "max_tokens": 1200})
        text = data["choices"][0]["message"]["content"]
    elif name == "gemini":
        url = cfg["endpoint"].format(model=model, key=key)
        data = _request(url, {}, {"contents": [{"parts": [{"text": prompt}]}],
                                  "generationConfig": {"temperature": 0.1}})
        text = "".join(p.get("text", "") for c in data.get("candidates", [])
                       for p in c.get("content", {}).get("parts", []))
    elif name in ("groq", "huggingface"):
        url = cfg["endpoint"]
        data = _request(url, {"Authorization": "Bearer " + key},
                        {"model": model, "messages": [{"role": "user", "content": prompt}],
                         "temperature": 0.1, "max_tokens": 1200})
        text = data["choices"][0]["message"]["content"]
    elif name == "openai":
        data = _request(cfg["endpoint"], {"Authorization": "Bearer " + key},
                        {"model": model, "input": prompt})
        text = "".join(x.get("text", "") for item in data.get("output", [])
                       for x in item.get("content", []) if x.get("type") == "output_text")
    else:
        data = _request(cfg["endpoint"], {"x-api-key": key, "anthropic-version": "2023-06-01"},
                        {"model": model, "max_tokens": 1200,
                         "messages": [{"role": "user", "content": prompt}]})
        text = "".join(x.get("text", "") for x in data.get("content", []))
    return {"provider": name, "status": "ok" if text else "empty_response",
            "model": model, "text": text, "received_at": datetime.now(timezone.utc).isoformat(),
            "analysis_only": True, "trade_execution": "disabled", "orders_placed": False}

def free_first_consensus(prompt):
    """Query configured free-tier providers only; report disagreement instead of inventing consensus."""
    results, errors = [], []
    for name in ("llm7", "gemini", "groq", "huggingface"):
        cfg = PROVIDERS[name]
        if not cfg.get("anonymous") and not os.getenv(cfg["env"]):
            continue
        try:
            results.append(ask_provider(name, prompt))
        except Exception as exc:
            errors.append({"provider": name, "error_type": type(exc).__name__,
                           "detail": str(exc)[:900]})
    return {"status": "ok" if results else ("provider_error" if errors else "no_free_provider_configured"),
            "responses": results, "errors": errors,
            "consensus": "REQUIRES_INDEPENDENT_VALIDATION" if len(results) > 1 else "NOT_ESTABLISHED",
            "trade_execution": "disabled", "orders_placed": False, "exness_access": "not_used"}
