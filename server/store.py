"""SQLite persistence: event log (for resume), report library, sources, FTS recall.

One writer connection guarded by an asyncio lock. Every server frame is stored
before it is broadcast, so replay after a reconnect is exact rather than
best-effort.
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any, Iterable

import aiosqlite

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  type TEXT NOT NULL,
  payload TEXT NOT NULL,
  ts REAL NOT NULL,
  UNIQUE(session_id, seq)
);
CREATE INDEX IF NOT EXISTS events_session_seq ON events(session_id, seq);

CREATE TABLE IF NOT EXISTS seen (
  session_id TEXT NOT NULL,
  client_id TEXT NOT NULL,
  ts REAL NOT NULL,
  PRIMARY KEY (session_id, client_id)
);

CREATE TABLE IF NOT EXISTS reports (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  topic TEXT NOT NULL,
  status TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'research',
  spoken TEXT NOT NULL DEFAULT '',
  summary TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS reports_topic ON reports(topic);

CREATE TABLE IF NOT EXISTS blocks (
  id TEXT PRIMARY KEY,
  report_id TEXT NOT NULL,
  ord INTEGER NOT NULL,
  kind TEXT NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS blocks_report ON blocks(report_id, ord);

CREATE TABLE IF NOT EXISTS sources (
  id TEXT PRIMARY KEY,
  report_id TEXT NOT NULL,
  n INTEGER NOT NULL,
  title TEXT NOT NULL,
  url TEXT NOT NULL,
  domain TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS sources_report ON sources(report_id, n);

CREATE TABLE IF NOT EXISTS traces (
  id TEXT PRIMARY KEY,
  ts REAL NOT NULL,
  agent TEXT NOT NULL,
  task TEXT NOT NULL,
  status TEXT NOT NULL,
  provider TEXT NOT NULL DEFAULT '',
  steps INTEGER NOT NULL DEFAULT 0,
  usd REAL NOT NULL DEFAULT 0,
  ms INTEGER NOT NULL DEFAULT 0,
  body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS traces_ts ON traces(ts DESC);
"""

FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS reports_fts USING fts5(
  topic, summary, report_id UNINDEXED, tokenize='porter'
);
"""

MAX_EVENTS_PER_SESSION = 20000


class Store:
    def __init__(self, path: str) -> None:
        self.path = path
        self.db: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()
        self._seq: dict[str, int] = {}
        self.fts = False

    async def open(self) -> None:
        self.db = await aiosqlite.connect(self.path)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript(SCHEMA)
        try:
            await self.db.executescript(FTS_SCHEMA)
            self.fts = True
        except Exception:
            self.fts = False
        await self.db.commit()

    async def close(self) -> None:
        if self.db:
            await self.db.close()

    async def ensure_session(self, session_id: str) -> None:
        assert self.db
        async with self._lock:
            await self.db.execute(
                "INSERT OR IGNORE INTO sessions(id, created_at) VALUES (?, ?)",
                (session_id, time.time()),
            )
            await self.db.commit()

    async def seen_client_id(self, session_id: str, client_id: str) -> bool:
        """Returns True when this client frame id was already handled."""
        assert self.db
        async with self._lock:
            cur = await self.db.execute(
                "SELECT 1 FROM seen WHERE session_id=? AND client_id=?", (session_id, client_id)
            )
            hit = await cur.fetchone()
            if hit:
                return True
            await self.db.execute(
                "INSERT INTO seen(session_id, client_id, ts) VALUES (?,?,?)",
                (session_id, client_id, time.time()),
            )
            await self.db.commit()
            return False

    async def append_trace(self, trace: dict[str, Any]) -> None:
        """Persist one agent run: task, every step, the final answer, cost."""
        assert self.db
        async with self._lock:
            await self.db.execute(
                "INSERT OR REPLACE INTO traces(id, ts, agent, task, status, provider, steps, usd, ms, body) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    trace["id"], trace["ts"], trace["agent"], trace["task"][:500],
                    trace["status"], trace.get("provider", ""), int(trace.get("steps", 0)),
                    float(trace.get("usd", 0.0)), int(trace.get("ms", 0)),
                    json.dumps(trace, ensure_ascii=False),
                ),
            )
            await self.db.commit()

    async def list_traces(self, limit: int = 20) -> list[dict[str, Any]]:
        assert self.db
        cur = await self.db.execute(
            "SELECT body FROM traces ORDER BY ts DESC LIMIT ?", (max(1, min(limit, 100)),)
        )
        rows = await cur.fetchall()
        return [json.loads(r["body"]) for r in rows]

    async def append_event(self, session_id: str, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Allocate the next seq and persist the frame. Returns the envelope."""
        assert self.db
        async with self._lock:
            seq = self._seq.get(session_id)
            if seq is None:
                cur = await self.db.execute(
                    "SELECT COALESCE(MAX(seq), 0) FROM events WHERE session_id=?", (session_id,)
                )
                row = await cur.fetchone()
                seq = int(row[0])
            seq += 1
            self._seq[session_id] = seq
            frame = {
                "v": 1,
                "id": uuid.uuid4().hex,
                "seq": seq,
                "ts": time.time(),
                "type": kind,
                "session": session_id,
                "payload": payload,
            }
            await self.db.execute(
                "INSERT INTO events(id, session_id, seq, type, payload, ts) VALUES (?,?,?,?,?,?)",
                (frame["id"], session_id, seq, kind, json.dumps(payload, default=str), frame["ts"]),
            )
            await self.db.commit()
        return frame

    async def events_after(self, session_id: str, after: int, limit: int = 500) -> list[dict[str, Any]]:
        assert self.db
        cur = await self.db.execute(
            "SELECT id, session_id, seq, type, payload, ts FROM events "
            "WHERE session_id=? AND seq>? ORDER BY seq ASC LIMIT ?",
            (session_id, after, limit),
        )
        rows = await cur.fetchall()
        return [
            {
                "v": 1,
                "id": r["id"],
                "seq": r["seq"],
                "ts": r["ts"],
                "type": r["type"],
                "session": r["session_id"],
                "payload": json.loads(r["payload"]),
            }
            for r in rows
        ]

    async def head_seq(self, session_id: str) -> int:
        assert self.db
        cur = await self.db.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM events WHERE session_id=?", (session_id,)
        )
        row = await cur.fetchone()
        return int(row[0])

    async def prune(self, session_id: str) -> None:
        assert self.db
        cur = await self.db.execute("SELECT COUNT(*) FROM events WHERE session_id=?", (session_id,))
        row = await cur.fetchone()
        if int(row[0]) <= MAX_EVENTS_PER_SESSION:
            return
        cutoff = int(row[0]) - MAX_EVENTS_PER_SESSION
        async with self._lock:
            await self.db.execute(
                "DELETE FROM events WHERE session_id=? AND seq<=?",
                (session_id, cutoff),
            )
            await self.db.commit()

    # ── report library ──────────────────────────────────────
    async def save_report(self, report: dict[str, Any], blocks: Iterable[dict[str, Any]],
                          sources: Iterable[dict[str, Any]]) -> None:
        assert self.db
        now = time.time()
        async with self._lock:
            await self.db.execute(
                "INSERT INTO reports(id, session_id, topic, status, kind, spoken, summary, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET status=excluded.status, spoken=excluded.spoken, "
                "summary=excluded.summary, updated_at=excluded.updated_at",
                (
                    report["id"], report["session_id"], report["topic"], report["status"],
                    report.get("kind", "research"), report.get("spoken", ""), report.get("summary", ""),
                    report.get("created_at", now), now,
                ),
            )
            await self.db.execute("DELETE FROM blocks WHERE report_id=?", (report["id"],))
            for i, b in enumerate(blocks):
                await self.db.execute(
                    "INSERT INTO blocks(id, report_id, ord, kind, payload) VALUES (?,?,?,?,?)",
                    (f"{report['id']}:{i}", report["id"], i, b.get("type", "?"), json.dumps(b, default=str)),
                )
            await self.db.execute("DELETE FROM sources WHERE report_id=?", (report["id"],))
            for s in sources:
                await self.db.execute(
                    "INSERT INTO sources(id, report_id, n, title, url, domain) VALUES (?,?,?,?,?,?)",
                    (f"{report['id']}:s{s['n']}", report["id"], s["n"], s["title"], s["url"], s.get("domain", "")),
                )
            if self.fts:
                await self.db.execute("DELETE FROM reports_fts WHERE report_id=?", (report["id"],))
                await self.db.execute(
                    "INSERT INTO reports_fts(topic, summary, report_id) VALUES (?,?,?)",
                    (report["topic"], report.get("summary", ""), report["id"]),
                )
            await self.db.commit()

    async def load_report(self, report_id: str) -> dict[str, Any] | None:
        assert self.db
        cur = await self.db.execute("SELECT * FROM reports WHERE id=?", (report_id,))
        row = await cur.fetchone()
        if not row:
            return None
        rep = dict(row)
        cur = await self.db.execute(
            "SELECT payload FROM blocks WHERE report_id=? ORDER BY ord", (report_id,)
        )
        rep["blocks"] = [json.loads(r["payload"]) for r in await cur.fetchall()]
        cur = await self.db.execute("SELECT * FROM sources WHERE report_id=? ORDER BY n", (report_id,))
        rep["sources"] = [
            {"n": r["n"], "title": r["title"], "url": r["url"], "domain": r["domain"]}
            for r in await cur.fetchall()
        ]
        return rep

    async def list_reports(self, session_id: str | None = None, query: str = "",
                           limit: int = 50) -> list[dict[str, Any]]:
        assert self.db
        limit = max(1, min(limit, 200))
        rows: list[Any]
        if query.strip():
            q = query.strip()
            if self.fts:
                # FTS5 syntax is brittle with user text; quote it as a phrase or
                # fall back to a LIKE scan when the phrase finds nothing.
                safe = '"' + q.replace('"', " ") + '"'
                try:
                    cur = await self.db.execute(
                        "SELECT r.* FROM reports_fts f JOIN reports r ON r.id=f.report_id "
                        "WHERE reports_fts MATCH ? ORDER BY r.updated_at DESC LIMIT ?",
                        (safe, limit),
                    )
                    rows = await cur.fetchall()
                except Exception:
                    rows = []
                if not rows:
                    cur = await self.db.execute(
                        "SELECT * FROM reports WHERE topic LIKE ? OR summary LIKE ? "
                        "ORDER BY updated_at DESC LIMIT ?",
                        (f"%{q}%", f"%{q}%", limit),
                    )
                    rows = await cur.fetchall()
            else:
                cur = await self.db.execute(
                    "SELECT * FROM reports WHERE topic LIKE ? OR summary LIKE ? "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (f"%{q}%", f"%{q}%", limit),
                )
                rows = await cur.fetchall()
        else:
            if session_id:
                cur = await self.db.execute(
                    "SELECT * FROM reports WHERE session_id=? ORDER BY updated_at DESC LIMIT ?",
                    (session_id, limit),
                )
            else:
                cur = await self.db.execute(
                    "SELECT * FROM reports ORDER BY updated_at DESC LIMIT ?", (limit,)
                )
            rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def search_context(self, text: str, limit: int = 5) -> list[dict[str, Any]]:
        words = [w for w in "".join(c if c.isalnum() or c.isspace() else " " for c in text).split()
                 if len(w) > 3][:6]
        if not words:
            return []
        like = " OR ".join(["topic LIKE ? OR summary LIKE ?"] * len(words))
        args: list[Any] = []
        for w in words:
            args += [f"%{w}%", f"%{w}%"]
        args.append(limit)
        assert self.db
        cur = await self.db.execute(
            f"SELECT id, topic, summary, updated_at FROM reports WHERE {like} "
            "ORDER BY updated_at DESC LIMIT ?", args
        )
        return [dict(r) for r in await cur.fetchall()]

    async def delete_report(self, report_id: str) -> bool:
        assert self.db
        async with self._lock:
            cur = await self.db.execute("DELETE FROM reports WHERE id=?", (report_id,))
            await self.db.execute("DELETE FROM blocks WHERE report_id=?", (report_id,))
            await self.db.execute("DELETE FROM sources WHERE report_id=?", (report_id,))
            if self.fts:
                await self.db.execute("DELETE FROM reports_fts WHERE report_id=?", (report_id,))
            await self.db.commit()
            return cur.rowcount > 0
