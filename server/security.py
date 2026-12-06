"""Auth, CORS, route scopes and the tamper-evident audit stream.

The bridge already proved the pattern: one 6-digit code, one bearer token.
The HUD server copies it, adds a scope per route (read / write / shell) and
writes every privileged call into an append-only hash chain, so editing an
old audit row breaks verification from that point on.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS auth_tokens (
  id        TEXT PRIMARY KEY,
  actor     TEXT NOT NULL,
  scopes    TEXT NOT NULL,
  at        REAL NOT NULL,
  expires   REAL NOT NULL,
  last_used REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS audit (
  seq    INTEGER PRIMARY KEY AUTOINCREMENT,
  ts     REAL NOT NULL,
  actor  TEXT NOT NULL,
  action TEXT NOT NULL,
  scope  TEXT NOT NULL,
  detail TEXT NOT NULL,
  prev   TEXT NOT NULL,
  hash   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_ts ON audit(ts DESC);
"""

GENESIS = "0" * 64
RANKS = {"read": 1, "write": 2, "shell": 3}
DEFAULT_SCOPES = ("read", "write")

# Would rather the server be strict by default and easy to relax than the
# other way round: "auto" keeps loopback frictionless and demands a token
# for anything that arrives over the LAN.
MODE = os.environ.get("ELLA_AUTH", "auto").strip().lower() or "auto"
TOKEN_TTL_H = float(os.environ.get("ELLA_TOKEN_TTL_HOURS", "720") or 720)
PAIR_TTL = float(os.environ.get("ELLA_PAIR_TTL", "300") or 300)

_CODES: dict[str, dict[str, Any]] = {}     # code -> {scopes, actor, expires}
_FAILS: dict[str, dict[str, float]] = {}   # ip -> {count, first}

# Routes that never need a token: the app shell and the pairing door itself.
PUBLIC_PREFIXES = (
    "/app", "/hud", "/js/", "/css/", "/icons/", "/assets/",
    "/sw.js", "/manifest.webmanifest", "/favicon.ico", "/api/pair",
    # The capability catalogue is a static list of names; running one is not.
    "/api/adv",
)
PUBLIC_EXACT = {"/", "/app", "/hud", "/healthz", "/sw.js", "/manifest.webmanifest", "/favicon.ico"}

# Anything that changes state, spends money or touches the machine.
SHELL_PATHS = ("/api/db/restore", "/api/update/apply", "/api/tools/execute",
               "/api/agents/chain", "/api/docs/ingest")
WRITE_PREFIXES = ("/api/state", "/api/jobs", "/api/remind", "/api/triggers",
                  "/api/push/notify", "/api/connectors/", "/api/agents",
                  "/api/db/backup", "/api/branch", "/api/crash", "/api/stt",
                  "/api/tts", "/api/reindex", "/api/ops/facts", "/api/keys")


async def init(db) -> None:
    await db.executescript(SCHEMA)
    await db.commit()


# ── identity ──────────────────────────────────────────────────────────────

def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def normalise(scopes) -> list[str]:
    if isinstance(scopes, str):
        scopes = [s.strip() for s in scopes.split(",") if s.strip()]
    out = {s for s in (scopes or DEFAULT_SCOPES) if s in RANKS}
    for s in list(out):
        for lower, rank in RANKS.items():
            if rank < RANKS[s]:
                out.add(lower)
    return sorted(out, key=lambda s: RANKS[s])


async def mint(db, actor: str = "phone", scopes=DEFAULT_SCOPES, ttl_hours: float | None = None) -> dict[str, Any]:
    """Create a token. The token itself is shown once; only its hash is stored."""
    token = secrets.token_urlsafe(32)
    ttl = TOKEN_TTL_H if ttl_hours is None else ttl_hours
    now = time.time()
    granted = normalise(scopes)
    await db.execute(
        "INSERT INTO auth_tokens(id, actor, scopes, at, expires) VALUES (?,?,?,?,?)",
        (_hash(token), actor[:60], ",".join(granted), now, now + ttl * 3600),
    )
    await db.commit()
    await log(db, actor, "token.mint", "shell", {"scopes": granted, "ttl_h": ttl})
    return {"token": token, "actor": actor, "scopes": granted, "expires": now + ttl * 3600}


