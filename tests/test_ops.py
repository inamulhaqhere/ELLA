"""Tests for the ops layer: recall, cache, ledger, scheduler, documents, push.

Everything here runs on an in-memory SQLite, so no HUD and no network are needed.
The network-touching pieces (citation HEAD, push delivery) are exercised through
their pure helpers instead.

Fake credentials in the secret-scan test are assembled at runtime, so no literal
key shape ever lands in the repository.
"""

from __future__ import annotations

import asyncio
import io
import time
import zipfile

import aiosqlite
import pytest

from server import docs, ops, push, scheduler

FAKE_SK = "sk-" + "a1b2c3d4e5f6g7h8i9j0k1l2"
FAKE_GH = "ghp_" + "z9y8x7w6v5u4t3s2r1q0p9o8"


@pytest.fixture()
def db_factory():
    async def make():
        db = await aiosqlite.connect(":memory:")
        db.row_factory = aiosqlite.Row
        await ops.init(db)
        await scheduler.init(db)
        await push.init(db)
        return db
    return make


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ── recall ────────────────────────────────────────────────────────────────

def test_embedding_is_deterministic_and_normalised():
    a = ops.embed("Neon postgres billing invoice")
    b = ops.embed("Neon postgres billing invoice")
    assert a == b
    assert len(a) == ops.DIM
    assert abs(sum(v * v for v in a) - 1.0) < 1e-6


def test_semantic_search_ranks_the_matching_chunk_first(db_factory):
    async def go():
        db = await db_factory()
        await ops.upsert_vec(db, "billing", "Neon postgres invoice for december, paid by card")
        await ops.upsert_vec(db, "chrome", "Chrome DevTools protocol automation for tabs")
        hits = await ops.semantic(db, "postgres invoice")
        await db.close()
        return hits
    hits = run(go())
    assert hits and hits[0]["id"] == "billing"
    assert hits[0]["score"] > 0.2


def test_hybrid_finds_a_keyword_only_hit(db_factory):
    async def go():
        db = await db_factory()
        await ops.upsert_vec(db, "vendor", "Muller GmbH sent a purchase order")
        hits = await ops.hybrid(db, "order")
        await db.close()
        return hits
    assert [h["id"] for h in run(go())] == ["vendor"]


# ── cache ─────────────────────────────────────────────────────────────────

def test_cache_roundtrip_counts_hits_and_expires(db_factory):
    async def go():
        db = await db_factory()
        key = ops.cache_key("What is the plan?")
        assert await ops.cache_get(db, key) is None
        await ops.cache_put(db, key, "What is the plan?", "the plan", "claude", 0.02)
        hit = await ops.cache_get(db, key)
        stats = await ops.cache_stats(db)
        await db.execute("UPDATE answer_cache SET at = ? WHERE key = ?", (time.time() - 99999, key))
        await db.commit()
        expired = await ops.cache_get(db, key)
        await db.close()
        return hit, stats, expired
    hit, stats, expired = run(go())
    assert hit["answer"] == "the plan"
    assert stats["hits"] == 1
    assert expired is None


def test_cache_key_ignores_case_and_punctuation():
    assert ops.cache_key("What IS  up?") == ops.cache_key("what is up")


# ── ledger ────────────────────────────────────────────────────────────────

def test_spend_survives_and_forecasts_from_real_rows(db_factory):
    async def go():
        db = await db_factory()
        now = time.time()
        for i in range(3):
            await ops.spend_add(db, "claude", "sonnet", 0.10, ts=now - i * 86400)
        today = await ops.spend_today(db)
        forecast = await ops.spend_forecast(db)
        await db.close()
        return today, forecast
    today, forecast = run(go())
    assert today["total"] > 0
    assert forecast["days"] == 3
    assert forecast["per_month"] > 0


def test_health_board_reports_the_failing_provider(db_factory):
    async def go():
        db = await db_factory()
        await ops.health_note(db, "claude", True, 800)
        await ops.health_note(db, "gpt", False, error="401 invalid key")
        board = await ops.health_board(db)
        await db.close()
        return board
    board = run(go())
    by = {b["provider"]: b for b in board}
    assert by["claude"]["ok"] is True and by["claude"]["wins"] == 1
    assert by["gpt"]["ok"] is False and "401" in by["gpt"]["last_error"]


# ── rate limit ────────────────────────────────────────────────────────────

def test_token_bucket_refuses_when_drained():
    ops.rate_reset()
    assert [ops.rate_ok("p", per_min=2, now=1000.0) for _ in range(3)] == [True, True, False]
    assert ops.rate_ok("p", per_min=2, now=1030.0) is True
    ops.rate_reset()


# ── entities and facts ────────────────────────────────────────────────────

def test_entities_extract_mail_url_money_and_date(db_factory):
    async def go():
        db = await db_factory()
        found = await ops.entities_scan(db, "Mail ali@x.com re https://neon.tech on 5/12 for $40")
        top = await ops.entities_top(db)
        await db.close()
        return found, top
    found, top = run(go())
    kinds = {f["kind"] for f in found}
    assert {"email", "url", "money", "date"} <= kinds
    assert top


