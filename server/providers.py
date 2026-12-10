"""Cloud brain providers for ELLA.

One registry, one call shape, ten backends: Anthropic (Claude), OpenAI
(ChatGPT), Google (Gemini), OpenRouter, Groq, Mistral, DeepSeek, Azure OpenAI,
a local Ollama, and any custom OpenAI-compatible endpoint. Keys live in the
environment only and are never sent to the browser.

A caller asks for a reply; this module walks the ordered chain
(`ELLA_LLM_CHAIN`, default below), skips providers with no key, retries a
transient failure with jittered backoff, and records every turn in a bounded
cost ledger so the HUD can show spend per provider.

Env
  ELLA_LLM_CHAIN        order, e.g. "anthropic,openai,google,openrouter"
  ELLA_LLM_PROVIDER     main brain: that provider answers first, the rest stay as fallback
  ELLA_LLM_MODEL        force one model id (any provider)
  ELLA_LLM_MAX_TOKENS   hard cap for one reply (default 900)
  ANTHROPIC_API_KEY / OPENAI_API_KEY / GEMINI_API_KEY / OPENROUTER_API_KEY
  GROQ_API_KEY / MISTRAL_API_KEY / DEEPSEEK_API_KEY / AZURE_OPENAI_KEY
  ELLA_CUSTOM_LLM_URL + ELLA_CUSTOM_LLM_KEY + ELLA_CUSTOM_LLM_MODEL
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, AsyncIterator

import httpx

MAX_TOKENS_CAP = 4000
DEFAULT_MAX_TOKENS = 900
RETRIES = 3


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    kind: str                      # anthropic | openai | azure | google
    base_url: str
    key_env: str
    model_env: str
    default_model: str
    models: tuple[str, ...] = ()
    price_in: float = 0.0          # USD per 1M input tokens
    price_out: float = 0.0         # USD per 1M output tokens
    note: str = ""
    aliases: tuple[str, ...] = ()  # other names the same key is saved under

    def key_envs(self) -> tuple[str, ...]:
        """Every variable this key may live in: its own, then the aliases.

        A Google AI Studio key is often exported as GOOGLE_AI_STUDIO_KEY, and
        the brain has to find it there too, not only under GEMINI_API_KEY."""
        return (self.key_env, *self.aliases)

    def key(self) -> str:
        for env in self.key_envs():
            value = os.environ.get(env, "").strip()
            if value:
                return value
        return ""

    def model(self) -> str:
        return os.environ.get(self.model_env, "").strip() or self.default_model

    def configured(self) -> bool:
        if self.id == "azure":
            return bool(self.key() and os.environ.get("AZURE_OPENAI_ENDPOINT"))
        if self.id == "ollama":
            # Opt-in: only counts as configured when the URL is set explicitly, so
            # the HUD never claims a brain is reachable that has not been probed.
            return bool(os.environ.get("ELLA_OLLAMA_URL"))
        if self.id == "custom":
            return bool(os.environ.get("ELLA_CUSTOM_LLM_URL") or os.environ.get("ELLA_LLM_URL"))
        return bool(self.key())


# Prices are list prices at authoring time and only feed an estimate; override
# any of them with ELLA_PRICE_<PROVIDER>_IN / _OUT.
REGISTRY: tuple[Provider, ...] = (
    Provider(
        id="anthropic", label="Claude", kind="anthropic",
        base_url="https://api.anthropic.com/v1/messages",
        key_env="ANTHROPIC_API_KEY", model_env="ELLA_CLAUDE_MODEL",
        default_model="claude-sonnet-4-5",
        models=("claude-sonnet-4-5", "claude-opus-4-1", "claude-haiku-4-5"),
        price_in=3.0, price_out=15.0,
        note="Best long-form reasoning and tool use.",
    ),
    Provider(
        id="openai", label="ChatGPT", kind="openai",
        base_url="https://api.openai.com/v1",
        key_env="OPENAI_API_KEY", model_env="ELLA_OPENAI_MODEL",
        default_model="gpt-4.1-mini",
        models=("gpt-4.1", "gpt-4.1-mini", "gpt-4o", "o4-mini"),
        price_in=0.4, price_out=1.6,
        note="Fastest general answer, good JSON adherence.",
    ),
    Provider(
        id="google", label="Gemini (Google AI Studio)", kind="google",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        key_env="GEMINI_API_KEY", model_env="ELLA_GEMINI_MODEL",
        default_model="gemini-flash-latest",
        models=("gemini-flash-latest", "gemini-3.5-flash", "gemini-pro-latest"),
        price_in=0.3, price_out=2.5,
        note="Very large context; good for long transcripts. flash-latest follows Google's current model.",
        aliases=("GOOGLE_AI_STUDIO_KEY",),
    ),
    Provider(
        id="openrouter", label="OpenRouter", kind="openai",
        base_url="https://openrouter.ai/api/v1",
        key_env="OPENROUTER_API_KEY", model_env="ELLA_OPENROUTER_MODEL",
        default_model="anthropic/claude-sonnet-4.5",
        models=("anthropic/claude-sonnet-4.5", "openai/gpt-4.1", "google/gemini-2.5-flash"),
        price_in=3.0, price_out=15.0,
        note="One key, many vendors; fails over across them.",
    ),
    Provider(
        id="groq", label="Groq", kind="openai",
        base_url="https://api.groq.com/openai/v1",
        key_env="GROQ_API_KEY", model_env="ELLA_GROQ_MODEL",
        default_model="llama-3.3-70b-versatile",
        models=("llama-3.3-70b-versatile",),
        price_in=0.59, price_out=0.79,
        note="Lowest latency; good for the spoken one-liner.",
    ),
    Provider(
        id="mistral", label="Mistral", kind="openai",
        base_url="https://api.mistral.ai/v1",
        key_env="MISTRAL_API_KEY", model_env="ELLA_MISTRAL_MODEL",
        default_model="mistral-large-latest",
        models=("mistral-large-latest", "mistral-small-latest"),
        price_in=2.0, price_out=6.0,
    ),
    Provider(
        id="deepseek", label="DeepSeek", kind="openai",
        base_url="https://api.deepseek.com/v1",
        key_env="DEEPSEEK_API_KEY", model_env="ELLA_DEEPSEEK_MODEL",
        default_model="deepseek-chat",
        models=("deepseek-chat", "deepseek-reasoner"),
        price_in=0.27, price_out=1.1,
        note="Cheapest reasoning tier.",
    ),
    Provider(
        id="azure", label="Azure OpenAI", kind="azure",
        base_url="",
        key_env="AZURE_OPENAI_KEY", model_env="ELLA_AZURE_DEPLOYMENT",
        default_model="gpt-4.1-mini",
        price_in=0.4, price_out=1.6,
        note="Keeps traffic inside your own cloud tenant.",
    ),
    Provider(
        id="ollama", label="Local", kind="openai",
        base_url=os.environ.get("ELLA_OLLAMA_URL", "http://127.0.0.1:11434"),
        key_env="ELLA_OLLAMA_KEY", model_env="ELLA_OLLAMA_MODEL",
        default_model=os.environ.get("ELLA_OLLAMA_MODEL", "llama3.1"),
        price_in=0.0, price_out=0.0,
        note="Offline brain: no key, no cost, nothing leaves the machine.",
    ),
    Provider(
        id="custom", label="Custom", kind="openai",
        base_url=os.environ.get("ELLA_CUSTOM_LLM_URL", ""),
        key_env="ELLA_CUSTOM_LLM_KEY", model_env="ELLA_CUSTOM_LLM_MODEL",
        default_model="default",
        note="Any OpenAI-compatible URL: vLLM, LM Studio, your own gateway.",
    ),
)

BY_ID = {p.id: p for p in REGISTRY}
DEFAULT_CHAIN = ("anthropic", "openai", "google", "openrouter", "groq", "deepseek", "ollama")

_TURNS: deque[dict[str, Any]] = deque(maxlen=200)
_TOTALS: dict[str, dict[str, float]] = {}


class ProviderError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status

    @property
    def retryable(self) -> bool:
        return self.status in (408, 409, 425, 429, 500, 502, 503, 504, 529)


def _short(detail: str) -> str:
    """One line a person can act on: the vendor's own message when it sent one."""
    m = re.search(r'"message"\s*:\s*"([^"]{1,150})"', detail)
    if m:
        return m.group(1)
    return " ".join(detail.split())[:150]