async def verify(db, token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    cur = await db.execute("SELECT id, actor, scopes, at, expires, last_used FROM auth_tokens WHERE id=?",
                           (_hash(str(token)),))
    row = await cur.fetchone()
    if not row:
        return None
    now = time.time()
    if float(row["expires"]) < now:
        return None
    if now - float(row["last_used"] or 0) > 60:
        await db.execute("UPDATE auth_tokens SET last_used=? WHERE id=?", (now, row["id"]))
        await db.commit()
    return {"actor": row["actor"], "scopes": row["scopes"].split(",") if row["scopes"] else [],
            "expires": row["expires"]}


async def revoke(db, prefix: str) -> int:
    prefix = (prefix or "").strip().lower()
    if len(prefix) < 8:
        raise ValueError("need at least 8 characters of the token id")
    cur = await db.execute("SELECT id, actor FROM auth_tokens")
    killed = 0
    for row in await cur.fetchall():
        if row["id"].startswith(prefix):
            await db.execute("DELETE FROM auth_tokens WHERE id=?", (row["id"],))
            killed += 1
            await log(db, row["actor"], "token.revoke", "shell", {"id": row["id"][:12]})
    await db.commit()
    return killed


async def revoke_all(db) -> int:
    cur = await db.execute("SELECT COUNT(*) AS n FROM auth_tokens")
    n = int((await cur.fetchone())["n"])
    await db.execute("DELETE FROM auth_tokens")
    await db.commit()
    await log(db, "owner", "token.revoke_all", "shell", {"revoked": n})
    return n


async def tokens(db) -> list[dict[str, Any]]:
    cur = await db.execute("SELECT id, actor, scopes, at, expires, last_used FROM auth_tokens ORDER BY at DESC")
    out = []
    for row in await cur.fetchall():
        out.append({"id": row["id"][:12], "actor": row["actor"], "scopes": row["scopes"],
                    "at": row["at"], "expires": row["expires"], "last_used": row["last_used"]})
    return out


# ── pairing ───────────────────────────────────────────────────────────────

def new_code(scopes=DEFAULT_SCOPES, actor: str = "phone", ttl: float | None = None) -> dict[str, Any]:
    code = f"{secrets.randbelow(1_000_000):06d}"
    now = time.time()
    _CODES[code] = {"scopes": normalise(scopes), "actor": actor, "expires": now + (PAIR_TTL if ttl is None else ttl)}
    return {"code": code, "expires": _CODES[code]["expires"], "scopes": _CODES[code]["scopes"]}


def pending() -> int:
    now = time.time()
    for code, rec in list(_CODES.items()):
        if rec["expires"] < now:
            _CODES.pop(code, None)
    return len(_CODES)


def _rate_limited(ip: str) -> bool:
    rec = _FAILS.get(ip)
    if not rec:
        return False
    if time.time() - rec["first"] > 60:
        _FAILS.pop(ip, None)
        return False
    return rec["count"] >= 6


def _note_fail(ip: str) -> None:
    rec = _FAILS.get(ip)
    if not rec or time.time() - rec["first"] > 60:
        _FAILS[ip] = {"count": 1, "first": time.time()}
    else:
        rec["count"] += 1


async def redeem(db, code: str, ip: str = "", actor: str = "phone") -> dict[str, Any]:
    """Trade a live 6-digit code for a bearer token."""
    if _rate_limited(ip):
        raise PermissionError("too many attempts, wait a minute")
    now = time.time()
    found = None
    for candidate, rec in list(_CODES.items()):
        if rec["expires"] < now:
            _CODES.pop(candidate, None)
            continue
        if hmac.compare_digest(candidate, str(code or "")):
            found = (candidate, rec)
            break
    if not found:
        _note_fail(ip)
        await log(db, ip or "unknown", "pair.deny", "write", {"reason": "wrong or expired code"})
        raise PermissionError("wrong or expired code")
    _CODES.pop(found[0], None)
    _FAILS.pop(ip, None)
    out = await mint(db, found[1]["actor"] or actor, found[1]["scopes"])
    await log(db, found[1]["actor"] or actor, "pair.ok", "write", {"ip": ip})
    return out


# ── scopes ────────────────────────────────────────────────────────────────

def is_public(method: str, path: str) -> bool:
    if path in PUBLIC_EXACT:
        return True
    if path.startswith("/api/pair"):
        return True
    # PC control guards itself: it refuses every non-loopback caller unless the
    # paired token is present (server/app.py::_pc_refuse), so it needs no scope.
    if path.startswith("/api/pc"):
        return True
    if method in ("GET", "HEAD") and path.startswith(PUBLIC_PREFIXES):
        return True
    return False


def scope_for(method: str, path: str) -> str | None:
    """Which scope a route demands. None means the route is public."""
    if is_public(method, path):
        return None
    if path.startswith(SHELL_PATHS):
        return "shell"
    if method in ("GET", "HEAD", "OPTIONS"):
        return "read"
    if method in ("POST", "PUT", "PATCH", "DELETE"):
        return "write"
    return "write"


def is_loopback(host: str | None) -> bool:
    h = (host or "").replace("::ffff:", "")
    return h in ("127.0.0.1", "::1", "localhost", "")


def allowed(actor_scopes: list[str], need: str | None) -> bool:
    if need is None:
        return True
    rank = RANKS.get(need, 2)
    return any(RANKS.get(s, 0) >= rank for s in actor_scopes)


async def authorize(db, token: str | None, need: str | None, client_host: str | None = None) -> dict[str, Any]:
    """Return {ok, actor, scopes, reason}. Loopback is trusted in `auto` mode."""
    if MODE == "off" or need is None:
        return {"ok": True, "actor": "local", "scopes": ["read", "write", "shell"], "reason": "off"}
    if MODE == "auto" and is_loopback(client_host) and not token:
        return {"ok": True, "actor": "local", "scopes": ["read", "write", "shell"], "reason": "loopback"}
    who = await verify(db, token)
    if not who:
        return {"ok": False, "actor": "anon", "scopes": [], "reason": "missing or expired token"}
    if not allowed(who["scopes"], need):
        return {"ok": False, "actor": who["actor"], "scopes": who["scopes"], "reason": f"scope {need} not granted"}
    return {"ok": True, "actor": who["actor"], "scopes": who["scopes"], "reason": "token"}


# ── CORS ──────────────────────────────────────────────────────────────────

def origins() -> list[str]:
    """Same-origin is free; everything else has to be named."""
    raw = os.environ.get("ELLA_ORIGINS", "")
    out = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    return out


def cors_origin(origin: str | None, host: str | None = None) -> str | None:
    """Same origin always passes: a page that was served by this very server (or a
    proxy in front of it that keeps the Host header) may call it, whatever host
    name the preview or deploy was given."""
    if not origin:
        return None
    o = origin.rstrip("/")
    if host:
        page = o.split("://", 1)[-1].rstrip("/")
        if page == host.rstrip("/"):
            return o
    for pattern in origins():
        if pattern == "*":
            return o
        if "*" in pattern:
            head, _, tail = pattern.rstrip("/").partition("*")
            if o.startswith(head) and o.endswith(tail):
                return o
            continue
        if pattern.rstrip("/") == o:
            return o
    # Loopback dev servers on any port, and the app itself.
    if o.startswith("http://127.0.0.1") or o.startswith("http://localhost") or o.startswith("http://[::1]"):
        return o
    return None


# ── audit chain ───────────────────────────────────────────────────────────

def _detail(payload: Any) -> str:
    try:
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)[:2000]
    except Exception:
        return json.dumps({"unserialisable": str(payload)[:200]})


