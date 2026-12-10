"""Which models a saved key can reach, and which of them cost nothing.

The owner pastes a key and the panel used to say only "saved". Nothing said
*which model* that key may call, so a retired model name (`gemini-2.5-flash` →
404) or a paid-only pick looked identical to a working one. This module asks
the vendor's own model listing with the saved key and marks the free ones:

  openrouter  pricing.prompt == pricing.completion == 0  (the `:free` models)
  google      flash / lite / gemma — the free tier of AI Studio
  groq        every model on the free tier, rate-limited
  mistral     every model on the free experiment tier, rate-limited
  openai/anthropic/deepseek   no free tier: listed, none free
  ollama/custom               your own machine: free by definition

A failed lookup returns the static fallback list with ``fallback: true`` and the
vendor's reason in ``detail`` — never a silent empty panel, and never a free
label guessed from a model name we did not get from the vendor.
"""
from __future__ import annotations

import re
import time
from typing import Any

import httpx

from . import keys, providers

TIMEOUT = 12.0
CACHE_TTL = 300.0

# Last-resort suggestions when the vendor cannot be asked (offline, blocked
# domain, 429 on the listing itself). Marked `fallback` so the panel can say so.
_FALLBACK: dict[str, tuple[str, ...]] = {
    "google": ("gemini-3.5-flash", "gemini-flash-lite-latest", "gemini-3.1-flash-lite"),
    "openrouter": (
        "deepseek/deepseek-r1:free",
        "meta-llama/llama-3.3-70b-instruct:free",
        "qwen/qwen-2.5-72b-instruct:free",
    ),
    "groq": ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"),
    "mistral": ("open-mistral-nemo", "mistral-small-latest", "open-mixtral-8x7b"),
    "ollama": ("llama3.1", "qwen2.5", "mistral"),
}

_NO_CHAT = re.compile(
    r"(image|imagen|veo|tts|audio|embedding|moderation|whisper|dall-e|realtime|flux|sdxl|stable-diffusion)", re.I)
_GOOGLE_FREE = re.compile(r"(flash|lite|gemma)", re.I)
_OPENAI_CHAT = re.compile(r"^(gpt|o1|o3|o4|chatgpt)", re.I)

_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _row(mid: str, free: bool, note: str = "", context: Any = None) -> dict[str, Any]:
    return {"id": mid, "free": free, "note": note, "context": context}


