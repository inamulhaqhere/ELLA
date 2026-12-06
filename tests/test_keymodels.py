"""A pasted key must show which models it reaches, and which are free.

Before this, saving a key answered only "saved": a retired model name
(`gemini-2.5-flash` → 404) and a paid-only pick looked exactly like a working
one, and nothing in the panel said a free model existed at all.
"""

from __future__ import annotations

import asyncio
import os

import httpx
import pytest

from server import keymodels, keys, providers


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _ask(provider_id: str, handler, monkeypatch, key: str = "k-test") -> dict:
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    monkeypatch.setenv("GEMINI_API_KEY", key)
    monkeypatch.setenv("GROQ_API_KEY", key)
    p = next(p for p in providers.REGISTRY if p.id == provider_id)
    monkeypatch.setattr(providers.Provider, "model", lambda self: "")
    keymodels._CACHE.clear()

    async def run():
        async with _client(handler) as c:
            return await keymodels.models_for(p.key_env, c)

    return asyncio.run(run())


def test_openrouter_marks_zero_priced_models_free(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/models")
        return httpx.Response(200, json={"data": [
            {"id": "deepseek/deepseek-r1:free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "openai/gpt-4o", "pricing": {"prompt": "0.0000025", "completion": "0.00001"}},
            {"id": "black-forest-labs/flux", "pricing": {"prompt": "0", "completion": "0"}},
        ]})

    out = _ask("openrouter", handler, monkeypatch)
    assert [m["id"] for m in out["free"]] == ["deepseek/deepseek-r1:free"]
    assert "openai/gpt-4o" in out["paid"]
    assert "black-forest-labs/flux" not in out["paid"], "an image model is not a brain model"
    assert out["ok"] and not out["fallback"]


def test_google_marks_flash_and_lite_free_but_pro_paid(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": [
            {"name": "models/gemini-3.5-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-flash-lite-latest", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3-pro", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
        ]})

    out = _ask("google", handler, monkeypatch)
    assert {m["id"] for m in out["free"]} == {"gemini-3.5-flash", "gemini-flash-lite-latest"}
    assert "gemini-3-pro" in out["paid"]
    assert "text-embedding-004" not in [m["id"] for m in out["models"]]


def test_groq_answers_free_tier_and_paid_providers_say_paid(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "llama-3.3-70b-versatile"}]})

    out = _ask("groq", handler, monkeypatch)
    assert out["free"] and out["free"][0]["note"].startswith("free tier")

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    p = next(p for p in providers.REGISTRY if p.id == "openai")

    async def run():
        async with _client(lambda r: httpx.Response(200, json={"data": [{"id": "gpt-4.1-mini"}]})) as c:
            return await keymodels.models_for(p.key_env, c)

    paid = asyncio.run(run())
    assert paid["free"] == [] and paid["paid"] == ["gpt-4.1-mini"]


def test_a_dead_lookup_falls_back_and_says_why(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns go boom")

    out = _ask("google", handler, monkeypatch)
    assert out["fallback"] is True
    assert "could not ask" in out["detail"]
    assert out["free"], "the owner still needs a starting point offline"


def test_no_key_means_ask_for_the_key_not_an_empty_list(monkeypatch):
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    keymodels._CACHE.clear()
    out = asyncio.run(keymodels.models_for("MISTRAL_API_KEY"))
    assert out["ok"] is False and "paste the key" in out["detail"]


def test_a_connector_credential_has_no_models(monkeypatch):
    out = asyncio.run(keymodels.models_for("ELLA_GITHUB_TOKEN"))
    assert out["ok"] is False and "not a brain key" in out["detail"]


def test_picking_a_free_model_is_what_she_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(keys, "PATH", tmp_path / "keys.json")
    # keys.set_value writes os.environ directly, which monkeypatch cannot undo —
    # without this the suite after us would pick Gemini for embeddings.
    saved = dict(os.environ)
    try:
        monkeypatch.delenv("ELLA_GEMINI_MODEL", raising=False)
        keys.set_value("GEMINI_API_KEY", "k-test")

        out = keymodels.pick("GEMINI_API_KEY", "gemini-3.5-flash")
        assert out["model_env"] == "ELLA_GEMINI_MODEL" and out["model"] == "gemini-3.5-flash"
        assert keys.slot("ELLA_GEMINI_MODEL")["model"] == "gemini-3.5-flash"
        assert keys.value("ELLA_GEMINI_MODEL") == "gemini-3.5-flash"

        # and the choice survives a restart, like any other saved value
        monkeypatch.delenv("ELLA_GEMINI_MODEL", raising=False)
        keys.load()
        assert keys.value("ELLA_GEMINI_MODEL") == "gemini-3.5-flash"

        # an env var we never declared is still refused
        with pytest.raises(ValueError):
            keymodels.pick("ELLA_GITHUB_TOKEN", "x")
        with pytest.raises(ValueError):
            keymodels.pick("GEMINI_API_KEY", "model with spaces")
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_the_endpoints_answer_and_the_panel_offers_them(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from server import security
    from server.app import app

    monkeypatch.setattr(keys, "PATH", tmp_path / "keys.json")
    monkeypatch.setattr(security, "MODE", "off")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_" + "b" * 20)
    keymodels._CACHE.clear()

    async def fake_ask(client, p, key):
        return [keymodels._row("llama-3.1-8b-instant", True, "free tier, rate-limited")]

    monkeypatch.setattr(keymodels, "_ask", fake_ask)

    with TestClient(app) as client:
        got = client.get("/api/keys/models", params={"name": "GROQ_API_KEY"}).json()
        assert got["ok"] and got["free"][0]["id"] == "llama-3.1-8b-instant"

        picked = client.post("/api/keys/model", json={"name": "GROQ_API_KEY", "value": "llama-3.1-8b-instant"})
        assert picked.status_code == 200 and picked.json()["model"] == "llama-3.1-8b-instant"

        bad = client.post("/api/keys/model", json={"name": "PATH", "value": "x"})
        assert bad.status_code == 400

    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    panel = (root / "js" / "keys.js").read_text(encoding="utf-8")
    hud = (root / "web" / "src" / "components" / "Systems.tsx").read_text(encoding="utf-8")
    assert "/api/keys/models" in panel and "/api/keys/model" in panel
    assert "/api/keys/models" in hud and "/api/keys/model" in hud