def why(attempts: list[str]) -> str:
    """Why the chain gave up, per provider, in the order they were tried."""
    tried: dict[str, str] = {}
    for row in attempts:
        pid, _, rest = row.partition("#")
        detail = rest.partition(": ")[2] if "#" in row else rest[1:]
        detail = detail.strip()
        if not detail or detail.lower().startswith("giving up"):
            continue
        tried[pid] = _short(detail)
    return " · ".join(f"{pid}: {reason}" for pid, reason in tried.items())[:300]


def _price(p: Provider, which: str) -> float:
    raw = os.environ.get(f"ELLA_PRICE_{p.id.upper()}_{which.upper()}", "").strip()
    default = p.price_out if which == "out" else p.price_in
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _record(entry: dict[str, Any]) -> None:
    _TURNS.append(entry)
    total = _TOTALS.setdefault(entry["provider"], {"calls": 0, "tokens_in": 0, "tokens_out": 0, "usd": 0.0})
    total["calls"] += 1
    total["tokens_in"] += entry["tokens_in"]
    total["tokens_out"] += entry["tokens_out"]
    total["usd"] = round(total["usd"] + entry["usd"], 6)


def ledger() -> dict[str, Any]:
    return {"totals": _TOTALS, "recent": list(_TURNS)[-20:],
            "usd_all": round(sum(t["usd"] for t in _TOTALS.values()), 6)}


