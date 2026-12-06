"""The self test must name the one broken step, and never say "fine" wrongly."""

from __future__ import annotations

import asyncio
import time

import aiosqlite
import pytest
from fastapi.testclient import TestClient

from server import app as app_module
from server import chat, keys, ops, providers, selftest, state, tts


@pytest.fixture()
def db_factory():
    async def make():
        db = await aiosqlite.connect(":memory:")
        db.row_factory = aiosqlite.Row
        await ops.init(db)
        await state.init(db)
        return db
    return make


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class Answer:
    provider = "google"
    model = "gemini-flash-latest"
    text = "ready"

    def as_dict(self):
        return {"provider": self.provider, "model": self.model, "text": self.text}


@pytest.fixture()
def brain_up(monkeypatch):
    async def chat(*a, **k):
        return Answer()

    monkeypatch.setattr(providers, "chat", chat)


@pytest.fixture()
def voice_up(monkeypatch):
    monkeypatch.setattr(tts, "providers", lambda: [("gemini", True)])


def test_google_default_is_a_model_google_still_serves():
    """The retired names cost every new key its whole brain; never list them again."""
    google = next(p for p in providers.REGISTRY if p.id == "google")
    for dead in ("gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.5-flash-lite"):
        assert dead not in google.models
        assert google.default_model != dead
    assert "latest" in google.default_model or "3.5" in google.default_model


def test_model_override_is_honoured(monkeypatch):
    google = next(p for p in providers.REGISTRY if p.id == "google")
    monkeypatch.setenv("ELLA_GEMINI_MODEL", "gemini-flash-latest")
    assert google.model() == "gemini-flash-latest"


def test_a_refused_brain_is_reported_with_the_fix(monkeypatch):
    async def bad(*a, **k):
        raise providers.ProviderError(
            404,
            "google: 404: This model models/gemini-2.5-flash is no longer available to new users"
        )

    monkeypatch.setattr(providers, "chat", bad)
    monkeypatch.setattr(tts, "providers", lambda: [("gemini", True)])
    out = run(selftest.run())
    brain = next(c for c in out["checks"] if c["id"] == "brain")
    assert brain["ok"] is False
    assert "404" in brain["detail"]
    assert "ELLA_GEMINI_MODEL" in brain["hint"]
    assert out["ok"] is False
    assert out["fix"] == brain["hint"]


def test_a_working_brain_and_voice_is_green(monkeypatch, brain_up, voice_up):
    out = run(selftest.run())
    assert out["brain"] is True
    assert out["voice"] is True
    assert out["ok"] is True
    assert out["fix"] == ""


def test_no_key_at_all_says_so(monkeypatch):
    async def none(*a, **k):
        return None

    monkeypatch.setattr(providers, "chat", none)
    monkeypatch.setattr(tts, "providers", lambda: [])
    out = run(selftest.run())
    brain = next(c for c in out["checks"] if c["id"] == "brain")
    assert brain["ok"] is False
    assert "no provider has a key" in brain["detail"]
    assert "KEYS" in brain["hint"] or "set-keys" in brain["hint"]


def test_empty_ledger_explains_that_nothing_ever_arrived(monkeypatch):
    monkeypatch.setattr(providers, "ledger", lambda: {"recent": [], "totals": {}})
    check = selftest._turns()
    assert check["ok"] is False
    assert "/selftest" in check["hint"]


def test_a_cached_turn_is_counted_as_a_turn_that_arrived(monkeypatch):
    """A cached reply never reaches a model, so the ledger stays empty while the
    panel does get answers; that must not read as silence again."""
    monkeypatch.setattr(providers, "ledger", lambda: {"recent": [], "totals": {}})
    check = selftest._turns({"at": time.time(), "count": 2, "cached": True, "provider": "google"})
    assert check["ok"] is True
    assert "2 turn(s)" in check["detail"] and "cache" in check["detail"]


