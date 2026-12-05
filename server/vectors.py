"""Real embeddings, a real vector index, and a hybrid rerank that says why.

Three layers, each able to fail without taking the app with it:

* embedding  — a paid multilingual model when a key is present, a local
               hashed-ngram fallback (clearly labelled) when it is not;
* index      — sqlite-vec's `vec0` virtual table when the extension loads,
               an exact scan of the stored vectors when it does not;
* ranking    — reciprocal-rank fusion of vector, keyword, recency and entity
               signal, so a hit can be explained instead of merely scored.

Everything is stamped with the model and dimension that produced it: mixing a
256-dim hashed vector with a 1536-dim OpenAI vector silently ruins ranking, so
the store keeps them apart and `reindex()` is the way across.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from typing import Any, Iterable

import httpx

from . import ops

EMBED_MODEL = os.environ.get("ELLA_EMBED_MODEL", "")  # empty: pick from the keys present
HASH_MODEL = "hashed-ngram-v1"
HASH_DIM = 256
RRF_K = 60
RECENT_HALF_LIFE = 14 * 86400.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS vec_map (
  rowid INTEGER PRIMARY KEY AUTOINCREMENT,
  id    TEXT NOT NULL UNIQUE,
  dim   INTEGER NOT NULL,
  model TEXT NOT NULL DEFAULT '',
  at    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS vec_map_model ON vec_map(model);
CREATE TABLE IF NOT EXISTS emb_meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  at    REAL NOT NULL
);
"""

_BACKEND: dict[str, Any] = {"name": None}


def _norm(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _token(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9\u0900-\u097f]+", text.lower()) if w]


def hashed(text: str, dim: int = HASH_DIM) -> list[float]:
    """Local fallback: hashed character n-grams. Not semantics, but stable."""
    vec = [0.0] * dim
    words = _token(text)
    for w in words:
        for size in (3, 4, 5):
            if len(w) < size:
                continue
            for i in range(len(w) - size + 1):
                gram = w[i:i + size]
                h = int(hashlib.blake2b(gram.encode(), digest_size=8).hexdigest(), 16)
                vec[h % dim] += 1.0 if h & 1 else -1.0
    return _norm(vec)


def _remote_plan() -> tuple[str, str] | None:
    """Which hosted embedding model to use, and its dimension."""
    want = (EMBED_MODEL or "").strip()
    if want.startswith("gemini") and os.environ.get("GEMINI_API_KEY"):
        return want, "gemini"
    if want.startswith("text-embedding") and os.environ.get("OPENAI_API_KEY"):
        return want, "openai"
    if want:
        return None
    if os.environ.get("OPENAI_API_KEY"):
        return "text-embedding-3-small", "openai"
    if os.environ.get("GEMINI_API_KEY"):
        return "text-embedding-004", "gemini"
    return None


def using() -> str:
    plan = _remote_plan()
    return plan[0] if plan else HASH_MODEL


async def _remote(texts: list[str], model: str, kind: str) -> list[list[float]]:
    if kind == "openai":
        async with httpx.AsyncClient(timeout=25.0) as client:
            r = await client.post(
                "https://api.openai.com/v1/embeddings",
                headers={"authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
                         "content-type": "application/json"},
                json={"model": model, "input": texts, "encoding_format": "float"},
            )
            r.raise_for_status()
            data = r.json()
        return [_norm([float(x) for x in item["embedding"]]) for item in data["data"]]
    async with httpx.AsyncClient(timeout=25.0) as client:
        out: list[list[float]] = []
        for text in texts:  # Gemini batches through batchEmbedContents
            r = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent",
                headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"], "content-type": "application/json"},
                json={"content": {"parts": [{"text": text[:8000]}]}},
            )
            r.raise_for_status()
            out.append(_norm([float(x) for x in r.json()["embedding"]["values"]]))
        return out


async def embed_many(texts: list[str], *, allow_remote: bool = True) -> tuple[list[list[float]], str]:
    """Vectors plus the model that produced them. Falls back, never dies."""
    texts = [t[:8000] for t in texts]
    if allow_remote:
        plan = _remote_plan()
        if plan:
            try:
                return await _remote(texts, plan[0], plan[1]), plan[0]
            except Exception as exc:
                _LAST_ERROR["text"] = f"{plan[0]}: {type(exc).__name__}: {str(exc)[:160]}"
                _LAST_ERROR["at"] = time.time()
    return [hashed(t) for t in texts], HASH_MODEL


_LAST_ERROR: dict[str, Any] = {}


# ── index ─────────────────────────────────────────────────────────────────

