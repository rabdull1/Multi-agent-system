"""Optional LLM backing (stdlib only, via urllib).

If an API key is present in env/.env, agents use the LLM; otherwise they
fall back to deterministic rule-based behaviour so the whole system runs
offline with zero setup.
"""
from __future__ import annotations

import json
import os
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional


def load_dotenv() -> None:
    """Load .env files walking up from cwd (closest file wins).

    Deliberately does NOT stop at the first .env found: an empty/partial
    project .env (e.g. copied from .env.example before pasting the key)
    must not hide a valid key in a parent folder. Empty values never
    override a real one, and a pre-set non-empty environment variable
    always wins. Handles BOM (utf-8-sig) and `export KEY=` prefixes.
    """
    curr = Path.cwd()
    for _ in range(4):
        candidate = curr / ".env"
        if candidate.is_file():
            try:
                lines = candidate.read_text(encoding="utf-8-sig", errors="replace").splitlines()
            except OSError:
                lines = []
            for line in lines:
                line = line.strip()
                if line.startswith("export "):
                    line = line[len("export "):].lstrip()
                if line and not line.startswith("#") and "=" in line:
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip('"').strip("'")
                    if key and val and not os.environ.get(key):
                        os.environ[key] = val
        if curr.parent == curr:
            break
        curr = curr.parent


_RETRYABLE_HTTP = {429, 500, 502, 503, 504}


def _post(url: str, payload: dict, headers: dict, timeout: int = 45, retries: int = 2) -> dict:
    """POST JSON with retry/backoff on 429/5xx and network errors.

    Parallel mode fires several LLM calls at once, which easily trips free-tier
    rate limits (429) or slow responses -- retrying with backoff (2s, 4s)
    instead of failing the agent outright. Non-retryable errors (401/403/404,
    e.g. a bad key or model name) raise immediately with the provider's
    message so the UI shows the real reason.
    """
    body = json.dumps(payload).encode("utf-8")
    ctx = ssl._create_unverified_context()  # same fallback style as coding_agent.py
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": "application/json", **headers}, method="POST")
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            last_exc = RuntimeError(f"LLM HTTP {e.code}: {detail or e.reason}")
            if e.code not in _RETRYABLE_HTTP or attempt >= retries:
                raise last_exc from e
        except (urllib.error.URLError, TimeoutError, ssl.SSLError, OSError) as e:
            last_exc = RuntimeError(f"LLM network error: {e}")
            if attempt >= retries:
                raise last_exc from e
        time.sleep(2 * (attempt + 1))  # backoff: 2s, then 4s
    raise last_exc  # unreachable,keeps type checkers happy


class LLMClient:
    """Tiny chat client: OpenAI-compatible (OpenAI/Groq/Ollama/...) or Gemini."""

    def __init__(self, provider: str, model: str, api_key: str = "", base_url: str = ""):
        self.provider = provider
        self.model = model
        self.api_key = api_key
        self.base_url = base_url

    def __call__(self, system_prompt: str, user_prompt: str) -> str:
        if self.provider == "gemini":
            url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
                   f"{self.model}:generateContent?key={self.api_key}")
            res = _post(url, {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            }, {})
            candidates = res.get("candidates") or []
            if not candidates:
                raise RuntimeError(f"Gemini returned no candidates: {str(res)[:300]}")
            parts = candidates[0].get("content", {}).get("parts", [])
            return "\n".join(p.get("text", "") for p in parts).strip()
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        res = _post(f"{self.base_url.rstrip('/')}/chat/completions", {
            "model": self.model, "temperature": 0.3,
            "messages": [{"role": "system", "content": system_prompt},
                         {"role": "user", "content": user_prompt}],
        }, headers)
        return res["choices"][0]["message"]["content"].strip()


def create_llm(provider: Optional[str] = None, model: Optional[str] = None) -> Optional[Callable[[str, str], str]]:
    """Return an LLM callable, or None (offline rule-based mode)."""
    load_dotenv()
    provider = (provider or "").lower() or None
    if provider is None:
        if os.getenv("GEMINI_API_KEY"):
            provider = "gemini"
        elif os.getenv("GROQ_API_KEY"):
            provider = "groq"
        elif os.getenv("OPENAI_API_KEY"):
            provider = "openai"
        elif os.getenv("OLLAMA_BASE_URL"):
            provider = "ollama"
        else:
            return None
    if provider == "gemini":
        return LLMClient("gemini", model or os.getenv("GEMINI_MODEL", "gemini-flash-latest"),
                         os.getenv("GEMINI_API_KEY", ""))
    if provider == "groq":
        return LLMClient(provider, model or os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
                         os.getenv("GROQ_API_KEY", ""), "https://api.groq.com/openai/v1")
    if provider == "ollama":
        return LLMClient(provider, model or os.getenv("OLLAMA_MODEL", "qwen2.5-coder:latest"),
                         "ollama", os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1"))
    if provider == "openai":
        return LLMClient(provider, model or os.getenv("OPENAI_MODEL", "gpt-4o"),
                         os.getenv("OPENAI_API_KEY", ""), os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    raise ValueError(f"Unknown provider {provider!r}: use gemini, groq, openai or ollama")
