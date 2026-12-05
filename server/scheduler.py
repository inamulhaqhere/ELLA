"""ELLA · scheduler — work that happens when no tab is open.

`js/missions.js` runs a mission inside the page that started it: close the tab and
the plan is gone. This is the server half: a `jobs` table, a five-field cron
parser, a `triggers` table for event-driven work (a file changed, mail arrived,
a build broke) and a single asyncio tick that the FastAPI lifespan starts.

Nothing here executes a tool by itself — it queues a run and hands it to the
runner callback, which is where the guardrails, the approval rule and the audit
row live. That keeps the scheduler dumb and the policy in one place.
"""

from __future__ import annotations

import json
import re
import secrets
import time
from typing import Any, Callable

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  cron TEXT NOT NULL,
  spec TEXT NOT NULL,
  on_ INTEGER NOT NULL DEFAULT 1,
  next_at REAL NOT NULL DEFAULT 0,
  last_at REAL NOT NULL DEFAULT 0,
  runs INTEGER NOT NULL DEFAULT 0,
  fails INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS job_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job TEXT NOT NULL,
  ts REAL NOT NULL,
  status TEXT NOT NULL,
  ms INTEGER NOT NULL DEFAULT 0,
  note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS runs_ts ON job_runs(ts DESC);
CREATE TABLE IF NOT EXISTS triggers (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  pattern TEXT NOT NULL DEFAULT '*',
  spec TEXT NOT NULL,
  on_ INTEGER NOT NULL DEFAULT 1,
  fired INTEGER NOT NULL DEFAULT 0,
  last_at REAL NOT NULL DEFAULT 0
);
"""

CRON_FIELDS = (("minute", 0, 59), ("hour", 0, 23), ("dom", 1, 31), ("month", 1, 12), ("dow", 0, 6))


async def init(db) -> None:
    await db.executescript(SCHEMA)
    await db.commit()


# ── cron ──────────────────────────────────────────────────────────────────

def _field(text: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = max(1, int(s))
        if part in ("*", "?"):
            start, end = lo, hi
        elif "-" in part:
            a, b = part.split("-", 1)
            start, end = int(a), int(b)
        else:
            start = end = int(part)
            if step > 1:
                end = hi
        start, end = max(lo, start), min(hi, end)
        out.update(range(start, end + 1, step))
    return out or set(range(lo, hi + 1))


def parse_cron(spec: str) -> dict[str, set[int]]:
    """Parse `m h dom mon dow`. Raises ValueError on anything else."""
    parts = str(spec).split()
    if len(parts) != len(CRON_FIELDS):
        raise ValueError("cron needs five fields: minute hour day month weekday")
    return {name: _field(parts[i], lo, hi) for i, (name, lo, hi) in enumerate(CRON_FIELDS)}


def next_run(spec: str, after: float | None = None) -> float | None:
    """First matching minute after `after`, in local time. None within a year."""
    c = parse_cron(spec)
    t = after or time.time()
    t = t - (t % 60) + 60
    for _ in range(60 * 24 * 366):
        lt = time.localtime(t)
        if (lt.tm_min in c["minute"] and lt.tm_hour in c["hour"]
                and lt.tm_mday in c["dom"] and lt.tm_mon in c["month"]
                and (lt.tm_wday + 1) % 7 in c["dow"]):
            return t
        t += 60
    return None


# ── jobs ──────────────────────────────────────────────────────────────────

def _id(prefix: str) -> str:
    # Milliseconds alone collided when two triggers were added in one loop.
    return f"{prefix}_{int(time.time() * 1000):x}{secrets.token_hex(2)}"


async def add_job(db, name: str, cron: str, spec: dict[str, Any]) -> dict[str, Any]:
    parse_cron(cron)
    ident = _id("job")
    now = time.time()
    nxt = next_run(cron, now) or 0
    await db.execute(
        "INSERT INTO jobs(id, name, cron, spec, on_, next_at, created) VALUES (?,?,?,?,1,?,?)",
        (ident, name[:120], cron, json.dumps(spec), nxt, now),
    )
    await db.commit()
    return {"id": ident, "name": name, "cron": cron, "next_at": nxt}


async def list_jobs(db) -> list[dict[str, Any]]:
    cur = await db.execute("SELECT * FROM jobs ORDER BY on_ DESC, next_at ASC")
    out = []
    for r in await cur.fetchall():
        d = dict(r)
        d["spec"] = json.loads(d["spec"])
        d["on"] = bool(d.pop("on_"))
        out.append(d)
    return out


async def set_job(db, ident: str, on: bool) -> bool:
    cur = await db.execute("UPDATE jobs SET on_=? WHERE id=?", (1 if on else 0, ident))
    await db.commit()
    return (cur.rowcount or 0) > 0


async def remove_job(db, ident: str) -> bool:
    cur = await db.execute("DELETE FROM jobs WHERE id=?", (ident,))
    await db.commit()
    return (cur.rowcount or 0) > 0


async def due_jobs(db, now: float | None = None) -> list[dict[str, Any]]:
    t = now or time.time()
    cur = await db.execute("SELECT * FROM jobs WHERE on_=1 AND next_at>0 AND next_at<=?", (t,))
    out = []
    for r in await cur.fetchall():
        d = dict(r)
        d["spec"] = json.loads(d["spec"])
        out.append(d)
    return out


async def finish_job(db, ident: str, cron: str, ok: bool, ms: int = 0, note: str = "") -> None:
    now = time.time()
    nxt = next_run(cron, now) or 0
    await db.execute(
        "UPDATE jobs SET last_at=?, next_at=?, runs=runs+1, fails=fails+(CASE WHEN ?=0 THEN 1 ELSE 0 END) "
        "WHERE id=?",
        (now, nxt, 1 if ok else 0, ident),
    )
    await db.execute(
        "INSERT INTO job_runs(job, ts, status, ms, note) VALUES (?,?,?,?,?)",
        (ident, now, "ok" if ok else "fail", int(ms), note[:300]),
    )
    await db.commit()


async def tick(db, runner: Callable[[dict[str, Any]], Any], now: float | None = None) -> list[str]:
    """Run everything that is due. `runner` gets the job spec and does the work."""
    ran = []
    for job in await due_jobs(db, now):
        started = time.time()
        ok, note = True, ""
        try:
            res = runner(job["spec"])
            if hasattr(res, "__await__"):
                res = await res
            if isinstance(res, dict) and res.get("status") == "error":
                ok, note = False, str(res.get("error", ""))[:300]
        except Exception as e:  # a broken job must not stop the rest
            ok, note = False, f"{type(e).__name__}: {e}"
        await finish_job(db, job["id"], job["cron"], ok, int((time.time() - started) * 1000), note)
        if job["spec"].get("once"):
            # A reminder is one shot: it must not come back next year on the same date.
            await set_job(db, job["id"], False)
        ran.append(job["id"])
    return ran


async def recent_runs(db, limit: int = 20) -> list[dict[str, Any]]:
    cur = await db.execute("SELECT * FROM job_runs ORDER BY ts DESC LIMIT ?", (limit,))
    return [dict(r) for r in await cur.fetchall()]


# ── triggers ──────────────────────────────────────────────────────────────

def matches(pattern: str, value: str) -> bool:
    """Glob-ish: `*` any run, `?` one char, everything else literal."""
    rx = "^" + re.escape(pattern).replace(r"\*", ".*").replace(r"\?", ".") + "$"
    return re.match(rx, value or "", re.I) is not None


async def add_trigger(db, kind: str, pattern: str, spec: dict[str, Any]) -> dict[str, Any]:
    ident = _id("trg")
    await db.execute(
        "INSERT INTO triggers(id, kind, pattern, spec, on_) VALUES (?,?,?,?,1)",
        (ident, kind, pattern or "*", json.dumps(spec)),
    )
    await db.commit()
    return {"id": ident, "kind": kind, "pattern": pattern}


async def list_triggers(db) -> list[dict[str, Any]]:
    cur = await db.execute("SELECT * FROM triggers ORDER BY kind")
    return [dict(r) for r in await cur.fetchall()]


async def remove_trigger(db, ident: str) -> bool:
    cur = await db.execute("DELETE FROM triggers WHERE id=?", (ident,))
    await db.commit()
    return (cur.rowcount or 0) > 0


async def fire(db, kind: str, value: str = "", payload: dict[str, Any] | None = None,
               now: float | None = None) -> list[dict[str, Any]]:
    """Mark matching triggers fired and return the specs a caller should run."""
    out = []
    for t in await list_triggers(db):
        if t["kind"] != kind or not t["on_"]:
            continue
        if not matches(t["pattern"], value):
            continue
        await db.execute(
            "UPDATE triggers SET fired=fired+1, last_at=? WHERE id=?", (now or time.time(), t["id"])
        )
        spec = json.loads(t["spec"])
        spec.setdefault("trigger", {})["kind"] = kind
        spec["trigger"]["value"] = value
        spec["trigger"]["payload"] = payload or {}
        out.append(spec)
    await db.commit()
    return out


# ── reminders in plain words ──────────────────────────────────────────────

_NUM = {"ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "chhe": 6, "saat": 7,
        "aath": 8, "nau": 9, "das": 10, "twenty": 20, "thirty": 30, "fifteen": 15}


def parse_when(text: str, now: float | None = None) -> float | None:
    """Turn "kal 4 baje", "in 20 minutes", "tomorrow 9am" into an epoch.

    Local time, best effort. Returns None rather than guessing wildly.
    """
    t = text.lower().strip()
    base = time.localtime(now or time.time())
    today = time.mktime((base.tm_year, base.tm_mon, base.tm_mday, 0, 0, 0, 0, 0, -1))
    day = 0
    if re.search(r"\b(kal|tomorrow)\b", t):
        day = 1
    elif re.search(r"\b(parso|day after)\b", t):
        day = 2
    elif re.search(r"\b(aaj|today|tonight)\b", t):
        day = 0

    m = re.search(r"\bin\s+(a|an|\d+)\s*(min|mins|minute|minutes|hour|hours|hr|hrs)\b", t)
    if m:
        n = 1 if m.group(1) in ("a", "an") else int(m.group(1))
        return (now or time.time()) + n * (3600 if m.group(2).startswith(("h", "hr")) else 60)

    tail = re.search(r"\bafter\s+(\d+)\s*(min|mins|minute|minutes|hour|hours|hr|hrs)\b", t)
    if tail:
        n = int(tail.group(1))
        return (now or time.time()) + n * (3600 if tail.group(2).startswith(("h", "hr")) else 60)

    tm = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje|bje)\b", t)
    if not tm:
        tm = re.search(r"\b(\d{1,2}):(\d{2})\b", t)
    if not tm:
        if re.search(r"\b(noon|dopahar)\b", t):
            return today + day * 86400 + 12 * 3600
        if re.search(r"\b(midnight|aadhi raat)\b", t):
            return today + (day or 1) * 86400
        return today + day * 86400 + 9 * 3600 if (day or re.search(r"\b(today|aaj|tomorrow|kal)\b", t)) else None

    hour = int(tm.group(1))
    minute = int(tm.group(2) or 0)
    ap = (tm.group(3) or "").lower() if tm.lastindex and tm.lastindex >= 3 else ""
    if ap == "pm" and hour < 12:
        hour += 12
    elif ap == "am":
        hour %= 12          # 12am is 00:00; any other am hour is already 24-hour
    elif ap == "baje" and hour <= 7:
        hour += 12          # "4 baje" after noon is 16:00 in the Hinglish sense
    ts = today + day * 86400 + hour * 3600 + minute * 60
    if ts < (now or time.time()) and day == 0 and not re.search(r"\b(aaj|today)\b", t):
        ts += 86400
    return ts