# ── what this process already knows, so a turn does not spend itself on it ──
#
# A quota error or a retired model name is not a transient fault: retrying it on
# the next turn costs a round trip and a second of latency before it fails the
# same way. These two tables are that memory — who is cooling down and why, and
# what a vendor last said was left. Nothing here is invented: a remaining figure
# exists only when the vendor put it in a response header.

_COOLDOWN: dict[str, tuple[float, str]] = {}
COOLDOWN_SECS = {"out of quota": 900.0, "refused": 3600.0}
_LIMITS: dict[str, dict[str, Any]] = {}

# 4xx codes where the same request can still work: the shape of our request was
# wrong (400/422), the network timed out (408), or one model name is gone (404),
# which the ladder already steps past by itself.
_RETRY_MAY_HELP = {400, 404, 408, 422}


def _hard_reason(status: int) -> str:
    """Why a retry cannot help, or "" when it can.

    The class of the refusal decides it, not a per-provider list: a 429 recovers
    on its own after a while, while any other 4xx on our request means the key,
    the plan or the access has to be changed before the same call can work.
    """
    if status == 429:
        return "out of quota"
    if status in _RETRY_MAY_HELP or not 400 <= status < 500:
        return ""
    return "refused"


def note_fail(pid: str, status: int) -> None:
    """Remember a refusal a retry cannot fix, so the next turn starts past it."""
    reason = _hard_reason(status)
    if not reason or pid not in BY_ID:
        return
    _COOLDOWN[pid] = (time.time() + COOLDOWN_SECS[reason], reason)


def note_ok(pid: str) -> None:
    _COOLDOWN.pop(pid, None)


def cooling() -> dict[str, dict[str, Any]]:
    """Brains this process is staying away from right now, and for how long."""
    now = time.time()
    out: dict[str, dict[str, Any]] = {}
    for pid, (until, reason) in list(_COOLDOWN.items()):
        if until <= now:
            _COOLDOWN.pop(pid, None)
            continue
        out[pid] = {"reason": reason, "secs": int(until - now)}
    return out


def _num(raw: Any) -> float | None:
    try:
        return float(str(raw).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def note_limits(pid: str, headers: Any) -> None:
    """Keep the last real remaining figure a vendor sent — Anthropic and the
    OpenAI family send one in headers; Google sends none, so it stays unknown."""
    if not hasattr(headers, "items"):
        return
    low = {str(k).lower(): v for k, v in headers.items()}
    tok = _num(low.get("anthropic-ratelimit-tokens-remaining")
               or low.get("x-ratelimit-remaining-tokens"))
    req = _num(low.get("anthropic-ratelimit-requests-remaining")
               or low.get("x-ratelimit-remaining-requests"))
    if tok is None and req is None:
        return
    _LIMITS[pid] = {
        "tokens": tok, "requests": req,
        "reset": str(low.get("anthropic-ratelimit-tokens-reset")
                     or low.get("x-ratelimit-reset-tokens") or ""),
        "source": "vendor response header", "at": round(time.time()),
    }


def limits() -> dict[str, dict[str, Any]]:
    return {pid: dict(row) for pid, row in _LIMITS.items()}


_STREAM_LAST: dict[str, Any] = {}


def stream_last() -> dict[str, Any]:
    """Who actually answered the last streamed turn.

    `stream()` used to leave no trace, so the caller credited the head of the
    chain whether or not it was the provider that spoke.
    """
    return dict(_STREAM_LAST)


def standby_note(leader: str) -> str:
    """One honest line when the turn starts on a brain other than the one that
    just failed — the reason, then who is answering instead."""
    away = cooling()
    lead = BY_ID.get(leader)
    if not away or not lead:
        return ""
    parts = []
    for pid, row in away.items():
        if pid == leader or pid not in BY_ID:
            continue
        parts.append(f"{BY_ID[pid].label} {row['reason']}")
    if not parts:
        return ""
    return f"{' and '.join(parts)} — answering from {lead.label}."


def chain() -> list[Provider]:
    forced = os.environ.get("ELLA_LLM_PROVIDER", "").strip().lower()
    names = [n.strip().lower() for n in os.environ.get("ELLA_LLM_CHAIN", "").split(",") if n.strip()]
    order = names or list(DEFAULT_CHAIN)
    if (os.environ.get("ELLA_LLM_URL") or os.environ.get("ELLA_CUSTOM_LLM_URL")) and "custom" not in order:
        order.append("custom")
    rest = [BY_ID[n] for n in order if n in BY_ID and BY_ID[n].configured()]
    if forced in BY_ID:
        # A "main brain" leads, and the others stay behind it as fallback: a
        # Google quota error must not leave her without a voice.
        first = BY_ID[forced] if BY_ID[forced].configured() else None
        return ([first] if first else []) + [p for p in rest if p.id != forced]
    return rest


def configured() -> bool:
    return bool(chain())


def main_id() -> str:
    """Which brain answers first: the one forced by ELLA_LLM_PROVIDER, else the
    first configured provider in the chain. Empty when no brain has a key."""
    ordered = chain()
    return ordered[0].id if ordered else ""


def catalog() -> list[dict[str, Any]]:
    """What the HUD shows. Never the key, only whether one is present."""
    return [
        {
            "id": p.id, "label": p.label, "kind": p.kind,
            "configured": p.configured(),
            "model": p.model(), "models": list(p.models),
            "key_env": p.key_env, "key_envs": list(p.key_envs()), "aliases": list(p.aliases),
            "model_env": p.model_env, "note": p.note,
            "main": p.id == main_id(),
            "price_in": _price(p, "in"), "price_out": _price(p, "out"),
        }
        for p in REGISTRY
    ]


def _split(messages: list[dict[str, str]]) -> tuple[str, list[dict[str, str]]]:
    system = "\n".join(m["content"] for m in messages if m.get("role") == "system")
    rest = [m for m in messages if m.get("role") != "system"]
    return system, rest


async def _post(client: httpx.AsyncClient, url: str, *, headers: dict[str, str],
                body: dict[str, Any], provider: str = "") -> dict[str, Any]:
    r = await client.post(url, headers=headers, json=body)
    if provider:
        note_limits(provider, r.headers)
    if r.status_code >= 400:
        raise ProviderError(r.status_code, f"{r.status_code}: {r.text[:300]}")
    return r.json()


async def _call_anthropic(client: httpx.AsyncClient, p: Provider, messages: list[dict[str, str]],
                          model: str, temperature: float, max_tokens: int,
                          json_mode: bool) -> tuple[str, int, int]:
    system, rest = _split(messages)
    body: dict[str, Any] = {
        "model": model, "max_tokens": max_tokens, "temperature": temperature,
        "messages": [{"role": m["role"], "content": m["content"]} for m in rest],
    }
    if system:
        body["system"] = system
    if json_mode:
        body["system"] = (system + "\nReturn only a JSON object.").strip()
    data = await _post(client, p.base_url, headers={
        "x-api-key": p.key(), "anthropic-version": "2023-06-01", "content-type": "application/json",
    }, body=body, provider=p.id)
    text = "".join(c.get("text", "") for c in data.get("content", []) if c.get("type") == "text")
    usage = data.get("usage") or {}
    return text.strip(), int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))


