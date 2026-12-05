"""Server-side state: desk layout, settings, memory mirror, one small KV table.

The static UI kept all of this in localStorage only, so the phone and the PC
disagreed and clearing the cache lost the desk. A key/value table keyed by
namespace gives both apps one place to read and write.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
  ns      TEXT NOT NULL,
  key     TEXT NOT NULL,
  value   TEXT NOT NULL,
  updated REAL NOT NULL,
  PRIMARY KEY (ns, key)
);
"""

MAX_VALUE = 200_000
_NS = re.compile(r"^[a-z0-9._-]{1,40}$")
_KEY = re.compile(r"^[a-zA-Z0-9._:-]{1,120}$")


class StateError(ValueError):
    pass


def _check(ns: str, key: str | None = None) -> None:
    if not _NS.match(ns or ""):
        raise StateError("namespace must be lowercase letters, digits, dot, dash or underscore")
    if key is not None and not _KEY.match(key or ""):
        raise StateError("key must be short and plain")


async def init(db) -> None:
    await db.executescript(SCHEMA)
    await db.commit()


async def put(db, ns: str, key: str, value: Any) -> dict[str, Any]:
    _check(ns, key)
    blob = json.dumps(value, ensure_ascii=False)
    if len(blob) > MAX_VALUE:
        raise StateError(f"value too large ({len(blob)} bytes, limit {MAX_VALUE})")
    at = time.time()
    await db.execute(
        "INSERT INTO kv(ns, key, value, updated) VALUES (?,?,?,?) "
        "ON CONFLICT(ns, key) DO UPDATE SET value=excluded.value, updated=excluded.updated",
        (ns, key, blob, at),
    )
    await db.commit()
    return {"ns": ns, "key": key, "updated": at, "bytes": len(blob)}


async def get(db, ns: str, key: str, default: Any = None) -> Any:
    _check(ns, key)
    cur = await db.execute("SELECT value FROM kv WHERE ns=? AND key=?", (ns, key))
    row = await cur.fetchone()
    if not row:
        return default
    try:
        return json.loads(row[0])
    except (ValueError, TypeError):
        return default


async def all(db, ns: str) -> dict[str, Any]:
    _check(ns)
    cur = await db.execute("SELECT key, value, updated FROM kv WHERE ns=? ORDER BY key", (ns,))
    out: dict[str, Any] = {}
    for key, blob, updated in await cur.fetchall():
        try:
            out[key] = {"value": json.loads(blob), "updated": updated}
        except (ValueError, TypeError):
            continue
    return out


async def drop(db, ns: str, key: str) -> bool:
    _check(ns, key)
    cur = await db.execute("DELETE FROM kv WHERE ns=? AND key=?", (ns, key))
    await db.commit()
    return bool(cur.rowcount)


async def namespaces(db) -> list[dict[str, Any]]:
    cur = await db.execute(
        "SELECT ns, count(*) n, sum(length(value)) bytes, max(updated) updated "
        "FROM kv GROUP BY ns ORDER BY ns"
    )
    return [dict(r) for r in await cur.fetchall()]
