"""Optional LLM adapter. ELLA already talks to a local Ollama or a cloud
endpoint in the browser app; the server reuses the same shape so either can
drive the HUD. Without a configured endpoint every module degrades to real,
deterministic behaviour instead of inventing a reply.

The provider chain itself (Claude, ChatGPT, Gemini, OpenRouter, Groq, Mistral,
DeepSeek, Azure, local Ollama, custom) lives in `providers.py`; this module is
the thin surface the research pipeline and the chat handler already call.
"""
from __future__ import annotations

import json
from typing import Any

from . import providers

# Kept for callers that used to read these directly.
URL = providers.BY_ID["custom"].base_url
MODEL = providers.BY_ID["custom"].default_model


def configured() -> bool:
    return providers.configured()


async def reply(messages: list[dict[str, str]], *, temperature: float = 0.6,
                timeout: float = 45.0, json_mode: bool = False) -> providers.Reply | None:
    """Full reply: text, provider, tokens, cost and every attempt made."""
    return await providers.chat(messages, temperature=temperature, timeout=timeout,
                                json_mode=json_mode)


async def chat(messages: list[dict[str, str]], *, temperature: float = 0.6,
               timeout: float = 45.0, json_mode: bool = False) -> str | None:
    r = await reply(messages, temperature=temperature, timeout=timeout, json_mode=json_mode)
    return (r.text or None) if r else None


async def stream_text(messages: list[dict[str, str]], *, temperature: float = 0.6):
    async for piece in providers.stream(messages, temperature=temperature):
        yield piece


def parse_json(text: str | None) -> dict[str, Any] | None:
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = t.split("```")[1] if "```" in t[3:] else t
        t = t.lstrip("json\n ")
    start = t.find("{")
    end = t.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(t[start:end + 1])
    except Exception:
        return None
