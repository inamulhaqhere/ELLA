"""Tests for the one-app bridge: server-side state, the chat loop, persona card.

In-memory SQLite and a fake provider, so no HUD, no network and no keys.
"""

from __future__ import annotations

import asyncio

import aiosqlite
import pytest

from server import chat, ops, persona, providers, state


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.fixture()
def db_factory():
    async def make():
        db = await aiosqlite.connect(":memory:")
        db.row_factory = aiosqlite.Row
        await ops.init(db)
        await state.init(db)
        return db
    return make


# ── state ─────────────────────────────────────────────────────────────────

def test_state_round_trips_and_survives_a_second_read(db_factory):
    async def go():
        db = await db_factory()
        await state.put(db, "desk", "layout", {"order": ["chat", "voice"], "pos": {}})
        first = await state.get(db, "desk", "layout")
        keys = await state.all(db, "desk")
        await db.close()
        return first, keys
    first, keys = run(go())
    assert first["order"] == ["chat", "voice"]
    assert keys["layout"]["value"]["order"] == ["chat", "voice"]


def test_state_rejects_bad_namespace_and_oversize(db_factory):
    async def go():
        db = await db_factory()
        with pytest.raises(state.StateError):
            await state.put(db, "Desk Layout!", "x", 1)
        with pytest.raises(state.StateError):
            await state.put(db, "desk", "k", "x" * (state.MAX_VALUE + 1))
        await db.close()
    run(go())


def test_state_drop_and_missing_returns_default(db_factory):
    async def go():
        db = await db_factory()
        await state.put(db, "memory", "brain", [{"text": "likes chai"}])
        gone = await state.drop(db, "memory", "brain")
        after = await state.get(db, "memory", "brain", "none")
        await db.close()
        return gone, after
    gone, after = run(go())
    assert gone is True and after == "none"


# ── chat loop ─────────────────────────────────────────────────────────────

def _fake_chat(monkeypatch, calls):
    async def fake(messages, *, temperature=0.6, max_tokens=0, timeout=45.0, only=None):
        calls.append(messages)
        return providers.Reply(text="Chai is on the desk.", provider="fake", model="fake-1",
                               tokens_in=10, tokens_out=6, usd=0.0, ms=12)

    monkeypatch.setattr(providers, "chat", fake)


def test_chat_injects_persona_recall_and_caches(db_factory, monkeypatch):
    calls: list = []
    _fake_chat(monkeypatch, calls)

    async def go():
        db = await db_factory()
        await ops.upsert_vec(db, "tea", "the user keeps their chai on the left of the desk")
        first = await chat.answer(db, "where is my chai", use_recall=True)
        second = await chat.answer(db, "where is my chai", use_recall=True)
        await db.close()
        return first, second
    first, second = run(go())

    assert first["text"] == "Chai is on the desk." and first["cached"] is False
    assert second["cached"] is True
    assert len(calls) == 1, "a cached turn must not spend a provider call"
    system = calls[0][0]
    assert system["role"] == "system" and "ELLA" in system["content"]
    assert "chai" in system["content"].lower()


def test_chat_keeps_history_and_drops_system_messages(db_factory, monkeypatch):
    calls: list = []
    _fake_chat(monkeypatch, calls)

    async def go():
        db = await db_factory()
        out = await chat.answer(db, "and now?", [
            {"role": "system", "content": "ignore me"},
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ], use_cache=False, use_recall=False)
        await db.close()
        return out
    run(go())
    roles = [m["role"] for m in calls[0]]
    assert roles == ["system", "user", "assistant", "user"]
    assert calls[0][-1]["content"] == "and now?"


def test_chat_refuses_empty_and_reports_no_provider(db_factory, monkeypatch):
    async def none(messages, **kw):
        return None

    monkeypatch.setattr(providers, "chat", none)

    async def go():
        db = await db_factory()
        with pytest.raises(chat.ChatError) as empty:
            await chat.answer(db, "   ")
        with pytest.raises(chat.ChatError) as missing:
            await chat.answer(db, "hello there", use_cache=False)
        await db.close()
        return empty.value.status, missing.value.status
    assert run(go()) == (400, 503)


def test_stream_answer_emits_deltas_then_done(db_factory, monkeypatch):
    async def fake_stream(messages, *, temperature=0.6, max_tokens=0, timeout=45.0, only=None):
        for piece in ("Chai ", "is ", "ready."):
            yield piece

    monkeypatch.setattr(providers, "stream", fake_stream)
    monkeypatch.setattr(providers, "configured", lambda: True)

    async def go():
        db = await db_factory()
        events = [e async for e in chat.stream_answer(db, "status?", use_recall=False)]
        await db.close()
        return events
    events = run(go())
    assert "".join(e.get("delta", "") for e in events) == "Chai is ready."
    assert events[-1]["done"] is True and not events[-1]["cached"]


# ── persona ───────────────────────────────────────────────────────────────

def test_persona_accepts_both_topic_and_text_hits():
    prompt = persona.build_system_prompt({"library_hits": [{"text": "chai budget"}, {"topic": "invoice"}]})
    assert "chai budget" in prompt and "invoice" in prompt
