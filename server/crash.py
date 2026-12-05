"""Crash reports that stay useful: deduplicated, redacted, never a token.

A crash report is a fingerprint (kind + first line of the message + top frame),
a count and the last stack. Secrets are stripped before anything is stored, so
a pasted API key in a console error cannot end up in the database.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any

from . import ops

SCHEMA = """
CREATE TABLE IF NOT EXISTS crashes (
  fingerprint TEXT PRIMARY KEY,
  kind        TEXT NOT NULL,
  message     TEXT NOT NULL,
  stack       TEXT NOT NULL DEFAULT '',
  context     TEXT NOT NULL DEFAULT '{}',
  count       INTEGER NOT NULL DEFAULT 1,
  first_ts    REAL NOT NULL,
  last_ts     REAL NOT NULL,
  version     TEXT NOT NULL DEFAULT '',
  ua          TEXT NOT NULL DEFAULT ''
);
"""

MAX_TEXT = int(os.environ.get("ELLA_CRASH_MAX", "6000") or 6000)


async def init(db) -> None:
    await db.executescript(SCHEMA)
    await db.commit()


def _clean(text: str) -> str:
    return ops.redact_secrets(str(text or ""))[:MAX_TEXT]


def fingerprint(kind: str, message: str, stack: str) -> str:
    first_frame = ""
    for line in (stack or "").splitlines():
        line = line.strip()
        if line and not line.startswith(("Error", "TypeError", "ReferenceError")) and "at " in line:
            first_frame = line
            break
    head = (message or "").splitlines()[0][:200] if message else ""
    return hashlib.sha256(f"{kind}|{head}|{first_frame[:200]}".encode()).hexdigest()[:24]


async def report(db, payload: dict[str, Any], ua: str = "") -> dict[str, Any]:
    kind = str(payload.get("kind") or "error")[:40]
    message = _clean(payload.get("message") or "")
    stack = _clean(payload.get("stack") or "")
    context = payload.get("context") or {}
    try:
        context = json.loads(_clean(json.dumps(context, default=str))) if context else {}
    except ValueError:
        context = {}
    fp = fingerprint(kind, message, stack)
    now = time.time()
    version = str(payload.get("version") or "")[:40]
    await db.execute(
        "INSERT INTO crashes(fingerprint, kind, message, stack, context, count, first_ts, last_ts, version, ua) "
        "VALUES (?,?,?,?,?,1,?,?,?,?) "
        "ON CONFLICT(fingerprint) DO UPDATE SET count=count+1, last_ts=excluded.last_ts, "
        "stack=excluded.stack, context=excluded.context, ua=excluded.ua",
        (fp, kind, message, stack, json.dumps(context, default=str)[:2000], now, now, version, ua[:200]),
    )
    await db.commit()
    cur = await db.execute("SELECT count FROM crashes WHERE fingerprint=?", (fp,))
    row = await cur.fetchone()
    return {"ok": True, "fingerprint": fp, "count": int(row["count"]) if row else 1}


async def listing(db, limit: int = 20, since: float = 0.0) -> list[dict[str, Any]]:
    cur = await db.execute(
        "SELECT fingerprint, kind, message, stack, context, count, first_ts, last_ts, version, ua "
        "FROM crashes WHERE last_ts >= ? ORDER BY last_ts DESC LIMIT ?",
        (since, max(1, min(int(limit), 100))),
    )
    out = []
    for row in await cur.fetchall():
        item = dict(row)
        try:
            item["context"] = json.loads(item["context"])
        except ValueError:
            pass
        out.append(item)
    return out


async def clear(db, fingerprint: str | None = None) -> int:
    if fingerprint:
        cur = await db.execute("DELETE FROM crashes WHERE fingerprint=?", (fingerprint,))
    else:
        cur = await db.execute("DELETE FROM crashes")
    await db.commit()
    return cur.rowcount or 0


async def stats(db) -> dict[str, Any]:
    cur = await db.execute("SELECT COUNT(*) AS kinds, COALESCE(SUM(count), 0) AS events, "
                           "MAX(last_ts) AS last FROM crashes")
    row = await cur.fetchone()
    return {"kinds": int(row["kinds"]), "events": int(row["events"] or 0),
            "last": row["last"] or 0, "stored": bool(row["kinds"])}


_IP_HIT: dict[str, list[float]] = {}


def rate_ok(ip: str, per_min: int = 20) -> bool:
    now = time.time()
    hits = [t for t in _IP_HIT.get(ip, []) if now - t < 60]
    hits.append(now)
    _IP_HIT[ip] = hits
    return len(hits) <= per_min


def looks_like_crash(payload: dict[str, Any]) -> bool:
    return isinstance(payload, dict) and bool(
        str(payload.get("message") or "").strip() or str(payload.get("stack") or "").strip())
