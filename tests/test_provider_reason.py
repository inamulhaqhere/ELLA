"""When every provider refuses, the panel must hear the reason, not silence."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from server import providers

ROOT = Path(__file__).resolve().parent.parent


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


GOOGLE_400 = (
    'google#1: 400: {\n  "error": {\n    "code": 400,\n'
    '    "message": "API key not valid. Please pass a valid API key.",\n'
    '    "status": "INVALID_ARGUMENT"\n  }\n}'
)


def test_why_reads_the_vendor_message_instead_of_the_json_body():
    text = providers.why([GOOGLE_400, "google: giving up"])
    assert text == "google: API key not valid. Please pass a valid API key."


def test_why_keeps_one_line_per_provider_in_chain_order():
    text = providers.why([
        "google#1: 400: {\"error\": {\"message\": \"API key not valid\"}}",
        "openrouter#1: 429: rate limited",
        "google: giving up",
    ])
    assert text.startswith("google: API key not valid")
    assert "openrouter: 429: rate limited" in text
    assert "giving up" not in text


def test_stream_raises_the_reason_when_the_chain_returns_nothing(monkeypatch):
    async def empty_chat(*a, **kw):
        return providers.Reply(text="", provider="google", attempts=[GOOGLE_400, "google: giving up"])

    gemini = providers.Provider(
        id="google", label="Gemini", kind="google", base_url="https://example.invalid",
        key_env="GEMINI_API_KEY", model_env="ELLA_LLM_MODEL", default_model="gemini-2.5-flash",
    )
    monkeypatch.setattr(providers, "chain", lambda: [gemini])
    monkeypatch.setattr(providers, "chat", empty_chat)

    async def drain():
        return [piece async for piece in providers.stream([{"role": "user", "content": "hi"}])]

    with pytest.raises(providers.ProviderError) as exc:
        run(drain())
    assert "API key not valid" in str(exc.value)


def test_panel_shows_the_refusal_before_the_paste_a_key_hint():
    src = (ROOT / "js" / "brain.js").read_text()
    assert "My brain refused this turn:" in src
    assert src.index("My brain refused this turn:") < src.index("No model is connected yet")
