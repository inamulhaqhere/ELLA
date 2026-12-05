"""Phase C: budget kill, critic pass, native tool calling with approval + traces."""

from __future__ import annotations

import asyncio
import json

import aiosqlite
import pytest

from server import budget, critic, ops, toolcall
from server.providers import ToolReply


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
        await critic.init(db)
        await toolcall.init(db)
        return db
    return make


# ── budget ────────────────────────────────────────────────────────────────

def test_budget_under_cap_allows_paid_calls(db_factory, monkeypatch):
    monkeypatch.setenv("ELLA_DAILY_USD_CAP", "2")

    async def go():
        db = await db_factory()
        await ops.spend_add(db, "openai", "gpt", 0.10)
        gate = await budget.allow(db, "chat")
        st = await budget.state(db)
        await db.close()
        return gate, st
    gate, st = run(go())
    assert gate["ok"] and not gate["free_voice"]
    assert st["spent_usd"] == pytest.approx(0.10) and st["left_usd"] == pytest.approx(1.90)


def test_budget_blocks_at_cap_and_flags_free_voice(db_factory, monkeypatch):
    monkeypatch.setenv("ELLA_DAILY_USD_CAP", "1")

    async def go():
        db = await db_factory()
        await ops.spend_add(db, "anthropic", "claude", 1.0)
        gate = await budget.allow(db, "chat")
        voice = await budget.allow(db, "tts")
        await db.close()
        return gate, voice
    gate, voice = run(go())
    assert not gate["ok"] and "cap" in gate["reason"]
    assert gate["free_voice"] and voice["free_voice"]


def test_budget_near_cap_still_answers_but_free_voice_only(db_factory, monkeypatch):
    monkeypatch.setenv("ELLA_DAILY_USD_CAP", "1")

    async def go():
        db = await db_factory()
        await ops.spend_add(db, "openai", "gpt", 0.95)
        return await budget.allow(db, "chat")
    gate = run(go())
    assert gate["ok"] and gate["free_voice"]


def test_budget_zero_means_unlimited(db_factory, monkeypatch):
    monkeypatch.setenv("ELLA_DAILY_USD_CAP", "0")

    async def go():
        db = await db_factory()
        await ops.spend_add(db, "openai", "gpt", 50)
        return await budget.state(db)
    st = run(go())
    assert not st["exceeded"] and st["left_usd"] is None


# ── critic ────────────────────────────────────────────────────────────────

class FakeReply:
    def __init__(self, text, provider="openai", usd=0.0001):
        self.text = text
        self.provider = provider
        self.model = "gpt-mini"
        self.usd = usd
        self.attempts = []


def test_critic_records_a_good_score(db_factory, monkeypatch):
    monkeypatch.setenv("ELLA_CRITIC", "on")
    monkeypatch.setattr(critic.providers, "configured", lambda: True)

    async def fake_chat(msgs, **kw):
        return FakeReply('```json\n{"score": 0.9, "issues": [], "verdict": "ok", "fix": ""}\n```')
    monkeypatch.setattr(critic.providers, "chat", fake_chat)

    async def go():
        db = await db_factory()
        out = await critic.review(db, "what time is it", "It is 9pm.")
        st = await critic.stats(db)
        spend = await ops.spend_today(db)
        await db.close()
        return out, st, spend
    out, st, spend = run(go())
    assert out["score"] == 0.9 and not out["poor"]
    assert st["reviews"] == 1 and st["avg"] == 0.9
    assert spend["total"] > 0, "critic spends are on the ledger too"


def test_critic_flags_poor_answers_and_survives_bad_json(db_factory, monkeypatch):
    monkeypatch.setattr(critic.providers, "configured", lambda: True)
    replies = iter(['{"score": 0.1, "issues": ["invented a date"], "verdict": "wrong", "fix": "drop the date"}',
                    "I cannot answer that."])

    async def fake_chat(msgs, **kw):
        return FakeReply(next(replies))
    monkeypatch.setattr(critic.providers, "chat", fake_chat)

    async def go():
        db = await db_factory()
        poor = await critic.review(db, "when", "It was 1874.")
        broken = await critic.review(db, "when", "It was 1874.")
        await db.close()
        return poor, broken
    poor, broken = run(go())
    assert poor["poor"] and poor["fix"] == "drop the date"
    assert broken["score"] is None and "unparsable" in broken["skipped"]


