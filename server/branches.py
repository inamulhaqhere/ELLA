"""Conversation branches: fork a thread, keep the old one, compare later.

A branch is a snapshot of the history up to a message, plus the label the owner
gave it. Nothing is rewritten: forking copies, it never truncates, so the
original thread stays exactly as it was.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS branches (
  id       TEXT PRIMARY KEY,
  session  TEXT NOT NULL,
  parent   TEXT NOT NULL DEFAULT '',
  at_index INTEGER NOT NULL DEFAULT 0,
  label    TEXT NOT NULL DEFAULT '',
  history  TEXT NOT NULL DEFAULT '[]',
  at       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS branches_session ON branches(session, at DESC);
"""


async def init(db) -> None:
    await db.executescript(SCHEMA)
    await db.commit()


async def fork(db, session: str, history: list[dict[str, Any]], at_index: int | None = None,
               label: str = "", parent: str = "") -> dict[str, Any]:
    """Snapshot `history[:at_index]` and hand back a branch id to continue from."""
    hist = history if isinstance(history, list) else []
    idx = len(hist) if at_index is None else max(0, min(int(at_index), len(hist)))
    ident = uuid.uuid4().hex[:12]
    snapshot = json.dumps(hist[:idx], ensure_ascii=False)[:200000]
    await db.execute(
        "INSERT INTO branches(id, session, parent, at_index, label, history, at) VALUES (?,?,?,?,?,?,?)",
        (ident, session or "main", parent[:24], idx, (label or "branch")[:80], snapshot, time.time()),
    )
    await db.commit()
    return {"id": ident, "session": session or "main", "label": label or "branch",
            "messages": idx, "parent": parent}


async def listing(db, session: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
    if session:
        cur = await db.execute(
            "SELECT id, session, parent, at_index, label, at FROM branches WHERE session=? "
            "ORDER BY at DESC LIMIT ?", (session, max(1, min(limit, 100))),
        )
    else:
        cur = await db.execute(
            "SELECT id, session, parent, at_index, label, at FROM branches ORDER BY at DESC LIMIT ?",
            (max(1, min(limit, 100)),),
        )
    return [dict(r) for r in await cur.fetchall()]


async def get(db, ident: str) -> dict[str, Any]:
    cur = await db.execute("SELECT * FROM branches WHERE id=?", (ident,))
    row = await cur.fetchone()
    if not row:
        raise LookupError("no such branch")
    out = dict(row)
    try:
        out["history"] = json.loads(out["history"])
    except ValueError:
        out["history"] = []
    return out


async def rename(db, ident: str, label: str) -> bool:
    cur = await db.execute("UPDATE branches SET label=? WHERE id=?", (label[:80], ident))
    await db.commit()
    return (cur.rowcount or 0) > 0


async def delete(db, ident: str) -> bool:
    cur = await db.execute("DELETE FROM branches WHERE id=?", (ident,))
    await db.commit()
    return (cur.rowcount or 0) > 0


async def diff(db, a: str, b: str) -> dict[str, Any]:
    """What actually differs between two branches, by message text."""
    left, right = await get(db, a), await get(db, b)
    lt = [m.get("content", "") for m in left["history"]]
    rt = [m.get("content", "") for m in right["history"]]
    shared = 0
    for x, y in zip(lt, rt):
        if x != y:
            break
        shared += 1
    return {"a": a, "b": b, "shared_messages": shared,
            "only_a": lt[shared:][:20], "only_b": rt[shared:][:20]}