async def init(db) -> None:
    await db.executescript(SCHEMA)
    cols = {r[1] for r in await (await db.execute("PRAGMA table_info(mem_vec)")).fetchall()}
    for name, ddl in (("dim", "INTEGER NOT NULL DEFAULT 256"),
                      ("model", "TEXT NOT NULL DEFAULT ''"),
                      ("norm", "REAL NOT NULL DEFAULT 1")):
        if name not in cols:
            await db.execute(f"ALTER TABLE mem_vec ADD COLUMN {name} {ddl}")
    await db.commit()
    await backend(db)


async def backend(db) -> str:
    """'vec0' when sqlite-vec loads, 'scan' otherwise. Cached per process."""
    if _BACKEND["name"]:
        return _BACKEND["name"]
    try:
        import sqlite_vec  # optional dependency
        await db.enable_load_extension(True)
        await db.load_extension(sqlite_vec.loadable_path())
        await db.enable_load_extension(False)
        _BACKEND["name"] = "vec0"
    except Exception:
        _BACKEND["name"] = "scan"
    return _BACKEND["name"]


async def _vec_table(db, dim: int) -> bool:
    if await backend(db) != "vec0":
        return False
    try:
        await db.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS vec0_{dim} USING vec0(embedding float[{dim}])")
        await db.commit()
        return True
    except Exception:
        _BACKEND["name"] = "scan"
        return False


def _blob(vec: Iterable[float]) -> bytes:
    return json.dumps(list(vec)).encode()


async def upsert(db, ident: str, text: str, *, model: str | None = None,
                 vec: list[float] | None = None) -> dict[str, Any]:
    """Index one chunk. Re-indexing the same id replaces its vector."""
    ident = str(ident)[:120]
    if not text.strip():
        return {"id": ident, "skipped": "empty"}
    if vec is None:
        vectors, model_used = await embed_many([text])
        vec, model = vectors[0], (model or model_used)
    model = model or using()
    dim = len(vec)
    v = _norm(vec)
    now = time.time()
    await db.execute(
        "INSERT INTO mem_vec(id, text, vec, at, dim, model, norm) VALUES (?,?,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET text=excluded.text, vec=excluded.vec, at=excluded.at, "
        "dim=excluded.dim, model=excluded.model, norm=excluded.norm",
        (ident, text[:8000], _pack_vec(v), now, dim, model, 1.0),
    )
    await db.execute(
        "INSERT INTO vec_map(id, dim, model, at) VALUES (?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET dim=excluded.dim, model=excluded.model, at=excluded.at",
        (ident, dim, model, now),
    )
    await db.commit()
    cur = await db.execute("SELECT rowid FROM vec_map WHERE id=?", (ident,))
    row = await cur.fetchone()
    if row and await _vec_table(db, dim):
        try:
            await db.execute(f"DELETE FROM vec0_{dim} WHERE rowid=?", (row["rowid"],))
            await db.execute(f"INSERT INTO vec0_{dim}(rowid, embedding) VALUES (?,?)",
                             (row["rowid"], _blob(v)))
            await db.commit()
        except Exception:
            _BACKEND["name"] = "scan"
    return {"id": ident, "dim": dim, "model": model, "backend": await backend(db)}


def _pack_vec(v: list[float]) -> bytes:
    return _blob(v)


async def search(db, query: str, limit: int = 8, *, allow_remote: bool = True) -> list[dict[str, Any]]:
    """Nearest neighbours, vec0 KNN first, exact scan as the fallback."""
    q = (query or "").strip()
    if not q:
        return []
    vectors, model = await embed_many([q], allow_remote=allow_remote)
    qv = vectors[0]
    dim = len(qv)
    if await _vec_table(db, dim):
        cur = await db.execute(f"SELECT rowid, distance FROM vec0_{dim} WHERE embedding MATCH ? AND k = ?",
                               (_blob(qv), max(1, int(limit))))
        hits = await cur.fetchall()
        if hits:
            ids = [int(h["rowid"]) for h in hits]
            marks = ",".join("?" for _ in ids)
            cur = await db.execute(
                f"SELECT m.id, m.text, m.at, v.rowid FROM mem_vec m JOIN vec_map v ON v.id=m.id "
                f"WHERE v.rowid IN ({marks}) AND m.dim=?", (*ids, dim))
            by_row = {int(r["rowid"]): dict(r) for r in await cur.fetchall()}
            out = []
            for h in hits:
                row = by_row.get(int(h["rowid"]))
                if row:
                    out.append({"id": row["id"], "text": row["text"], "at": row["at"],
                                "score": round(1.0 / (1.0 + float(h["distance"])), 4),
                                "why": "vec0 knn"})
            if out:
                return out[:limit]
    # Exact scan: correct everywhere, slower past a few thousand rows.
    cur = await db.execute("SELECT id, text, vec, at, dim, model FROM mem_vec WHERE dim=? ORDER BY at DESC LIMIT 5000",
                           (dim,))
    scored = []
    for row in await cur.fetchall():
        vec = ops.unpack(row["vec"])
        if len(vec) != dim:
            continue
        score = sum(a * b for a, b in zip(qv, vec))
        scored.append({"id": row["id"], "text": row["text"], "at": row["at"],
                       "score": round(score, 4), "why": f"scan {row['model'] or model}"})
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:limit]