def test_critic_parse_tolerates_prose_around_json():
    assert critic.parse('Sure. {"score": 0.5, "issues": []} hope that helps')["score"] == 0.5
    assert critic.parse("{oops") == {}


# ── native tool calling ───────────────────────────────────────────────────

def test_tool_schemas_cover_every_vendor():
    from server import providers
    schemas = toolcall.schemas()
    names = {s["name"] for s in schemas}
    assert {"time_now", "recall_memory", "remember", "fetch_url", "notify"} <= names
    anthropic = providers._schema_for("anthropic", schemas)
    openai = providers._schema_for("openai", schemas)
    google = providers._schema_for("google", schemas)
    assert anthropic[0]["input_schema"]["type"] == "object"
    assert openai[0]["function"]["name"] == "time_now"
    assert google[0]["functionDeclarations"][0]["name"] == "time_now"


def test_side_effecting_tool_waits_for_approval(db_factory, monkeypatch):
    async def fake_turn(messages, tools, **kw):
        if any(m.get("role") == "tool" for m in messages):
            return ToolReply(text="saved", provider="openai")
        return ToolReply(text="", provider="openai",
                         calls=[{"id": "c1", "name": "remember", "args": {"fact": "likes cardamom chai"}}])
    monkeypatch.setattr(toolcall.providers, "tool_turn", fake_turn)

    async def go():
        db = await db_factory()
        first = await toolcall.run(db, "remember I like cardamom chai")
        facts = await ops.facts_top(db)
        second = await toolcall.run(db, "remember I like cardamom chai", approve=True)
        facts2 = await ops.facts_top(db)
        await db.close()
        return first, second, facts, facts2
    first, second, facts, facts2 = run(go())
    assert first["needs_approval"] and first["needs_approval"][0]["name"] == "remember"
    assert first["needs_approval"][0]["scope"] == "write"
    assert not facts, "nothing is written without approval"
    assert second["ok"] and not second["needs_approval"]
    assert any("cardamom" in (f["text"] or "").lower() for f in facts2)


def test_read_only_tool_runs_alone_and_is_traced(db_factory, monkeypatch):
    calls = []

    async def fake_turn(messages, tools, **kw):
        if any(m.get("role") == "tool" for m in messages):
            return ToolReply(text="It is Tuesday.", provider="anthropic")
        calls.append(messages[-1]["content"])
        return ToolReply(text="", provider="anthropic",
                         calls=[{"id": "c1", "name": "time_now", "args": {}}])
    monkeypatch.setattr(toolcall.providers, "tool_turn", fake_turn)

    async def go():
        db = await db_factory()
        out = await toolcall.run(db, "what day is it")
        rows = await toolcall.runs(db)
        detail = await toolcall.run_detail(db, rows[0]["id"])
        await db.close()
        return out, rows, detail
    out, rows, detail = run(go())
    assert out["ok"] and out["text"] == "It is Tuesday."
    assert out["steps"] == 2
    assert rows and rows[0]["question"] == "what day is it"
    assert detail["calls"][0]["name"] == "time_now"
    assert detail["messages"], "the neutral message log is stored for replay"


def test_fetch_url_refuses_private_addresses(db_factory):
    async def go():
        db = await db_factory()
        local = await toolcall.execute(db, "fetch_url", {"url": "http://127.0.0.1:8000/api/state"})
        meta = await toolcall.execute(db, "fetch_url", {"url": "http://169.254.169.254/latest"})
        await db.close()
        return local, meta
    local, meta = run(go())
    assert not local["ok"] and "refused" in local["result"]
    assert not meta["ok"] and "refused" in meta["result"]


def test_step_limit_is_enforced(db_factory, monkeypatch):
    async def looping(messages, tools, **kw):
        return ToolReply(text="still thinking", provider="openai",
                         calls=[{"id": "c", "name": "time_now", "args": {}}])
    monkeypatch.setattr(toolcall.providers, "tool_turn", looping)

    async def go():
        db = await db_factory()
        out = await toolcall.run(db, "loop forever", max_steps=3)
        await db.close()
        return out
    out = run(go())
    assert out["steps"] == 3, "the loop stops at the step limit, never runs away"
    assert len(out["trace"]) == 3
