"""Live internet without a key, and the cloud ordering that keeps replies fast."""

from __future__ import annotations

import asyncio

import aiosqlite
import pytest

from server import providers, toolcall, websearch


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ── search merge ──────────────────────────────────────────────────────────

def test_search_merges_sources_and_drops_duplicates(monkeypatch):
    async def ddg(query, limit=5):
        return [{"url": "https://a.example/x", "title": "A", "snippet": "", "source": "duckduckgo"},
                {"url": "https://a.example/x#frag", "title": "A dup", "snippet": "", "source": "duckduckgo"}]

    async def wiki(query, limit=3):
        return [{"url": "https://a.example/x", "title": "A again", "snippet": "", "source": "wikipedia"},
                {"url": "https://b.example/y", "title": "B", "snippet": "b", "source": "wikipedia"}]

    monkeypatch.setattr(websearch, "duckduckgo", ddg)
    monkeypatch.setattr(websearch, "wikipedia", wiki)
    out = run(websearch.search("anything", 5))
    assert out["ok"] is True
    assert [r["url"] for r in out["results"]] == ["https://a.example/x", "https://b.example/y"]


def test_search_survives_one_dead_source(monkeypatch):
    async def boom(query, limit=5):
        raise RuntimeError("dns")

    async def wiki(query, limit=3):
        return [{"url": "https://b.example/y", "title": "B", "snippet": "", "source": "wikipedia"}]

    monkeypatch.setattr(websearch, "duckduckgo", boom)
    monkeypatch.setattr(websearch, "wikipedia", wiki)
    out = run(websearch.search("q", 5))
    assert out["ok"] is True and len(out["results"]) == 1
    assert any("duckduckgo" in n for n in out["notes"])


def test_search_with_nothing_found_says_so(monkeypatch):
    async def empty(query, limit=5):
        return []

    monkeypatch.setattr(websearch, "duckduckgo", empty)
    monkeypatch.setattr(websearch, "wikipedia", empty)
    out = run(websearch.search("nothing at all"))
    assert out["ok"] is False and out["results"] == []


def test_read_refuses_non_http():
    out = run(websearch.read("file:///etc/passwd"))
    assert out["ok"] is False


# ── the tool the model can call ───────────────────────────────────────────

def test_web_search_is_a_declared_read_only_tool():
    tools = {t["name"]: t for t in toolcall.TOOLS}
    assert "web_search" in tools
    assert tools["web_search"]["side_effect"] is False
    assert tools["web_search"]["scope"] == "read"
    assert "query" in tools["web_search"]["parameters"]["properties"]


def test_web_search_tool_returns_results(monkeypatch):
    async def fake(query, limit=5):
        return {"ok": True, "query": query, "results": [
            {"url": "https://x.example", "title": "X", "snippet": "s", "source": "duckduckgo"}], "notes": []}

    monkeypatch.setattr(websearch, "search", fake)

    async def go():
        async with aiosqlite.connect(":memory:") as db:
            from server import ops
            await ops.init(db)
            return await toolcall.execute(db, "web_search", {"query": "ella", "limit": 3})

    out = run(go())
    assert out["ok"] is True
    assert out["result"]["results"][0]["url"] == "https://x.example"


# ── fast ordering ─────────────────────────────────────────────────────────

def _prov(pid: str) -> providers.Provider:
    p = providers.BY_ID[pid]
    return p


def test_fastest_first_keeps_order_before_any_measurement(monkeypatch):
    class P:
        def __init__(self, pid):
            self.id = pid

    monkeypatch.setattr(providers, "_TURNS", [])
    ps = [P("slow"), P("quick")]
    assert [p.id for p in providers.fastest_first(ps)] == ["slow", "quick"]


def test_fastest_first_puts_the_measured_quickest_provider_first(monkeypatch):
    class P:
        def __init__(self, pid):
            self.id = pid

    monkeypatch.setattr(providers, "_TURNS", [
        {"provider": "slow", "ms": 2400},
        {"provider": "quick", "ms": 380},
        {"provider": "quick", "ms": 420},
    ])
    ps = [P("slow"), P("unmeasured"), P("quick")]
    order = [p.id for p in providers.fastest_first(ps)]
    assert order[0] == "quick"
    assert order[1:] == ["slow", "unmeasured"]


# ── client keeps the turn on a deadline ───────────────────────────────────

def test_chat_times_out_one_provider_and_moves_on(monkeypatch):
    async def stuck(*a, **k):
        await asyncio.sleep(5)
        return "never", 0, 0

    prov = _prov("openai") if "openai" in providers.BY_ID else None
    if prov is None:
        pytest.skip("no provider id in this build")

    class P:
        id = "slowpoke"
        kind = "openai"

        def configured(self):
            return True

        def model(self):
            return "m"

        def key(self):
            return "k"

    monkeypatch.setattr(providers, "_CALLERS", {"openai": stuck})
    monkeypatch.setattr(providers, "RETRIES", 1)
    monkeypatch.setattr(providers, "chain", lambda: [P()])
    out = run(providers.chat([{"role": "user", "content": "hi"}], timeout=0.05))
    assert out is not None and out.text == ""
    assert any("timeout" in a for a in out.attempts)


# ── the HTTP surface ──────────────────────────────────────────────────────

def test_web_routes_are_exposed():
    from server import app as app_module
    paths = {getattr(r, "path", "") for r in app_module.app.routes}
    assert "/api/web/search" in paths
    assert "/api/web/read" in paths