def test_pinned_fact_never_decays(db_factory):
    async def go():
        db = await db_factory()
        pinned = await ops.fact_remember(db, "user prefers Hinglish replies", pinned=True)
        loose = await ops.fact_remember(db, "forgotten thing")
        old = time.time() - 400 * 86400
        await db.execute("UPDATE facts SET used = ?", (old,))
        await db.commit()
        out = await ops.fact_decay(db, half_life_days=30)
        left = {f["id"] for f in await ops.facts_top(db)}
        await db.close()
        return pinned, loose, out, left
    pinned, loose, out, left = run(go())
    assert pinned in left
    assert loose not in left
    assert out["forgotten"] == 1


# ── digest ────────────────────────────────────────────────────────────────

def test_digest_is_readable_with_no_activity(db_factory):
    async def go():
        db = await db_factory()
        d = await ops.digest(db, hours=24)
        await db.close()
        return d
    d = run(go())
    assert d["hours"] == 24
    assert "In the last 24h" in d["line"]


# ── secrets and chunks ────────────────────────────────────────────────────

def test_secret_scanner_masks_and_redacts():
    text = f"key {FAKE_SK} and {FAKE_GH}"
    hits = ops.scan_secrets(text)
    assert len(hits) >= 2
    assert all(len(h["masked"]) < 12 for h in hits)
    clean = ops.redact_secrets(text)
    assert FAKE_SK not in clean and FAKE_GH not in clean
    assert not ops.scan_secrets(clean)


def test_chunk_text_keeps_every_paragraph_and_respects_size():
    body = "\n\n".join(f"paragraph {i} " + "word " * 60 for i in range(6))
    chunks = ops.chunk_text(body, size=400)
    assert all(len(c) <= 400 for c in chunks)
    joined = " ".join(chunks)
    for i in range(6):
        assert f"paragraph {i}" in joined
    assert chunks == ops.chunk_text(body, size=400)


# ── scheduler ─────────────────────────────────────────────────────────────

def test_cron_parser_handles_steps_ranges_and_lists():
    c = scheduler.parse_cron("*/15 9-17 * * 1,3,5")
    assert c["minute"] == {0, 15, 30, 45}
    assert c["hour"] == set(range(9, 18))
    assert c["dow"] == {1, 3, 5}
    with pytest.raises(ValueError):
        scheduler.parse_cron("0 7 *")


def test_next_run_is_in_the_future_and_on_the_minute():
    nxt = scheduler.next_run("0 7 * * *", time.time())
    assert nxt and nxt > time.time()
    assert time.localtime(nxt).tm_hour == 7
    assert time.localtime(nxt).tm_min == 0


def test_job_runs_once_when_due_and_reschedules(db_factory):
    async def go():
        db = await db_factory()
        job = await scheduler.add_job(db, "brief", "0 7 * * *", {"agent": "researcher", "task": "brief"})
        await db.execute("UPDATE jobs SET next_at = 1 WHERE id = ?", (job["id"],))
        await db.commit()
        seen = []

        def runner(spec):
            seen.append(spec["task"])
            return {"status": "done"}

        ran = await scheduler.tick(db, runner)
        again = await scheduler.tick(db, runner)
        runs = await scheduler.recent_runs(db)
        jobs = await scheduler.list_jobs(db)
        await db.close()
        return ran, again, seen, runs, jobs
    ran, again, seen, runs, jobs = run(go())
    assert ran and not again
    assert seen == ["brief"]
    assert runs[0]["status"] == "ok"
    assert jobs[0]["next_at"] > time.time()


def test_one_shot_job_disables_itself_after_running(db_factory):
    async def go():
        db = await db_factory()
        job = await scheduler.add_job(db, "remind", "0 16 6 12 *",
                                      {"agent": "notify", "task": "call bank", "once": True})
        await db.execute("UPDATE jobs SET next_at = 1 WHERE id = ?", (job["id"],))
        await db.commit()
        await scheduler.tick(db, lambda spec: {"status": "done"})
        jobs = await scheduler.list_jobs(db)
        await db.close()
        return jobs[0]
    assert run(go())["on"] is False


def test_failing_job_is_recorded_not_raised(db_factory):
    async def go():
        db = await db_factory()
        job = await scheduler.add_job(db, "boom", "0 7 * * *", {"agent": "x", "task": "boom"})
        await db.execute("UPDATE jobs SET next_at = 1 WHERE id = ?", (job["id"],))
        await db.commit()

        def runner(spec):
            raise RuntimeError("kaboom")

        await scheduler.tick(db, runner)
        runs = await scheduler.recent_runs(db)
        jobs = await scheduler.list_jobs(db)
        await db.close()
        return runs, jobs
    runs, jobs = run(go())
    assert runs[0]["status"] == "fail" and "kaboom" in runs[0]["note"]
    assert jobs[0]["fails"] == 1