def _link(prev: str, ts: float, actor: str, action: str, scope: str, detail: str) -> str:
    material = f"{prev}|{ts:.6f}|{actor}|{action}|{scope}|{detail}"
    return hashlib.sha256(material.encode()).hexdigest()


async def log(db, actor: str, action: str, scope: str, detail: Any = None) -> dict[str, Any]:
    """Append one row to the chain. Never raises: audit must not break a turn."""
    ts = time.time()
    detail_s = _detail(detail if detail is not None else {})
    try:
        cur = await db.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1")
        row = await cur.fetchone()
        prev = row["hash"] if row else GENESIS
        digest = _link(prev, ts, actor[:60], action[:80], scope[:12], detail_s)
        cur = await db.execute(
            "INSERT INTO audit(ts, actor, action, scope, detail, prev, hash) VALUES (?,?,?,?,?,?,?)",
            (ts, actor[:60], action[:80], scope[:12], detail_s, prev, digest),
        )
        await db.commit()
        return {"seq": cur.lastrowid, "hash": digest}
    except Exception:
        return {}


async def tail(db, limit: int = 50) -> list[dict[str, Any]]:
    cur = await db.execute(
        "SELECT seq, ts, actor, action, scope, detail, prev, hash FROM audit ORDER BY seq DESC LIMIT ?",
        (max(1, min(int(limit), 500)),),
    )
    out = []
    for row in await cur.fetchall():
        item = dict(row)
        try:
            item["detail"] = json.loads(item["detail"])
        except Exception:
            pass
        out.append(item)
    return out


async def verify_chain(db) -> dict[str, Any]:
    """Walk the chain from the start and recompute every link."""
    cur = await db.execute("SELECT seq, ts, actor, action, scope, detail, prev, hash FROM audit ORDER BY seq ASC")
    prev = GENESIS
    n = 0
    for row in await cur.fetchall():
        n += 1
        if row["prev"] != prev:
            return {"ok": False, "rows": n, "broken_at": row["seq"], "why": "prev does not match"}
        expect = _link(prev, float(row["ts"]), row["actor"], row["action"], row["scope"], row["detail"])
        if not hmac.compare_digest(expect, row["hash"]):
            return {"ok": False, "rows": n, "broken_at": row["seq"], "why": "hash mismatch"}
        prev = row["hash"]
    return {"ok": True, "rows": n, "head": prev}


def status() -> dict[str, Any]:
    return {"mode": MODE, "token_ttl_hours": TOKEN_TTL_H, "pair_ttl": PAIR_TTL,
            "origins": origins(), "pending_codes": pending()}