# ── hybrid rerank ─────────────────────────────────────────────────────────

async def _keyword(db, query: str, limit: int = 20) -> list[dict[str, Any]]:
    words = [w for w in _token(query) if len(w) > 2][:5]
    if not words:
        return []
    where = " OR ".join("lower(text) LIKE ?" for _ in words)
    cur = await db.execute(
        f"SELECT id, text, at FROM mem_vec WHERE {where} ORDER BY at DESC LIMIT ?",
        tuple(f"%{w}%" for w in words) + (max(1, limit),),
    )
    return [dict(r) for r in await cur.fetchall()]


async def _entity_boost(db, texts: dict[str, str]) -> tuple[dict[str, float], list[str]]:
    """Chunks that name something ELLA already knows she cares about rank up."""
    boosted: dict[str, float] = {}
    names: list[str] = []
    try:
        top = await ops.entities_top(db, 12)
    except Exception:
        return boosted, names
    names = [t["name"] for t in top if t.get("n", 0) >= 2][:8]
    for ident, text in texts.items():
        low = text.lower()
        hits = sum(1 for n in names if n.lower() in low)
        if hits:
            boosted[ident] = min(0.03, 0.01 * hits)
    return boosted, names


async def hybrid(db, query: str, limit: int = 5, *, allow_remote: bool = True) -> list[dict[str, Any]]:
    vec = await search(db, query, max(limit * 3, 12), allow_remote=allow_remote)
    kw = await _keyword(db, query, max(limit * 3, 12))
    pool: dict[str, dict[str, Any]] = {}
    for rank, hit in enumerate(vec):
        pool.setdefault(hit["id"], {**hit, "rrf": 0.0, "lists": []})
        pool[hit["id"]]["rrf"] += 1.0 / (RRF_K + rank + 1)
        pool[hit["id"]]["lists"].append("vector")
    for rank, hit in enumerate(kw):
        key = hit["id"]
        pool.setdefault(key, {"id": key, "text": hit["text"], "at": hit["at"],
                              "score": 0.0, "why": "", "rrf": 0.0, "lists": []})
        pool[key]["rrf"] += 1.0 / (RRF_K + rank + 1)
        pool[key]["lists"].append("keyword")
    if not pool:
        return []
    boost, names = await _entity_boost(db, {k: v.get("text", "") for k, v in pool.items()})
    now = time.time()
    for ident, row in pool.items():
        age = max(0.0, now - float(row.get("at") or now))
        recency = 0.5 ** (age / RECENT_HALF_LIFE)
        row["score"] = round(
            0.75 * row["score"] + row["rrf"] * 6.0 + 0.15 * recency + boost.get(ident, 0.0), 4)
        row["why"] = "+".join(row["lists"]) + (",recent" if recency > 0.5 else "") \
            + (",entity" if ident in boost else "")
        row["recency"] = round(recency, 3)
    ranked = sorted(pool.values(), key=lambda x: x["score"], reverse=True)[:limit]
    return ranked


async def reindex(db, limit: int = 500) -> dict[str, Any]:
    """Re-embed stored chunks with the model that is configured now."""
    model = using()
    cur = await db.execute("SELECT id, text FROM mem_vec ORDER BY at DESC LIMIT ?", (max(1, limit),))
    rows = [dict(r) for r in await cur.fetchall()]
    moved = 0
    for i in range(0, len(rows), 16):
        chunk = rows[i:i + 16]
        vectors, used = await embed_many([r["text"] for r in chunk])
        for row, vec in zip(chunk, vectors):
            await upsert(db, row["id"], row["text"], model=used, vec=vec)
            moved += 1
    await db.execute("INSERT INTO emb_meta(key, value, at) VALUES ('reindex', ?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value, at=excluded.at",
                     (model, time.time()))
    await db.commit()
    return {"reindexed": moved, "model": model, "backend": await backend(db)}


async def status(db) -> dict[str, Any]:
    cur = await db.execute("SELECT model, dim, COUNT(*) AS n FROM mem_vec GROUP BY model, dim")
    groups = [dict(r) for r in await cur.fetchall()]
    cur = await db.execute("SELECT COUNT(*) AS n FROM mem_vec")
    total = int((await cur.fetchone())["n"])
    return {"backend": await backend(db), "configured": using(),
            "remote": bool(_remote_plan()), "chunks": total, "groups": groups}