def test_trigger_glob_matches_and_fires_with_payload(db_factory):
    async def go():
        db = await db_factory()
        await scheduler.add_trigger(db, "file", "*.py", {"agent": "coder"})
        await scheduler.add_trigger(db, "mail", "boss@*", {"agent": "writer"})
        hit = await scheduler.fire(db, "file", "server/app.py", {"op": "edit"})
        miss = await scheduler.fire(db, "file", "notes.md")
        await db.close()
        return hit, miss
    hit, miss = run(go())
    assert len(hit) == 1 and hit[0]["trigger"]["payload"]["op"] == "edit"
    assert miss == []


def test_parse_when_reads_hinglish_and_relative_phrases():
    now = time.mktime((2026, 12, 5, 9, 0, 0, 0, 0, -1))
    assert scheduler.parse_when("in 20 minutes", now) == now + 1200
    assert scheduler.parse_when("after 2 hours", now) == now + 7200
    kal4 = scheduler.parse_when("kal 4 baje", now)
    assert kal4 and time.localtime(kal4).tm_hour == 16
    assert time.localtime(kal4).tm_mday == 6
    assert scheduler.parse_when("gibberish nonsense", now) is None


def test_parse_when_explicit_ampm():
    now = time.mktime((2026, 12, 5, 9, 0, 0, 0, 0, -1))
    ts = scheduler.parse_when("tomorrow 9am", now)
    lt = time.localtime(ts)
    assert (lt.tm_hour, lt.tm_min, lt.tm_mday) == (9, 0, 6)


# ── documents ─────────────────────────────────────────────────────────────

def _docx_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml",
                   "<w:document><w:body><w:p><w:r><w:t>Quarterly plan</w:t></w:r></w:p>"
                   "<w:p><w:r><w:t>Ship the HUD</w:t></w:r></w:p></w:body></w:document>")
    return buf.getvalue()


def test_docx_is_read_without_any_library():
    doc = docs.extract_bytes("plan.docx", _docx_bytes())
    assert doc["kind"] == "docx"
    assert "Quarterly plan" in doc["text"] and "Ship the HUD" in doc["text"]


def test_xlsx_shared_strings_are_resolved():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/sharedStrings.xml", "<sst><si><t>revenue</t></si><si><t>cost</t></si></sst>")
        z.writestr("xl/worksheets/sheet1.xml",
                   '<worksheet><sheetData><row><c t="s"><v>0</v></c><c r="B1"><v>120</v></c></row>'
                   '<row><c t="s"><v>1</v></c><c r="B2"><v>80</v></c></row></sheetData></worksheet>')
    doc = docs.extract_bytes("numbers.xlsx", buf.getvalue())
    assert "revenue | 120" in doc["text"]
    assert "cost | 80" in doc["text"]


def test_markdown_and_unknown_formats():
    doc = docs.extract_bytes("notes.md", b"# Title\n\nbody")
    assert doc["kind"] == "md" and doc["text"].startswith("# Title")
    assert docs.outline(doc["text"]) == ["Title"]
    with pytest.raises(ValueError):
        docs.extract_bytes("song.mp3", b"ID3")


# ── push ──────────────────────────────────────────────────────────────────

def test_ecdsa_sign_and_verify_roundtrip():
    kp = push.new_keypair()
    sig = push.sign(kp["d"], b"vapid-signing-input")
    assert len(sig) == 64
    assert push.verify(kp["pub"], b"vapid-signing-input", sig)
    assert not push.verify(kp["pub"], b"vapid-signing-inpuX", sig)
    assert not push.verify(kp["pub"], b"vapid-signing-input", bytes(64))


def test_vapid_token_is_three_segments_and_verifiable():
    kp = push.new_keypair()
    tok = push.vapid_token(kp["d"], "https://fcm.googleapis.com", "mailto:a@b.c")
    head, body, sig = tok.split(".")
    assert head and body and sig
    raw = f"{head}.{body}".encode()
    assert push.verify(kp["pub"], raw, push._b64u_dec(sig))


def test_keys_are_stable_and_notifications_queue(db_factory):
    async def go():
        db = await db_factory()
        k1 = await push.public_key(db)
        k2 = await push.public_key(db)
        await push.notify(db, "Build failed", "run 42", tag="ci")
        items = await push.pending(db)
        await push.ack(db, [i["id"] for i in items])
        after = await push.pending(db)
        flush = await push.flush(db)
        await db.close()
        return k1, k2, items, after, flush
    k1, k2, items, after, flush = run(go())
    assert k1 == k2
    assert items[0]["title"] == "Build failed"
    assert after == []
    assert flush["devices"] == 0


def test_unsubscribe_removes_the_device(db_factory):
    async def go():
        db = await db_factory()
        await push.subscribe(db, "https://push.example/abc")
        n1 = await push.count(db)
        gone = await push.unsubscribe(db, "https://push.example/abc")
        await db.close()
        return n1, gone
    assert run(go()) == (1, True)