async def _call_openai(client: httpx.AsyncClient, p: Provider, messages: list[dict[str, str]],
                       model: str, temperature: float, max_tokens: int,
                       json_mode: bool) -> tuple[str, int, int]:
    body: dict[str, Any] = {"messages": messages, "temperature": temperature,
                            "max_tokens": max_tokens, "stream": False}
    if p.kind == "azure":
        endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
        url = f"{endpoint}/openai/deployments/{model}/chat/completions?api-version=2024-08-01-preview"
        headers = {"api-key": p.key(), "content-type": "application/json"}
    else:
        base = (os.environ.get("ELLA_LLM_URL") if p.id == "custom" else "")
        base = base or (os.environ.get("ELLA_CUSTOM_LLM_URL") if p.id == "custom" else "") or p.base_url
        base = base.rstrip("/")
        url = base if base.endswith("/chat/completions") else base + "/chat/completions"
        headers = {"content-type": "application/json"}
        if p.key():
            headers["authorization"] = f"Bearer {p.key()}"
        if p.id == "openrouter":
            headers["HTTP-Referer"] = "https://code.ml.ai"
            headers["X-Title"] = "ELLA"
        body["model"] = model
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    data = await _post(client, url, headers=headers, body=body, provider=p.id)
    choice = (data.get("choices") or [{}])[0]
    text = str((choice.get("message") or {}).get("content", "")).strip()
    usage = data.get("usage") or {}
    return text, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))


async def _call_google(client: httpx.AsyncClient, p: Provider, messages: list[dict[str, str]],
                       model: str, temperature: float, max_tokens: int,
                       json_mode: bool) -> tuple[str, int, int]:
    system, rest = _split(messages)
    body: dict[str, Any] = {
        "contents": [{"role": "model" if m["role"] == "assistant" else "user",
                      "parts": [{"text": m["content"]}]} for m in rest],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
    }
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    data = await _post(client, f"{p.base_url}/models/{model}:generateContent", headers={
        "x-goog-api-key": p.key(), "content-type": "application/json",
    }, body=body, provider=p.id)
    cand = (data.get("candidates") or [{}])[0]
    text = "".join(part.get("text", "") for part in (cand.get("content") or {}).get("parts", []))
    usage = data.get("usageMetadata") or {}
    return text.strip(), int(usage.get("promptTokenCount", 0)), int(usage.get("candidatesTokenCount", 0))