def test_the_chat_loop_records_the_turn_it_answers_from_cache(db_factory, monkeypatch):
    async def fake_chat(*a, **k):
        return providers.Reply(text="Main ELLA hoon.", provider="google", model="fake-1",
                               tokens_in=8, tokens_out=4, usd=0.0, ms=9)

    monkeypatch.setattr(providers, "chat", fake_chat)
    monkeypatch.setattr(providers, "ledger", lambda: {"recent": [], "totals": {}})

    async def go():
        db = await db_factory()
        await chat.answer(db, "tum kaun ho")
        hit = await chat.answer(db, "tum kaun ho")
        last = await ops.turn_last(db)
        await db.close()
        return hit, last

    hit, last = run(go())
    assert hit["cached"] is True, "the second ask is served from the answer cache"
    assert last["count"] == 2 and last["cached"] is True, (
        "the server must remember the turn even when no model was called")
    check = selftest._turns(last)
    assert check["ok"] is True and "cache" in check["detail"]


def test_a_browser_key_that_shadows_windows_is_flagged(monkeypatch):
    monkeypatch.setattr(keys, "source", lambda name: "browser")
    monkeypatch.setattr(keys, "value", lambda name: "x")
    monkeypatch.setenv("GEMINI_API_KEY", "from-windows")
    row = next(r for r in selftest._keys() if r["id"] == "google")
    assert row["source"] == "browser"
    assert row["shadows_windows"] is True
    assert row["configured"] is True


def test_deep_voice_reports_a_real_mp3(monkeypatch):
    async def synth(text, style):
        return (b"0" * 9000, "gemini")

    monkeypatch.setattr(tts, "providers", lambda: [("gemini", True)])
    monkeypatch.setattr(tts, "synthesize", synth)
    checks = run(selftest._voice(deep=True))
    call = next(c for c in checks if c["id"] == "voice_call")
    assert call["ok"] is True
    assert "gemini" in call["detail"]


def test_the_routes_exist_and_the_page_is_served():
    client = TestClient(app_module.app, client=("127.0.0.1", 50000))
    page = client.get("/selftest")
    assert page.status_code == 200
    assert "self test" in page.text
    assert "SpeechRecognition" in page.text


def test_api_selftest_returns_a_verdict_shape(monkeypatch):
    async def fake(**kw):
        return {"ok": True, "brain": True, "voice": True, "checks": [], "keys": [], "fix": ""}

    monkeypatch.setattr(selftest, "run", fake)
    client = TestClient(app_module.app, client=("127.0.0.1", 50000))
    body = client.get("/api/selftest?voice=1").json()
    assert body["ok"] is True


def test_checks_is_a_zero_argument_list_for_the_panel(monkeypatch, brain_up, voice_up):
    """A panel, a script or a test asks once and gets the list, no arguments."""
    got = selftest.checks()
    assert isinstance(got, list)
    ids = [c["id"] for c in got]
    assert "brain" in ids and "voice_key" in ids
    for c in got:
        assert set(("id", "ok", "detail", "hint")) <= set(c)
        if not c["ok"]:
            assert c["hint"], c["id"] + " is red but says nothing to do"


def test_checks_works_with_no_keys_and_no_loop():
    got = selftest.checks()
    assert isinstance(got, list) and got


def test_prosody_names_the_shaping_of_a_reply():
    """A flattened voice must be visible in the self test, not only audible."""
    got = selftest.prosody()
    assert got["ok"] is True, got["detail"]
    assert got["lift"] is True
    assert len(set(got["paces"])) >= 2
    assert "question lifts: yes" in got["detail"]


def test_prosody_reports_flat_shaping(monkeypatch):
    monkeypatch.setattr(tts, "clause_delivery", lambda *a, **k: tts.Delivery())
    got = selftest.prosody()
    assert got["ok"] is False
    assert len(set(got["paces"])) == 1
