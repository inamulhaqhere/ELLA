"""A 429 on her main model must not end the turn.

The report on the owner's PC showed one good answer, then `429 quota` — Google's
free tier is per model per minute, and the turn died there even though the same
key reached a lighter free model. These tests pin the ladder: the next free
model answers, the ledger records the model that actually answered, and a
provider without a ladder still behaves as before.
"""

from __future__ import annotations

import asyncio

import pytest

from server import providers


def _google(monkeypatch, key: str = "g-test") -> providers.Provider:
    monkeypatch.setenv("GEMINI_API_KEY", key)
    return providers.BY_ID["google"]


def test_ladder_lists_free_models_after_the_configured_one(monkeypatch):
    monkeypatch.setattr(providers, "GEMINI_FALLBACKS", ("gemini-flash-lite-latest", "gemini-2.5-flash-lite"))
    monkeypatch.delenv("ELLA_GEMINI_FALLBACKS", raising=False)
    p = _google(monkeypatch)
    ladder = providers._model_ladder(p, "gemini-flash-latest")
    assert ladder[0] == "gemini-flash-latest"
    assert "gemini-flash-lite-latest" in ladder and "gemini-2.5-flash-lite" in ladder

    monkeypatch.setenv("ELLA_GEMINI_FALLBACKS", "gemini-3.5-flash")
    assert providers._model_ladder(p, "gemini-flash-latest") == ["gemini-flash-latest", "gemini-3.5-flash"]


def test_a_non_google_provider_has_no_ladder(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_" + "c" * 20)
    assert providers._model_ladder(providers.BY_ID["groq"], "llama-3.3-70b-versatile") == ["llama-3.3-70b-versatile"]


def test_429_on_the_first_model_is_answered_by_the_next_free_one(monkeypatch):
    p = _google(monkeypatch)
    monkeypatch.setattr(providers, "GEMINI_FALLBACKS", ("gemini-flash-lite-latest",))
    monkeypatch.setattr(providers, "RETRIES", 1)
    monkeypatch.setattr(providers, "_sleep", asyncio.sleep, raising=False)
    seen: list[str] = []

    async def fake_post(client, url, *, headers, body, provider=""):
        model = url.split("/models/")[1].split(":")[0]
        seen.append(model)
        if model == p.model():
            raise providers.ProviderError(429, "429: quota exceeded — limit: 5 (model gemini-3.8-flash)")
        return {"candidates": [{"content": {"parts": [{"text": "Main ELLA hoon."}]}}],
                "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 4}}

    monkeypatch.setattr(providers, "_post", fake_post)
    providers._TURNS.clear()

    async def run():
        return await providers.chat([{"role": "user", "content": "tum kaun ho"}], only="google", timeout=5)

    reply = asyncio.run(run())
    assert reply is not None, "a 429 on the main model must not lose the turn"
    assert reply.text == "Main ELLA hoon."
    assert reply.model == "gemini-flash-lite-latest", "the model that answered is the one recorded"
    assert seen == [p.model(), "gemini-flash-lite-latest"]
    recent = providers.ledger()["recent"]
    assert recent and recent[-1]["model"] == "gemini-flash-lite-latest", (
        "the server's turn counter must show this call — that counter is what told the owner "
        "no turn had ever reached the server")
    assert any("429" in a for a in reply.attempts), "the reason is kept, not hidden"


def test_a_retired_model_name_moves_down_the_ladder_too(monkeypatch):
    p = _google(monkeypatch)
    monkeypatch.setattr(providers, "GEMINI_FALLBACKS", ("gemini-flash-lite-latest",))
    monkeypatch.setattr(providers, "RETRIES", 1)

    async def fake_post(client, url, *, headers, body, provider=""):
        model = url.split("/models/")[1].split(":")[0]
        if model == p.model():
            raise providers.ProviderError(404, "404: model no longer available to new users")
        return {"candidates": [{"content": {"parts": [{"text": "haan"}]}}]}

    monkeypatch.setattr(providers, "_post", fake_post)

    reply = asyncio.run(providers.chat([{"role": "user", "content": "hi"}], only="google", timeout=5))
    assert reply is not None and reply.model == "gemini-flash-lite-latest"


def test_a_429_moves_to_the_next_model_without_retrying_the_dead_one(monkeypatch):
    """Quota is per model, so a sleep and a second go at the same 429 buys nothing.

    The owner's turn spent about fifty seconds retrying one refused model before
    returning the same 429; the next name on the ladder was free the whole time.
    """
    p = _google(monkeypatch)
    monkeypatch.setattr(providers, "GEMINI_FALLBACKS", ("gemini-flash-lite-latest",))
    monkeypatch.setattr(providers, "RETRIES", 3)
    seen: list[str] = []

    async def fake_post(client, url, *, headers, body, provider=""):
        model = url.split("/models/")[1].split(":")[0]
        seen.append(model)
        if model == p.model():
            raise providers.ProviderError(429, "429: quota exceeded")
        return {"candidates": [{"content": {"parts": [{"text": "haan"}]}}]}

    monkeypatch.setattr(providers, "_post", fake_post)
    reply = asyncio.run(providers.chat([{"role": "user", "content": "hi"}], only="google", timeout=5))
    assert reply is not None and reply.text == "haan"
    assert seen == [p.model(), "gemini-flash-lite-latest"], (
        "the refused model is asked once, then the ladder moves on")


def test_every_model_failing_still_gives_up_with_the_reason(monkeypatch):
    _google(monkeypatch)
    monkeypatch.setattr(providers, "GEMINI_FALLBACKS", ("gemini-flash-lite-latest",))
    monkeypatch.setattr(providers, "RETRIES", 1)

    async def fake_post(client, url, *, headers, body, provider=""):
        raise providers.ProviderError(429, "429: quota exceeded")

    monkeypatch.setattr(providers, "_post", fake_post)
    reply = asyncio.run(providers.chat([{"role": "user", "content": "hi"}], only="google", timeout=5))
    assert reply is not None and not reply.text, "no model answered, so no text is invented"
    assert any("quota" in a for a in reply.attempts), "every refusal is kept, so the panel can say why"
    assert providers.why(reply.attempts) == "google: 429: quota exceeded"
    assert sum("429" in a for a in reply.attempts) == 2, "both models on the ladder were tried before giving up"