_CALLERS = {"anthropic": _call_anthropic, "openai": _call_openai,
            "azure": _call_openai, "google": _call_google}


@dataclass
class Reply:
    text: str = ""
    provider: str = ""
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    usd: float = 0.0
    ms: int = 0
    attempts: list[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.attempts is None:
            self.attempts = []

    def as_dict(self) -> dict[str, Any]:
        return {"text": self.text, "provider": self.provider, "model": self.model,
                "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                "usd": round(self.usd, 6), "ms": self.ms, "attempts": self.attempts}


_SHARED: httpx.AsyncClient | None = None


def _client() -> httpx.AsyncClient:
    """One keep-alive client for the whole process.

    A fresh client per turn pays a TCP + TLS handshake before the first token;
    on a cold connection that is most of the wait for a short reply. Reusing the
    pool removes it from every turn after the first.
    """
    global _SHARED
    if _SHARED is None or _SHARED.is_closed:
        _SHARED = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=6.0, read=90.0, write=30.0, pool=10.0),
            limits=httpx.Limits(max_connections=24, max_keepalive_connections=12,
                                keepalive_expiry=120.0),
        )
    return _SHARED


async def aclose() -> None:
    global _SHARED
    if _SHARED is not None and not _SHARED.is_closed:
        await _SHARED.aclose()
    _SHARED = None


def fastest_first(provs: list[Provider]) -> list[Provider]:
    """Order by what this process has measured, keeping declared order for ties.

    Nothing measured yet → the configured order stands; after a few turns the
    quickest answering provider leads, so the owner waits on the fast one. A
    provider that just refused on quota or key goes behind the others: it stays
    in the chain as a last resort, but the turn does not start on it.
    """
    seen: dict[str, list[int]] = {}
    for row in list(_TURNS)[-60:]:
        if row.get("ms"):
            seen.setdefault(row["provider"], []).append(int(row["ms"]))
    away = cooling()
    if not seen and not away:
        return provs

    def rank(item: tuple[int, Provider]) -> tuple[int, float, int]:
        i, p = item
        ms = seen.get(p.id)
        return (1 if p.id in away else 0, sum(ms) / len(ms) if ms else 1e9, i)

    return [p for _, p in sorted(enumerate(provs), key=rank)]


GEMINI_FALLBACKS = ("gemini-flash-lite-latest", "gemini-2.5-flash-lite", "gemini-3.1-flash-lite")


def _model_ladder(p: Provider, base: str) -> list[str]:
    """Which model names to try on this provider, in order.

    A rate-limited (429) or retired (404) model used to end the whole turn while
    the same key still reached a lighter free model. Google's free quota is per
    model per minute, so rotating is real headroom, not a retry in disguise.
    """
    out = [base]
    if p.kind == "google":
        raw = os.environ.get("ELLA_GEMINI_FALLBACKS", "").strip()
        extra = [m.strip() for m in raw.split(",") if m.strip()] or list(GEMINI_FALLBACKS)
        out += [m for m in extra if m != base]
    return out


async def chat(messages: list[dict[str, str]], *, temperature: float = 0.6,
               max_tokens: int = 0, timeout: float = 45.0,
               json_mode: bool = False, only: str | None = None) -> Reply | None:
    """Walk the chain. Returns None only when nothing is configured."""
    if only and only in BY_ID:
        provs = [BY_ID[only]] if BY_ID[only].configured() else []
    else:
        provs = fastest_first(chain())
    if not provs:
        return None
    cap = min(max_tokens or int(os.environ.get("ELLA_LLM_MAX_TOKENS", DEFAULT_MAX_TOKENS) or DEFAULT_MAX_TOKENS),
              MAX_TOKENS_CAP)
    attempts: list[str] = []
    client = _client()
    for p in provs:
        caller = _CALLERS.get(p.kind)
        if not caller:
            continue
        base = os.environ.get("ELLA_LLM_MODEL") or p.model()
        for model in _model_ladder(p, base):
            for attempt in range(1, RETRIES + 1):
                t0 = time.perf_counter()
                try:
                    text, tin, tout = await asyncio.wait_for(
                        caller(client, p, messages, model, temperature, cap, json_mode), timeout=timeout)
                except asyncio.TimeoutError:
                    attempts.append(f"{p.id}#{attempt}: timeout {timeout:.0f}s")
                    await asyncio.sleep(min(4.0, 0.4 * 2 ** attempt) * (0.7 + random.random() * 0.6))
                    continue
                except ProviderError as exc:
                    attempts.append(f"{p.id}#{attempt}: {exc}")
                    note_fail(p.id, exc.status)
                    if exc.status == 429:
                        # Quota is per model, so the next name on the ladder is real
                        # headroom; retrying the same 429 spends the minute's budget
                        # and made a dead turn take about fifty seconds to say so.
                        break
                    if not exc.retryable:
                        break
                    await asyncio.sleep(min(4.0, 0.4 * 2 ** attempt) * (0.7 + random.random() * 0.6))
                    continue
                except Exception as exc:  # network, DNS, timeout, bad JSON
                    attempts.append(f"{p.id}#{attempt}: {type(exc).__name__}")
                    await asyncio.sleep(min(4.0, 0.4 * 2 ** attempt) * (0.7 + random.random() * 0.6))
                    continue
                if not text:
                    attempts.append(f"{p.id}#{attempt}: empty reply")
                    break
                ms = int((time.perf_counter() - t0) * 1000)
                usd = tin / 1_000_000 * _price(p, "in") + tout / 1_000_000 * _price(p, "out")
                note_ok(p.id)
                _record({"ts": time.time(), "provider": p.id, "model": model,
                         "tokens_in": tin, "tokens_out": tout, "usd": usd, "ms": ms})
                return Reply(text=text, provider=p.id, model=model, tokens_in=tin,
                             tokens_out=tout, usd=usd, ms=ms, attempts=attempts)
        attempts.append(f"{p.id}: giving up")
    return Reply(attempts=attempts)


