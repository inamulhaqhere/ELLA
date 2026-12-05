"""Phase D: embeddings, vec0 index, hybrid rerank, entities, branches, backups."""

from __future__ import annotations

import asyncio
import json
import math
import os

import aiosqlite
import pytest

from server import backup, branches, ops, vectors
from server.store import Store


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
        await vectors.init(db)
        await branches.init(db)
        return db
    return make


# ── embeddings ────────────────────────────────────────────────────────────

def test_hashed_embedding_is_stable_and_normalised():
    a = vectors.hashed("neon invoice paid in december")
    b = vectors.hashed("neon invoice paid in december")
    c = vectors.hashed("chrome debugging protocol notes")
    assert a == b and len(a) == vectors.HASH_DIM
    assert abs(math.sqrt(sum(x * x for x in a)) - 1.0) < 1e-6
    assert a != c
    assert sum(x * y for x, y in zip(a, a)) > sum(x * y for x, y in zip(a, c))


def test_embed_many_falls_back_without_keys(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    async def go():
        return await vectors.embed_many(["hello world"])
    vecs, model = run(go())
    assert model == vectors.HASH_MODEL
    assert len(vecs) == 1 and len(vecs[0]) == vectors.HASH_DIM


def test_upsert_and_search_round_trip(db_factory):
    async def go():
        db = await db_factory()
        await vectors.upsert(db, "a", "the neon invoice for december was paid")
        await vectors.upsert(db, "b", "chrome remote debugging on port 9222")
        await vectors.upsert(db, "c", "rosemary and cardamom in the chai")
        hits = await vectors.search(db, "neon invoice december", 3, allow_remote=False)
        st = await vectors.status(db)
        await db.close()
        return hits, st
    hits, st = run(go())
    assert hits and hits[0]["id"] == "a", "the nearest neighbour wins"
    assert st["chunks"] == 3
    assert st["backend"] in ("vec0", "scan")
    assert st["configured"] == vectors.HASH_MODEL


def test_reindex_moves_rows_to_the_current_model(db_factory):
    async def go():
        db = await db_factory()
        await vectors.upsert(db, "x", "old vector row")
        out = await vectors.reindex(db, 10)
        st = await vectors.status(db)
        await db.close()
        return out, st
    out, st = run(go())
    assert out["reindexed"] == 1
    assert st["groups"] and st["groups"][0]["model"] == vectors.HASH_MODEL


def test_hybrid_explains_its_ranking(db_factory):
    async def go():
        db = await db_factory()
        await vectors.upsert(db, "inv", "neon invoice paid in december")
        await vectors.upsert(db, "chrome", "chrome devtools protocol tabs")
        hits = await vectors.hybrid(db, "invoice december", 5)
        await db.close()
        return hits
    hits = run(go())
    assert hits and hits[0]["why"], "a hit says which signals put it on top"
    assert "vector" in hits[0]["why"] or "keyword" in hits[0]["why"]


def test_entity_edges_feed_neighbours(db_factory):
    async def go():
        db = await db_factory()
        await ops.entities_scan(db, "Zirah Academy needs the invoice from Inamul Haq")
        await ops.entities_scan(db, "Zirah Academy and Inamul Haq again")
        edges = await ops.entity_neighbours(db, "zirah")
        await db.close()
        return edges
    edges = run(go())
    assert any(e["name"] == "inamul" and e["kind"] == "edge" for e in edges), \
        "co-occurrence becomes an edge when no report mentions the name"


# ── branches ──────────────────────────────────────────────────────────────

def test_branch_fork_keeps_the_original_intact(db_factory):
    history = [{"role": "user", "content": "one"}, {"role": "assistant", "content": "two"},
               {"role": "user", "content": "three"}]

    async def go():
        db = await db_factory()
        made = await branches.fork(db, "main", history, 2, "before three")
        got = await branches.get(db, made["id"])
        listed = await branches.listing(db, "main")
        await db.close()
        return made, got, listed, history
    made, got, listed, history = run(go())
    assert made["messages"] == 2
    assert [m["content"] for m in got["history"]] == ["one", "two"]
    assert listed[0]["label"] == "before three"
    assert len(history) == 3, "forking copies, never truncates"


def test_branch_rename_diff_and_delete(db_factory):
    hist = [{"role": "user", "content": "a"}]

    async def go():
        db = await db_factory()
        one = await branches.fork(db, "main", hist, 1, "first")
        two = await branches.fork(db, "main", hist + [{"role": "user", "content": "b"}], 2, "second")
        renamed = await branches.rename(db, one["id"], "renamed")
        d = await branches.diff(db, one["id"], two["id"])
        gone = await branches.delete(db, one["id"])
        with pytest.raises(LookupError):
            await branches.get(db, one["id"])
        await db.close()
        return renamed, d, gone
    renamed, d, gone = run(go())
    assert renamed and gone
    assert d["shared_messages"] == 1 and d["only_b"] == ["b"]


# ── backups ───────────────────────────────────────────────────────────────

def test_backup_create_restore_and_export(tmp_path, monkeypatch):
    monkeypatch.setenv("ELLA_BACKUP_DIR", str(tmp_path / "backups"))

    async def go():
        store = Store(str(tmp_path / "ella.db"))
        await store.open()
        await ops.init(store.db)
        await ops.fact_remember(store.db, "the owner drinks cardamom chai")
        made = await backup.create(store, "test")
        await ops.fact_remember(store.db, "a fact added after the backup")
        rows_before = len(await ops.facts_top(store.db, 50))
        restored = await backup.restore(store, made["name"])
        rows_after = len(await ops.facts_top(store.db, 50))
        body, name, mime = await backup.export(store, "json")
        lines, _, _ = await backup.export(store, "jsonl")
        await store.close()
        return made, restored, rows_before, rows_after, body, name, mime, lines
    made, restored, before, after, body, name, mime, lines = run(go())
    assert made["ok"] and made["sha256"]
    assert before == 2 and after == 1, "restore rolls the newer fact back"
    assert restored["pre_restore"]
    dump = json.loads(body)
    assert dump["tables"]["facts"], "the export carries the facts"
    assert name.endswith(".json") and mime == "application/json"
    assert b'"table": "facts"' in lines


def test_restore_refuses_a_file_outside_the_backup_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ELLA_BACKUP_DIR", str(tmp_path / "backups"))
    (tmp_path / "backups").mkdir()

    async def go():
        store = Store(str(tmp_path / "ella.db"))
        await store.open()
        with pytest.raises(FileNotFoundError):
            await backup.restore(store, "../../etc/passwd")
        await store.close()
    run(go())


def test_prune_keeps_the_newest(tmp_path, monkeypatch):
    monkeypatch.setenv("ELLA_BACKUP_DIR", str(tmp_path / "backups"))
    d = tmp_path / "backups"
    d.mkdir()
    for i in range(5):
        (d / f"ella-2026010{i}-x.db").write_bytes(b"x")
    kept = run(backup.prune(2))
    assert kept == 3
    assert len(list(d.glob("ella-*.db"))) == 2