def _split(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for r in rows:
        mid = str(r.get("id") or "").strip()
        if not mid or mid in seen or _NO_CHAT.search(mid):
            continue
        seen.add(mid)
        out.append({**r, "id": mid})
    return out


async def _from_openrouter(client: httpx.AsyncClient, p: providers.Provider, key: str) -> list[dict[str, Any]]:
    r = await client.get(f"{p.base_url.rstrip('/')}/models")
    r.raise_for_status()
    rows = []
    for m in r.json().get("data", []):
        arch = m.get("architecture") or {}
        if "image" in (arch.get("output_modalities") or []):
            continue
        price = m.get("pricing") or {}
        try:
            free = float(price.get("prompt", "1")) == 0 and float(price.get("completion", "1")) == 0
        except (TypeError, ValueError):
            free = False
        rows.append(_row(str(m.get("id", "")), free,
                         "free on OpenRouter" if free else "", m.get("context_length")))
    return rows


async def _from_google(client: httpx.AsyncClient, p: providers.Provider, key: str) -> list[dict[str, Any]]:
    r = await client.get(f"{p.base_url.rstrip('/')}/models", headers={"x-goog-api-key": key})
    r.raise_for_status()
    rows = []
    for m in r.json().get("models", []):
        methods = m.get("supportedGenerationMethods") or []
        if methods and "generateContent" not in methods:
            continue
        mid = str(m.get("name", "")).split("/")[-1]
        free = bool(_GOOGLE_FREE.search(mid))
        rows.append(_row(mid, free, "free tier" if free else "needs billing", m.get("inputTokenLimit")))
    return rows


async def _from_openai_list(client: httpx.AsyncClient, p: providers.Provider, key: str,
                            free: bool, note: str, only_chat: bool = False) -> list[dict[str, Any]]:
    r = await client.get(f"{p.base_url.rstrip('/')}/models",
                         headers={"authorization": f"Bearer {key}"})
    r.raise_for_status()
    rows = [
        _row(str(m.get("id", "")), free, note)
        for m in r.json().get("data", [])
        if not only_chat or _OPENAI_CHAT.search(str(m.get("id", "")))
    ]
    return rows


async def _from_ollama(client: httpx.AsyncClient, p: providers.Provider, key: str) -> list[dict[str, Any]]:
    base = p.base_url.rstrip("/")
    r = await client.get(f"{base}/api/tags")
    r.raise_for_status()
    rows = [_row(str(m.get("name", "")).split(":")[0], True, "local: no cost") for m in r.json().get("models", [])]
    if not rows:
        r = await client.get(f"{base}/v1/models")
        r.raise_for_status()
        rows = [_row(str(m.get("id", "")), True, "local: no cost") for m in r.json().get("data", [])]
    return rows


async def _ask(client: httpx.AsyncClient, p: providers.Provider, key: str) -> list[dict[str, Any]]:
    if p.id == "openrouter":
        return await _from_openrouter(client, p, key)
    if p.id == "google":
        return await _from_google(client, p, key)
    if p.id == "anthropic":
        r = await client.get(f"{p.base_url.rsplit('/messages', 1)[0]}/models",
                             headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
        r.raise_for_status()
        return [_row(str(m.get("id", "")), False, "paid per token") for m in r.json().get("data", [])]
    if p.id == "groq":
        return await _from_openai_list(client, p, key, True, "free tier, rate-limited")
    if p.id == "mistral":
        return await _from_openai_list(client, p, key, True, "free tier, rate-limited")
    if p.id == "ollama":
        return await _from_ollama(client, p, key)
    return await _from_openai_list(client, p, key, False, "paid per token", only_chat=True)


def _provider_for(name: str) -> providers.Provider | None:
    return next((p for p in providers.REGISTRY if name in p.key_envs()), None)


def _key_of(p: providers.Provider, name: str) -> str:
    """The key saved under the name the panel asked about, else any alias of
    the same provider (GOOGLE_AI_STUDIO_KEY and GEMINI_API_KEY are one brain)."""
    return keys.value(name) or p.key()


def _payload(p: providers.Provider | None, rows: list[dict[str, Any]], detail: str,
             fallback: bool = False) -> dict[str, Any]:
    # Free ones first, so the panel's list opens with what costs nothing.
    models = sorted(_split(rows), key=lambda m: not m["free"])
    free = [m for m in models if m["free"]]
    return {
        "ok": bool(models),
        "provider": p.id if p else "",
        "label": p.label if p else "",
        "key_env": p.key_env if p else "",
        "key_envs": list(p.key_envs()) if p else [],
        "model_env": p.model_env if p else "",
        "main": bool(p) and providers.main_id() == p.id,
        "current": p.model() if p else "",
        "model": p.model() if p else "",
        "models": models[:40],
        "free": free[:20],
        "paid": [m["id"] for m in models if not m["free"]][:20],
        "fallback": fallback,
        "detail": detail,
    }


async def models_for(name: str, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """Every model the credential behind `name` can call, free ones first."""
    name = (name or "").strip()
    p = _provider_for(name)
    if p is None:
        return _payload(None, [], "this credential is not a brain key — it has no models to list")

    hit = _CACHE.get(p.id)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]

    key = _key_of(p, name)
    if not key and p.id not in ("ollama", "custom"):
        return _payload(p, [], f"{p.key_env} is not set yet — paste the key first")
    if p.id == "custom":
        return _payload(p, [], "a custom endpoint has no model list; set the model name by hand")

    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True)
    try:
        rows = await _ask(client, p, key)
        out = _payload(p, rows, f"asked {p.label} for its model list")
        _CACHE[p.id] = (time.time(), out)
        return out
    except Exception as exc:  # noqa: BLE001 — a dead listing must not break the panel
        detail = f"could not ask {p.label}: {' '.join(str(exc).split())[:160]}"
        rows = [_row(m, True, "suggested free model") for m in _FALLBACK.get(p.id, ())]
        if not rows:
            rows = [_row(m, False, "known model — free tier not confirmed") for m in p.models]
        return _payload(p, rows, detail, fallback=True)
    finally:
        if own:
            await client.aclose()


def cached(name: str) -> dict[str, Any] | None:
    """What we last learned about this credential's models, without asking again.

    A status line must not turn into a network round trip per provider, so it
    reads only what a recent ask already put here.
    """
    p = _provider_for((name or "").strip())
    hit = _CACHE.get(p.id) if p else None
    if not hit or time.time() - hit[0] >= CACHE_TTL:
        return None
    return hit[1]


def pick(name: str, model: str) -> dict[str, Any]:
    """Store the chosen model for that provider's own model env var, so the
    choice is what she actually calls — not a chip that only looks chosen."""
    p = _provider_for((name or "").strip())
    if p is None:
        raise ValueError(f"{name or '(blank)'} is not a brain key")
    model = (model or "").strip()
    if model and not re.fullmatch(r"[A-Za-z0-9._:/@-]{1,90}", model):
        raise ValueError(f"{model!r} is not a model id")
    keys.set_value(p.model_env, model)
    return {"ok": True, "provider": p.id, "model_env": p.model_env, "model": p.model()}