async def stream(messages: list[dict[str, str]], *, temperature: float = 0.6,
                 max_tokens: int = 0, timeout: float = 45.0) -> AsyncIterator[str]:
    """Token-level streaming where the provider supports it.

    Anthropic and the OpenAI family stream server-sent events; Gemini answers in
    one piece. Any streaming failure falls back to the non-streaming path, so the
    caller always receives text.
    """
    provs = fastest_first(chain())
    if not provs:
        return
    _STREAM_LAST.clear()
    p = provs[0]
    model = os.environ.get("ELLA_LLM_MODEL") or p.model()
    cap = min(max_tokens or int(os.environ.get("ELLA_LLM_MAX_TOKENS", DEFAULT_MAX_TOKENS) or DEFAULT_MAX_TOKENS),
              MAX_TOKENS_CAP)
    try:
        client = _client()
        if p.kind == "anthropic":
            system, rest = _split(messages)
            body: dict[str, Any] = {
                "model": model, "max_tokens": cap, "temperature": temperature, "stream": True,
                "messages": [{"role": m["role"], "content": m["content"]} for m in rest],
            }
            if system:
                body["system"] = system
            async with client.stream("POST", p.base_url, headers={
                "x-api-key": p.key(), "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            }, json=body, timeout=timeout) as r:
                r.raise_for_status()
                note_ok(p.id)
                note_limits(p.id, r.headers)
                _STREAM_LAST.update({"provider": p.id, "model": model, "streamed": True})
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if not payload or payload == "[DONE]":
                        continue
                    try:
                        event = json.loads(payload)
                    except ValueError:
                        continue
                    if event.get("type") == "content_block_delta":
                        piece = (event.get("delta") or {}).get("text")
                        if piece:
                            yield piece
                return
        if p.kind == "openai":
            url = p.base_url.rstrip("/") + "/chat/completions"
            async with client.stream("POST", url, headers={
                "authorization": f"Bearer {p.key()}", "content-type": "application/json",
            }, json={"model": model, "messages": messages, "temperature": temperature,
                     "max_tokens": cap, "stream": True}, timeout=timeout) as r:
                r.raise_for_status()
                note_ok(p.id)
                note_limits(p.id, r.headers)
                _STREAM_LAST.update({"provider": p.id, "model": model, "streamed": True})
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        return
                    try:
                        event = json.loads(payload)
                    except ValueError:
                        continue
                    piece = ((event.get("choices") or [{}])[0].get("delta") or {}).get("content")
                    if piece:
                        yield piece
                return
    except Exception as exc:  # a dead stream falls back to the non-streaming chain
        code = getattr(getattr(exc, "response", None), "status_code", 0)
        if code:
            note_fail(p.id, int(code))
    reply = await chat(messages, temperature=temperature, max_tokens=cap, timeout=timeout)
    if reply and reply.text:
        _STREAM_LAST.update({"provider": reply.provider, "model": reply.model,
                             "streamed": False, "fallback": True})
        yield reply.text
        return
    if reply and reply.attempts:
        # Silence here reads on the panel as "she ignored me". Say who refused.
        raise ProviderError(502, why(reply.attempts) or "every provider failed")


def status() -> dict[str, Any]:
    provs = chain()
    return {
        "configured": bool(provs),
        "chain": [p.id for p in provs],
        "primary": provs[0].id if provs else "",
        "max_tokens": int(os.environ.get("ELLA_LLM_MAX_TOKENS", DEFAULT_MAX_TOKENS) or DEFAULT_MAX_TOKENS),
        **ledger(),
    }


# ── native tool calling ───────────────────────────────────────────────────
# One neutral message format in, three vendor dialects out:
#   {"role": "assistant", "content": "...", "tool_calls": [{"id","name","args"}]}
#   {"role": "tool", "tool_call_id": "...", "name": "...", "content": "<json>"}
# The loop lives in toolcall.py; this module only speaks vendor.


def _schema_for(kind: str, tools: list[dict[str, Any]]) -> Any:
    if kind == "anthropic":
        return [{"name": t["name"], "description": t.get("description", ""),
                 "input_schema": t.get("parameters") or {"type": "object", "properties": {}}}
                for t in tools]
    if kind == "google":
        decls = []
        for t in tools:
            params = dict(t.get("parameters") or {"type": "object", "properties": {}})
            params.pop("additionalProperties", None)
            decls.append({"name": t["name"], "description": t.get("description", ""), "parameters": params})
        return [{"functionDeclarations": decls}]
    return [{"type": "function",
             "function": {"name": t["name"], "description": t.get("description", ""),
                          "parameters": t.get("parameters") or {"type": "object", "properties": {}}}}
            for t in tools]


def _anthropic_messages(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in msgs:
        role = m.get("role")
        if role == "tool":
            block = {"type": "tool_result", "tool_use_id": m.get("tool_call_id") or "call",
                     "content": str(m.get("content") or "")[:4000]}
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list) \
                    and out[-1]["content"] and out[-1]["content"][0].get("type") == "tool_result":
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
            continue
        if role == "assistant" and m.get("tool_calls"):
            blocks: list[dict[str, Any]] = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for call in m["tool_calls"]:
                blocks.append({"type": "tool_use", "id": call.get("id") or "call",
                               "name": call["name"], "input": call.get("args") or {}})
            out.append({"role": "assistant", "content": blocks})
            continue
        out.append({"role": "assistant" if role == "assistant" else "user",
                    "content": str(m.get("content") or "")})
    return out


def _openai_messages(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in msgs:
        role = m.get("role")
        if role == "tool":
            out.append({"role": "tool", "tool_call_id": m.get("tool_call_id") or "call",
                        "content": str(m.get("content") or "")[:4000]})
        elif role == "assistant" and m.get("tool_calls"):
            out.append({"role": "assistant", "content": m.get("content") or None,
                        "tool_calls": [{"id": c.get("id") or "call", "type": "function",
                                        "function": {"name": c["name"],
                                                     "arguments": json.dumps(c.get("args") or {})}}
                                       for c in m["tool_calls"]]})
        else:
            out.append({"role": role if role in ("assistant", "user") else "user",
                        "content": str(m.get("content") or "")})
    return out


def _google_contents(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in msgs:
        role = m.get("role")
        if role == "tool":
            payload = {"result": str(m.get("content") or "")[:4000]}
            part = {"functionResponse": {"name": m.get("name") or "tool", "response": payload}}
            if out and out[-1]["role"] == "user" and out[-1]["parts"] and "functionResponse" in out[-1]["parts"][0]:
                out[-1]["parts"].append(part)
            else:
                out.append({"role": "user", "parts": [part]})
            continue
        parts: list[dict[str, Any]] = []
        if m.get("content"):
            parts.append({"text": str(m["content"])})
        for call in m.get("tool_calls") or []:
            parts.append({"functionCall": {"name": call["name"], "args": call.get("args") or {}}})
        out.append({"role": "model" if role == "assistant" else "user", "parts": parts or [{"text": ""}]})
    return out


@dataclass
class ToolReply:
    text: str = ""
    calls: list[dict[str, Any]] = None  # type: ignore[assignment]
    provider: str = ""
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    usd: float = 0.0
    ms: int = 0
    attempts: list[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.calls is None:
            self.calls = []
        if self.attempts is None:
            self.attempts = []

    def as_dict(self) -> dict[str, Any]:
        return {"text": self.text, "calls": self.calls, "provider": self.provider,
                "model": self.model, "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                "usd": round(self.usd, 6), "ms": self.ms, "attempts": self.attempts}


async def tool_turn(messages: list[dict[str, Any]], tools: list[dict[str, Any]], *,
                    temperature: float = 0.4, max_tokens: int = 700, timeout: float = 45.0,
                    only: str | None = None) -> ToolReply | None:
    """One model turn with tools attached, normalised across vendors."""
    provs = ([BY_ID[only]] if only in BY_ID and BY_ID[only].configured() else []) if only else chain()
    if not provs:
        return None
    cap = min(max_tokens or int(os.environ.get("ELLA_LLM_MAX_TOKENS", DEFAULT_MAX_TOKENS)), MAX_TOKENS_CAP)
    system, rest = _split([m for m in messages if m.get("role") == "system"]) if any(
        m.get("role") == "system" for m in messages) else ("", messages)
    rest = [m for m in messages if m.get("role") != "system"]
    attempts: list[str] = []
    async with httpx.AsyncClient(timeout=timeout) as client:
        for p in provs:
            model = os.environ.get("ELLA_LLM_MODEL") or p.model()
            t0 = time.perf_counter()
            try:
                if p.kind == "anthropic":
                    body: dict[str, Any] = {
                        "model": model, "max_tokens": cap, "temperature": temperature,
                        "tools": _schema_for("anthropic", tools),
                        "messages": _anthropic_messages(rest),
                    }
                    if system:
                        body["system"] = system
                    data = await _post(client, p.base_url, headers={
                        "x-api-key": p.key(), "anthropic-version": "2023-06-01",
                        "content-type": "application/json"}, body=body, provider=p.id)
                    text, calls = "", []
                    for block in data.get("content") or []:
                        if block.get("type") == "text":
                            text += block.get("text", "")
                        elif block.get("type") == "tool_use":
                            calls.append({"id": block.get("id") or f"call_{len(calls)}",
                                          "name": block.get("name"), "args": block.get("input") or {}})
                    usage = data.get("usage") or {}
                    tin, tout = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
                elif p.kind in ("openai", "azure"):
                    if p.kind == "azure":
                        endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
                        url = f"{endpoint}/openai/deployments/{model}/chat/completions?api-version=2024-08-01-preview"
                        headers = {"api-key": p.key(), "content-type": "application/json"}
                        body = {}
                    else:
                        base = ((os.environ.get("ELLA_LLM_URL") if p.id == "custom" else "")
                                or (os.environ.get("ELLA_CUSTOM_LLM_URL") if p.id == "custom" else "")
                                or p.base_url).rstrip("/")
                        url = base if base.endswith("/chat/completions") else base + "/chat/completions"
                        headers = {"content-type": "application/json"}
                        if p.key():
                            headers["authorization"] = f"Bearer {p.key()}"
                        if p.id == "openrouter":
                            headers["HTTP-Referer"] = "https://code.ml.ai"
                            headers["X-Title"] = "ELLA"
                        body = {"model": model}
                    body.update({"messages": ([{"role": "system", "content": system}] if system else [])
                                 + _openai_messages(rest),
                                 "temperature": temperature, "max_tokens": cap,
                                 "tools": _schema_for("openai", tools), "tool_choice": "auto"})
                    data = await _post(client, url, headers=headers, body=body, provider=p.id)
                    msg = ((data.get("choices") or [{}])[0].get("message") or {})
                    text = str(msg.get("content") or "")
                    calls = []
                    for c in msg.get("tool_calls") or []:
                        fn = c.get("function") or {}
                        try:
                            args = json.loads(fn.get("arguments") or "{}")
                        except ValueError:
                            args = {"raw": fn.get("arguments")}
                        calls.append({"id": c.get("id") or f"call_{len(calls)}",
                                      "name": fn.get("name"), "args": args})
                    usage = data.get("usage") or {}
                    tin, tout = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
                elif p.kind == "google":
                    body = {"contents": _google_contents(rest),
                            "tools": _schema_for("google", tools),
                            "generationConfig": {"temperature": temperature, "maxOutputTokens": cap}}
                    if system:
                        body["systemInstruction"] = {"parts": [{"text": system}]}
                    data = await _post(client, f"{p.base_url}/models/{model}:generateContent", headers={
                        "x-goog-api-key": p.key(), "content-type": "application/json"}, body=body,
                        provider=p.id)
                    cand = (data.get("candidates") or [{}])[0]
                    text, calls = "", []
                    for part in (cand.get("content") or {}).get("parts", []):
                        if part.get("text"):
                            text += part["text"]
                        if part.get("functionCall"):
                            fc = part["functionCall"]
                            calls.append({"id": f"call_{len(calls)}", "name": fc.get("name"),
                                          "args": fc.get("args") or {}})
                    usage = data.get("usageMetadata") or {}
                    tin, tout = int(usage.get("promptTokenCount", 0)), int(usage.get("candidatesTokenCount", 0))
                else:
                    continue
            except ProviderError as exc:
                attempts.append(f"{p.id}: {exc}")
                if not exc.retryable:
                    break
                await asyncio.sleep(min(4.0, 0.4 * 2) * (0.7 + random.random() * 0.6))
                continue
            except Exception as exc:
                attempts.append(f"{p.id}: {type(exc).__name__}: {str(exc)[:120]}")
                continue
            ms = int((time.perf_counter() - t0) * 1000)
            usd = tin / 1_000_000 * _price(p, "in") + tout / 1_000_000 * _price(p, "out")
            _record({"ts": time.time(), "provider": p.id, "model": model, "tokens_in": tin,
                     "tokens_out": tout, "usd": usd, "ms": ms})
            return ToolReply(text=text.strip(), calls=calls, provider=p.id, model=model,
                             tokens_in=tin, tokens_out=tout, usd=usd, ms=ms, attempts=attempts)
    return ToolReply(attempts=attempts)


def tool_support() -> list[str]:
    """Providers in the current chain that can take native tool schemas."""
    return [p.id for p in chain() if p.kind in ("anthropic", "openai", "azure", "google")]
