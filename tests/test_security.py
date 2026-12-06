"""Phase B: tokens, pairing, scopes, CORS allowlist and the audit chain."""

from __future__ import annotations

import asyncio
import time

import aiosqlite
import pytest

from server import security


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
        await security.init(db)
        return db
    return make


def test_token_mint_verify_and_scope_expansion(db_factory):
    async def go():
        db = await db_factory()
        out = await security.mint(db, "phone", ["write"])
        who = await security.verify(db, out["token"])
        bad = await security.verify(db, "nope")
        await db.close()
        return out, who, bad
    out, who, bad = run(go())
    assert out["scopes"] == ["read", "write"], "write implies read"
    assert who["actor"] == "phone"
    assert bad is None


def test_expired_token_is_refused(db_factory):
    async def go():
        db = await db_factory()
        out = await security.mint(db, "phone", ["read"], ttl_hours=-1)
        return await security.verify(db, out["token"])
    assert run(go()) is None


def test_pairing_code_is_single_use(db_factory):
    async def go():
        db = await db_factory()
        code = security.new_code(["read"], ttl=60)["code"]
        first = await security.redeem(db, code, "10.0.0.9")
        try:
            await security.redeem(db, code, "10.0.0.9")
            second = "redeemed twice"
        except PermissionError as exc:
            second = str(exc)
        return first, second
    first, second = run(go())
    assert first["token"] and "read" in first["scopes"]
    assert "wrong or expired" in second


def test_pairing_codes_expire_and_rate_limit(db_factory):
    async def go():
        db = await db_factory()
        code = security.new_code(["read"], ttl=-1)["code"]
        with pytest.raises(PermissionError):
            await security.redeem(db, code, "10.0.0.7")
        for _ in range(6):
            try:
                await security.redeem(db, "000000", "10.0.0.8")
            except PermissionError:
                pass
        with pytest.raises(PermissionError) as exc:
            await security.redeem(db, security.new_code()["code"], "10.0.0.8")
        return str(exc.value)
    assert "too many attempts" in run(go())


def test_loopback_is_trusted_and_lan_is_not(db_factory):
    async def go():
        db = await db_factory()
        local = await security.authorize(db, "", "shell", "127.0.0.1")
        lan = await security.authorize(db, "", "read", "192.168.1.20")
        token = (await security.mint(db, "phone", ["read"]))["token"]
        lan_read = await security.authorize(db, token, "read", "192.168.1.20")
        lan_shell = await security.authorize(db, token, "shell", "192.168.1.20")
        return local, lan, lan_read, lan_shell
    local, lan, lan_read, lan_shell = run(go())
    assert local["ok"] and local["reason"] == "loopback"
    assert not lan["ok"]
    assert lan_read["ok"]
    assert not lan_shell["ok"], "read token may not run a shell route"


def test_route_scopes():
    assert security.scope_for("GET", "/healthz") is None
    assert security.scope_for("GET", "/api/reports") == "read"
    assert security.scope_for("POST", "/api/chat") == "write"
    assert security.scope_for("POST", "/api/db/restore") == "shell"
    assert security.scope_for("POST", "/api/pair") is None


def test_cors_allowlist(monkeypatch):
    monkeypatch.setenv("ELLA_ORIGINS", "https://ella.example,https://*.vercel.app")
    assert security.cors_origin("http://localhost:5173") == "http://localhost:5173"
    assert security.cors_origin("https://ella.example") == "https://ella.example"
    assert security.cors_origin("https://preview-abc.vercel.app") == "https://preview-abc.vercel.app"
    assert security.cors_origin("https://evil.example") is None
    assert security.cors_origin(None) is None


def test_audit_chain_verifies_and_detects_tampering(db_factory):
    async def go():
        db = await db_factory()
        for i in range(4):
            await security.log(db, "owner", "test.event", "write", {"i": i})
        clean = await security.verify_chain(db)
        await db.execute("UPDATE audit SET detail=? WHERE seq=2", ('{"i":99}',))
        await db.commit()
        broken = await security.verify_chain(db)
        rows = await security.tail(db, 10)
        await db.close()
        return clean, broken, rows
    clean, broken, rows = run(go())
    assert clean["ok"] and clean["rows"] == 4
    assert not broken["ok"] and broken["broken_at"] == 2
    assert len(rows) == 4 and rows[0]["detail"]["i"] == 3


def test_audit_rows_link_to_previous_hash(db_factory):
    async def go():
        db = await db_factory()
        a = await security.log(db, "owner", "one", "write", {})
        b = await security.log(db, "owner", "two", "write", {})
        cur = await db.execute("SELECT prev, hash FROM audit ORDER BY seq ASC")
        rows = await cur.fetchall()
        return a, b, rows
    a, b, rows = run(go())
    assert rows[0]["prev"] == security.GENESIS
    assert rows[1]["prev"] == rows[0]["hash"] == a["hash"]
    assert rows[1]["hash"] == b["hash"]


def test_revoke_kills_the_token(db_factory):
    async def go():
        db = await db_factory()
        out = await security.mint(db, "phone", ["read"])
        token_id = security._hash(out["token"])[:12]
        killed = await security.revoke(db, token_id)
        who = await security.verify(db, out["token"])
        await db.close()
        return killed, who
    killed, who = run(go())
    assert killed == 1 and who is None


def test_token_ttl_defaults_are_sane():
    assert 0 < security.TOKEN_TTL_H <= 24 * 365
    assert security.PAIR_TTL >= 60
    assert security.MODE in ("auto", "on", "off")
    assert time.time() > 0


def test_cors_lets_the_page_that_this_server_served_through(monkeypatch):
    """A preview proxy hands the page a host name nobody put in ELLA_ORIGINS, so
    saving a key from it was refused with "origin not allowed"."""
    monkeypatch.setenv("ELLA_ORIGINS", "https://ella.example")

    assert security.cors_origin("https://preview.p3.mlaiworld.com", "preview.p3.mlaiworld.com")
    assert security.cors_origin("http://preview-check.vercel.run:3000", "preview-check.vercel.run:3000")
    assert security.cors_origin("https://evil.example", "preview.p3.mlaiworld.com") is None
