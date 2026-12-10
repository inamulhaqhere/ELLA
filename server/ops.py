"""ELLA · ops — recall, budget and honesty.

Five things the rest of the server kept forgetting between restarts:

  recall      a vector index beside the FTS library, so "the Neon billing thing"
              finds the report even when the words differ
  cache       an answer cache with a TTL, so the same question is not paid twice
  ledger      spend written to SQLite per provider/day instead of a dict in memory
  health      per-provider success, latency and last error, so a silent fallback
              can be read back
  guard       a per-provider rate limiter, a cost forecast, a secret scanner and a
              citation liveness check

The vector is a hashed n-gram embedding: deterministic, no model download, no
network, and good enough to rank a library of a few thousand reports. It is
deliberately not called a neural embedding — `EMBED_VERSION` says what it is, and
`upsert_vec` takes any 256-float vector, so a real model can replace it later
without a schema change.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from typing import Any, Iterable

import httpx

EMBED_VERSION = "hashed-ngram-v1"
DIM = 256
CACHE_TTL = 24 * 3600
FORGET_WEIGHT = 0.05

SCHEMA = """
CREATE TABLE IF NOT EXISTS mem_vec (
  id TEXT PRIMARY KEY,
  text TEXT NOT NULL,
  vec BLOB NOT NULL,
  at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS answer_cache (
  key TEXT PRIMARY KEY,
  question TEXT NOT NULL,
  answer TEXT NOT NULL,
  provider TEXT NOT NULL DEFAULT '',
  usd REAL NOT NULL DEFAULT 0,
  hits INTEGER NOT NULL DEFAULT 0,
  at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS cache_at ON answer_cache(at DESC);
CREATE TABLE IF NOT EXISTS spend (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  day TEXT NOT NULL,
  provider TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'chat',
  usd REAL NOT NULL DEFAULT 0,
  tokens_in INTEGER NOT NULL DEFAULT 0,
  tokens_out INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS spend_day ON spend(day);
CREATE TABLE IF NOT EXISTS provider_health (
  provider TEXT PRIMARY KEY,
  ok INTEGER NOT NULL DEFAULT 0,
  fails INTEGER NOT NULL DEFAULT 0,
  wins INTEGER NOT NULL DEFAULT 0,
  last_ms INTEGER NOT NULL DEFAULT 0,
  last_error TEXT NOT NULL DEFAULT '',
  at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS entities (
  name TEXT NOT NULL,
  kind TEXT NOT NULL,
  n INTEGER NOT NULL DEFAULT 0,
  last REAL NOT NULL,
  PRIMARY KEY (name, kind)
);
CREATE TABLE IF NOT EXISTS entity_edges (
  a    TEXT NOT NULL,
  b    TEXT NOT NULL,
  n    INTEGER NOT NULL DEFAULT 1,
  last REAL NOT NULL,
  PRIMARY KEY (a, b)
);
CREATE TABLE IF NOT EXISTS facts (
  id TEXT PRIMARY KEY,
  text TEXT NOT NULL,
  weight REAL NOT NULL DEFAULT 1.0,
  pinned INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL,
  used REAL NOT NULL
);
"""


async def init(db) -> None:
    """Create the ops tables. Safe to call on every start."""
    await db.executescript(SCHEMA)
    # A database written before the token columns existed keeps its rows; the
    # counters are added beside them, so a day's spend stays readable either way.
    cols = {row[1] for row in await db.execute_fetchall("PRAGMA table_info(spend)")}
    for name in ("tokens_in", "tokens_out"):
        if name not in cols:
            await db.execute(f"ALTER TABLE spend ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0")
    await db.commit()


# ── recall ────────────────────────────────────────────────────────────────

_TOKEN = re.compile(r"[a-z0-9]+", re.I)


def embed(text: str, dim: int = DIM) -> list[float]:
    """Deterministic hashed n-gram embedding, L2-normalised.

    Words, word bigrams and character 3-grams are hashed into `dim` buckets with
    signed counts; a phrase that shares substrings lands near another even when
    the exact words differ ("billing" / "bill"). No model, no download.
    """
    vec = [0.0] * dim
    low = text.lower()
    words = _TOKEN.findall(low)
    grams: list[str] = list(words)
    grams += [f"{a} {b}" for a, b in zip(words, words[1:])]
    for w in words:
        padded = f"^{w}$"
        grams += [padded[i:i + 3] for i in range(max(1, len(padded) - 2))]
    for g in grams:
        h = int.from_bytes(hashlib.blake2b(g.encode(), digest_size=8).digest(), "big")
        idx = h % dim
        sign = -1.0 if (h >> 63) & 1 else 1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm:
        vec = [v / norm for v in vec]
    return vec


def _pack(vec: Iterable[float]) -> bytes:
    return json.dumps([round(v, 5) for v in vec], separators=(",", ":")).encode()


def unpack(blob: bytes) -> list[float]:
    return json.loads(blob.decode())


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


async def upsert_vec(db, ident: str, text: str) -> None:
    """Index one chunk of text. Re-indexing the same id replaces the vector."""
    if not text.strip():
        return
    from . import vectors
    try:
        await vectors.upsert(db, ident, text)
        return
    except Exception:
        pass
    await db.execute(
        "INSERT OR REPLACE INTO mem_vec(id, text, vec, at) VALUES (?,?,?,?)",
        (ident, text[:4000], _pack(embed(text)), time.time()),
    )
    await db.commit()


async def drop_vec(db, ident: str) -> None:
    await db.execute("DELETE FROM mem_vec WHERE id=?", (ident,))
    await db.commit()


async def semantic(db, query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Rank every indexed chunk against the query vector, best first."""
    qv = embed(query)
    cur = await db.execute("SELECT id, text, vec FROM mem_vec")
    rows = await cur.fetchall()
    scored = []
    for r in rows:
        s = cosine(qv, unpack(r["vec"]))
        if s > 0.01:
            scored.append({"id": r["id"], "text": r["text"], "score": round(s, 4)})
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:limit]


async def hybrid(db, query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Semantic and keyword hits merged: 0.6 vector, 0.4 phrase match.

    Keyword is a LIKE pass rather than FTS5 so this works even when the SQLite
    build has no FTS (the store already handles that case separately).
    """
    from . import vectors
    try:
        got = await vectors.hybrid(db, query, limit)
        if got:
            return got
    except Exception:
        pass
    sem = {r["id"]: r for r in await semantic(db, query, limit * 2)}
    words = [w for w in _TOKEN.findall(query.lower()) if len(w) > 2][:4]
    key: dict[str, dict[str, Any]] = {}
    if words:
        where = " OR ".join("lower(text) LIKE ?" for _ in words)
        cur = await db.execute(
            f"SELECT id, text FROM mem_vec WHERE {where} LIMIT ?",
            tuple(f"%{w}%" for w in words) + (limit * 2,),
        )
        for i, r in enumerate(await cur.fetchall()):
            key[r["id"]] = {"id": r["id"], "text": r["text"], "rank": 1.0 - i * 0.05}
    out: dict[str, dict[str, Any]] = {}
    for i in list(sem) + list(key):
        vec = sem.get(i, {}).get("score", 0.0)
        kw = key.get(i, {}).get("rank", 0.0)
        text = sem.get(i, {}).get("text") or key.get(i, {}).get("text", "")
        out[i] = {"id": i, "text": text, "score": round(0.6 * vec + 0.4 * kw, 4)}
    ranked = sorted(out.values(), key=lambda x: x["score"], reverse=True)
    return ranked[:limit]


# ── answer cache ──────────────────────────────────────────────────────────

def cache_key(question: str, provider: str = "", model: str = "") -> str:
    norm = " ".join(_TOKEN.findall(question.lower()))
    return hashlib.sha256(f"{norm}|{provider}|{model}".encode()).hexdigest()[:32]


async def cache_get(db, key: str, ttl: int = CACHE_TTL) -> dict[str, Any] | None:
    cur = await db.execute("SELECT * FROM answer_cache WHERE key=?", (key,))
    row = await cur.fetchone()
    if not row:
        return None
    if time.time() - row["at"] > ttl:
        await db.execute("DELETE FROM answer_cache WHERE key=?", (key,))
        await db.commit()
        return None
    await db.execute("UPDATE answer_cache SET hits=hits+1 WHERE key=?", (key,))
    await db.commit()
    return dict(row)


async def cache_put(db, key: str, question: str, answer: str,
                    provider: str = "", usd: float = 0.0) -> None:
    await db.execute(
        "INSERT OR REPLACE INTO answer_cache(key, question, answer, provider, usd, at) "
        "VALUES (?,?,?,?,?,?)",
        (key, question[:500], answer[:8000], provider, usd, time.time()),
    )
    await db.commit()


async def cache_stats(db) -> dict[str, Any]:
    cur = await db.execute("SELECT count(*), coalesce(sum(hits),0), coalesce(sum(usd),0) FROM answer_cache")
    n, hits, usd = await cur.fetchone()
    return {"entries": n, "hits": hits, "saved_usd": round(hits * (usd / n), 6) if n else 0.0}


async def cache_prune(db, ttl: int = CACHE_TTL) -> int:
    cur = await db.execute("DELETE FROM answer_cache WHERE at < ?", (time.time() - ttl,))
    await db.commit()
    return cur.rowcount or 0


# ── spend ledger ──────────────────────────────────────────────────────────

def _day(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts or time.time()))


async def spend_add(db, provider: str, model: str, usd: float,
                    kind: str = "chat", ts: float | None = None,
                    tokens_in: int = 0, tokens_out: int = 0) -> None:
    """Write one payment to the ledger. Survives restart; the in-memory dict did not.

    Tokens are recorded beside the money, because "how much is left" cannot be
    answered from a spend figure alone.
    """
    await db.execute(
        "INSERT INTO spend(ts, day, provider, model, kind, usd, tokens_in, tokens_out) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (ts or time.time(), _day(ts), provider, model, kind, float(usd or 0),
         int(tokens_in or 0), int(tokens_out or 0)),
    )
    await db.commit()


async def spend_today(db) -> dict[str, Any]:
    cur = await db.execute(
        "SELECT provider, count(*) n, sum(usd) usd, sum(tokens_in) tin, sum(tokens_out) tout "
        "FROM spend WHERE day=? GROUP BY provider",
        (_day(),),
    )
    rows = [dict(r) for r in await cur.fetchall()]
    tin = int(sum(r.get("tin") or 0 for r in rows))
    tout = int(sum(r.get("tout") or 0 for r in rows))
    return {"day": _day(), "total": round(sum(r["usd"] or 0 for r in rows), 6),
            "tokens_in": tin, "tokens_out": tout, "tokens": tin + tout,
            "calls": sum(int(r.get("n") or 0) for r in rows), "by_provider": rows}


async def spend_series(db, days: int = 14) -> list[dict[str, Any]]:
    cur = await db.execute(
        "SELECT day, sum(usd) usd, count(*) n FROM spend GROUP BY day ORDER BY day DESC LIMIT ?",
        (days,),
    )
    return [dict(r) for r in await cur.fetchall()][::-1]


async def spend_forecast(db, days: int = 7) -> dict[str, Any]:
    """Straight-line forecast from the last `days` of real ledger rows."""
    series = await spend_series(db, days)
    if not series:
        return {"per_day": 0.0, "per_month": 0.0, "days": 0, "confidence": "none"}
    total = sum(r["usd"] or 0 for r in series)
    per_day = total / max(1, len(series))
    conf = "low" if len(series) < 3 else ("medium" if len(series) < 7 else "ok")
    return {
        "per_day": round(per_day, 6),
        "per_month": round(per_day * 30, 4),
        "days": len(series),
        "confidence": conf,
    }


# ── provider health ───────────────────────────────────────────────────────

async def health_note(db, provider: str, ok: bool, ms: int = 0, error: str = "") -> None:
    await db.execute(
        "INSERT INTO provider_health(provider, ok, fails, wins, last_ms, last_error, at) "
        "VALUES (?,?,?,?,?,?,?) ON CONFLICT(provider) DO UPDATE SET "
        "ok=excluded.ok, fails=fails+(CASE WHEN excluded.ok=0 THEN 1 ELSE 0 END), "
        "wins=wins+(CASE WHEN excluded.ok=1 THEN 1 ELSE 0 END), "
        "last_ms=CASE WHEN excluded.ok=1 THEN excluded.last_ms ELSE last_ms END, "
        "last_error=CASE WHEN excluded.ok=1 THEN '' ELSE excluded.last_error END, "
        "at=excluded.at",
        (provider, 1 if ok else 0, 0 if ok else 1, 1 if ok else 0,
         int(ms), "" if ok else error[:300], time.time()),
    )
    await db.commit()


async def health_board(db) -> list[dict[str, Any]]:
    cur = await db.execute(
        "SELECT provider, ok, fails, wins, last_ms, last_error, at "
        "FROM provider_health ORDER BY ok ASC, fails DESC"
    )
    board = []
    for r in await cur.fetchall():
        d = dict(r)
        d["ok"] = bool(d["ok"])
        d["at"] = round(time.time() - d["at"], 1) if d["at"] else None
        board.append(d)
    return board


# ── turns that arrived ────────────────────────────────────────────────────
#
# The provider ledger above only knows model calls, so a turn answered from the
# answer cache left it empty and the self test read that as "nothing arrived"
# while the panel was plainly getting answers. This counts the sentence itself,
# cache hit or not, and survives a restart because it lives in the kv table.

TURN_NS = "ops"
TURN_KEY = "chat_turn"


async def turn_seen(db, text: str, provider: str = "", cached: bool = False) -> dict[str, Any]:
    """Note that a sentence reached the server. Never fails a turn over bookkeeping."""
    from . import state

    prev = await state.get(db, TURN_NS, TURN_KEY, None) or {}
    row = {
        "at": time.time(),
        "count": int(prev.get("count") or 0) + 1,
        "chars": len(text or ""),
        "provider": provider,
        "cached": bool(cached),
    }
    try:
        await state.put(db, TURN_NS, TURN_KEY, row)
    except Exception:  # noqa: BLE001 — a bookkeeping write must not lose the answer
        pass
    return row


async def turn_last(db) -> dict[str, Any] | None:
    from . import state

    try:
        return await state.get(db, TURN_NS, TURN_KEY, None)
    except Exception:  # noqa: BLE001 — the self test may run before the kv table exists
        return None


# ── rate limit ────────────────────────────────────────────────────────────

_BUCKETS: dict[str, dict[str, float]] = {}


def rate_ok(provider: str, per_min: int = 30, now: float | None = None) -> bool:
    """Token bucket in memory: a provider hammered by a loop gets spaced out.

    Returns False when the caller should back off; `rate_wait` says how long.
    """
    t = now or time.time()
    b = _BUCKETS.setdefault(provider, {"tokens": float(per_min), "at": t})
    rate = per_min / 60.0
    b["tokens"] = min(float(per_min), b["tokens"] + (t - b["at"]) * rate)
    b["at"] = t
    if b["tokens"] < 1.0:
        return False
    b["tokens"] -= 1.0
    return True


def rate_wait(provider: str, per_min: int = 30) -> float:
    b = _BUCKETS.get(provider)
    if not b:
        return 0.0
    return round(max(0.0, (1.0 - b["tokens"]) / (per_min / 60.0)), 1)


def rate_reset() -> None:
    _BUCKETS.clear()


# ── entities ──────────────────────────────────────────────────────────────

_ENT = (
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("url", re.compile(r"https?://[^\s)>\]]+")),
    ("money", re.compile(r"(?:rs\.?|inr|\$|usd)\s?\d[\d,]*(?:\.\d+)?", re.I)),
    ("date", re.compile(r"\b\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?\b|\b(?:kal|parso|aaj)\b", re.I)),
    ("handle", re.compile(r"(?<!\w)@[a-z0-9_]{2,30}", re.I)),
)


async def entities_scan(db, text: str, now: float | None = None) -> list[dict[str, Any]]:
    """Pull people, projects, links and amounts out of a message into a small graph."""
    found: dict[tuple[str, str], int] = {}
    for kind, rx in _ENT:
        for m in rx.finditer(text):
            found[(m.group(0)[:80], kind)] = found.get((m.group(0)[:80], kind), 0) + 1
    for w in re.findall(r"\b[A-Z][a-zA-Z]{2,}\b", text)[:20]:
        if w.lower() not in {"the", "and", "for", "this", "that", "ella"}:
            found[(w, "name")] = found.get((w, "name"), 0) + 1
    t = now or time.time()
    for (name, kind), n in found.items():
        await db.execute(
            "INSERT INTO entities(name, kind, n, last) VALUES (?,?,?,?) "
            "ON CONFLICT(name, kind) DO UPDATE SET n=n+excluded.n, last=excluded.last",
            (name, kind, n, t),
        )
    names = sorted({k[0] for k in found})
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            await db.execute(
                "INSERT INTO entity_edges(a, b, n, last) VALUES (?,?,1,?) "
                "ON CONFLICT(a, b) DO UPDATE SET n=n+1, last=excluded.last",
                (a.lower(), b.lower(), t),
            )
    await db.commit()
    return [{"name": k[0], "kind": k[1], "n": v} for k, v in sorted(found.items(), key=lambda x: -x[1])]


async def entities_top(db, limit: int = 20) -> list[dict[str, Any]]:
    cur = await db.execute(
        "SELECT name, kind, n, last FROM entities ORDER BY n DESC, last DESC LIMIT ?", (limit,)
    )
    return [dict(r) for r in await cur.fetchall()]


async def entity_neighbours(db, name: str, limit: int = 8) -> list[dict[str, Any]]:
    """Co-occurring entities: the reports where the name appears."""
    cur = await db.execute("SELECT text FROM mem_vec WHERE lower(text) LIKE ? LIMIT 40",
                           (f"%{name.lower()}%",))
    counts: dict[tuple[str, str], int] = {}
    for r in await cur.fetchall():
        for kind, rx in _ENT:
            for m in rx.finditer(r["text"]):
                if m.group(0).lower() != name.lower():
                    k = (m.group(0)[:80], kind)
                    counts[k] = counts.get(k, 0) + 1
    top = sorted(counts.items(), key=lambda x: -x[1])[:limit]
    if top:
        return [{"name": k[0], "kind": k[1], "n": v} for k, v in top]
    cur = await db.execute(
        "SELECT b AS name, n FROM entity_edges WHERE a=? UNION ALL "
        "SELECT a AS name, n FROM entity_edges WHERE b=? ORDER BY n DESC LIMIT ?",
        (name.lower(), name.lower(), limit),
    )
    return [{"name": r["name"], "kind": "edge", "n": int(r["n"])} for r in await cur.fetchall()]


# ── facts: decay and pinning ──────────────────────────────────────────────

async def fact_remember(db, text: str, pinned: bool = False) -> str:
    ident = hashlib.sha1(text.strip().lower().encode()).hexdigest()[:16]
    now = time.time()
    await db.execute(
        "INSERT INTO facts(id, text, weight, pinned, created, used) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET weight=min(2.0, weight+0.25), used=excluded.used",
        (ident, text[:2000], 1.0, 1 if pinned else 0, now, now),
    )
    await db.commit()
    await upsert_vec(db, f"fact:{ident}", text)
    return ident


async def fact_decay(db, half_life_days: float = 45.0, now: float | None = None) -> dict[str, int]:
    """Halve a fact's weight every `half_life_days`; forget the faded, unpinned ones.

    Memory that never fades is a hoard, not a memory. Pinned facts never drop.
    """
    t = now or time.time()
    cur = await db.execute("SELECT id, weight, used, pinned FROM facts")
    faded = forgotten = 0
    for r in await cur.fetchall():
        if r["pinned"]:
            continue
        age_days = max(0.0, (t - r["used"]) / 86400.0)
        w = r["weight"] * (0.5 ** (age_days / half_life_days))
        if w < FORGET_WEIGHT:
            await db.execute("DELETE FROM facts WHERE id=?", (r["id"],))
            await drop_vec(db, f"fact:{r['id']}")
            forgotten += 1
        elif abs(w - r["weight"]) > 1e-4:
            await db.execute("UPDATE facts SET weight=? WHERE id=?", (round(w, 4), r["id"]))
            faded += 1
    await db.commit()
    return {"faded": faded, "forgotten": forgotten}


async def fact_pin(db, ident: str, pinned: bool = True) -> bool:
    cur = await db.execute("UPDATE facts SET pinned=? WHERE id=?", (1 if pinned else 0, ident))
    await db.commit()
    return (cur.rowcount or 0) > 0


async def facts_top(db, limit: int = 20) -> list[dict[str, Any]]:
    cur = await db.execute(
        "SELECT id, text, weight, pinned, used FROM facts ORDER BY pinned DESC, weight DESC LIMIT ?",
        (limit,),
    )
    return [dict(r) for r in await cur.fetchall()]


async def fact_touch(db, idents: list[str], now: float | None = None) -> int:
    """A fact that comes up in conversation ages slower. Decay reads `used`."""
    if not idents:
        return 0
    t = now or time.time()
    marks = ",".join("?" for _ in idents)
    cur = await db.execute(
        f"UPDATE facts SET used=?, weight=min(2.0, weight + 0.02) WHERE id IN ({marks})",
        (t, *idents),
    )
    await db.commit()
    return cur.rowcount or 0


# ── digest ────────────────────────────────────────────────────────────────

async def digest(db, hours: int = 24, now: float | None = None) -> dict[str, Any]:
    """What happened since `hours` ago, in one paragraph plus the raw counts."""
    since = (now or time.time()) - hours * 3600
    out: dict[str, Any] = {"since": time.strftime("%Y-%m-%d %H:%M", time.gmtime(since)), "hours": hours}
    try:
        cur = await db.execute("SELECT count(*) FROM reports WHERE updated_at > ?", (since,))
        out["reports"] = (await cur.fetchone())[0]
    except Exception:
        out["reports"] = 0
    cur = await db.execute("SELECT count(*), coalesce(sum(usd),0) FROM spend WHERE ts > ?", (since,))
    n, usd = await cur.fetchone()
    out["spends"], out["usd"] = n, round(usd or 0, 6)
    # The digest is also used on a bare ops database (tests, a fresh install where
    # the store tables are not there yet), so helper traces are best effort.
    try:
        cur = await db.execute("SELECT count(*) FROM traces WHERE ts > ?", (since,))
        out["helper_runs"] = (await cur.fetchone())[0]
        cur = await db.execute(
            "SELECT agent, status, count(*) n FROM traces WHERE ts > ? GROUP BY agent, status", (since,)
        )
        out["by_helper"] = [dict(r) for r in await cur.fetchall()]
    except Exception:
        out["helper_runs"], out["by_helper"] = 0, []
    ents = await entities_top(db, 6)
    out["entities"] = ents
    names = ", ".join(e["name"] for e in ents[:4]) or "nothing new"
    out["line"] = (
        f"In the last {hours}h: {out['reports']} reports, {out['helper_runs']} helper runs, "
        f"${out['usd']} spent. Around: {names}."
    )
    return out


# ── secrets and citations ─────────────────────────────────────────────────

_SECRET_RX = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\b(?:ghp|gho|ghs|ghu)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"(?i)\b(?:api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{16,}"),
)


def scan_secrets(text: str) -> list[dict[str, Any]]:
    """Find anything that looks like a live key before it reaches a model.

    Returns what was found, never the value: only the kind and a masked tail.
    """
    hits = []
    for rx in _SECRET_RX:
        for m in rx.finditer(text or ""):
            val = m.group(0)
            hits.append({"kind": rx.pattern[:24], "masked": val[:4] + "…" + val[-3:], "at": m.start()})
    return hits


def redact_secrets(text: str) -> str:
    out = text or ""
    for rx in _SECRET_RX:
        out = rx.sub(lambda m: m.group(0)[:4] + "…redacted", out)
    return out


async def citations_check(urls: list[str], timeout: float = 6.0) -> list[dict[str, Any]]:
    """HEAD every cited link: a dead source is a claim you cannot stand behind."""
    out = []
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True,
                                 headers={"user-agent": "ELLA/1 citation-check"}) as c:
        for u in urls[:12]:
            try:
                r = await c.head(u)
                if r.status_code in (403, 405, 501):
                    r = await c.get(u)
                out.append({"url": u, "ok": 200 <= r.status_code < 400, "status": r.status_code})
            except Exception as e:
                out.append({"url": u, "ok": False, "status": 0, "error": type(e).__name__})
    return out


# ── documents ─────────────────────────────────────────────────────────────

def chunk_text(text: str, size: int = 900, overlap: int = 120) -> list[str]:
    """Split on paragraph boundaries where possible, so a chunk stays readable."""
    text = re.sub(r"\r\n?", "\n", (text or "").strip())
    if not text:
        return []
    paras = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paras:
        if len(buf) + len(p) + 2 <= size:
            buf = f"{buf}\n\n{p}" if buf else p
            continue
        if buf:
            chunks.append(buf)
        while len(p) > size:
            chunks.append(p[:size])
            p = p[size - overlap:]
        buf = p
    if buf:
        chunks.append(buf)
    return chunks
