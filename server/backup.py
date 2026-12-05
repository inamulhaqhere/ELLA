"""Backups you can prove, restores you can undo, an export that outlives SQLite.

`VACUUM INTO` gives a consistent single-file snapshot without stopping the
server. A restore first writes a `pre-restore` snapshot, checks the candidate
with `integrity_check`, and only then swaps the file — so the worst case is a
rolled-back restore, not a lost database.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

KEEP = int(os.environ.get("ELLA_BACKUP_KEEP", "10") or 10)


def directory() -> Path:
    return Path(os.environ.get("ELLA_BACKUP_DIR", "var/backups"))


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _integrity(path: Path) -> dict[str, Any]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts = {}
        for t in tables:
            try:
                counts[t] = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            except sqlite3.DatabaseError:
                counts[t] = -1
        return {"ok": ok == "ok", "integrity": ok, "tables": len(tables), "rows": sum(
            v for v in counts.values() if v > 0), "counts": counts}
    finally:
        con.close()


async def create(store, label: str = "manual") -> dict[str, Any]:
    """Snapshot the live database. Cheap enough to run before every restore."""
    directory().mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe = "".join(c for c in label if c.isalnum() or c in "-_")[:24] or "manual"
    path = directory() / f"ella-{stamp}-{safe}.db"
    await store.db.execute("VACUUM INTO ?", (str(path),))
    await store.db.commit()
    meta = {"name": path.name, "path": str(path), "bytes": path.stat().st_size,
            "sha256": _sha(path), "at": time.time(), "label": safe, **_integrity(path)}
    (directory() / f"{path.name}.json").write_text(json.dumps(meta, indent=2))
    await prune()
    return meta


def listing() -> list[dict[str, Any]]:
    out = []
    for path in sorted(directory().glob("ella-*.db"), reverse=True):
        meta_path = path.with_name(path.name + ".json")
        if meta_path.exists():
            try:
                out.append(json.loads(meta_path.read_text()))
                continue
            except ValueError:
                pass
        out.append({"name": path.name, "path": str(path), "bytes": path.stat().st_size,
                    "at": path.stat().st_mtime, "sha256": _sha(path)})
    return out


async def prune(keep: int = KEEP) -> int:
    files = sorted(directory().glob("ella-*.db"), reverse=True)
    removed = 0
    for path in files[keep:]:
        try:
            path.unlink()
            path.with_name(path.name + ".json").unlink(missing_ok=True)
            removed += 1
        except OSError:
            pass
    return removed


def _resolve(name: str) -> Path:
    """Only a file inside the backup directory may be restored."""
    name = os.path.basename(name or "")
    path = (directory() / name).resolve()
    if not str(path).startswith(str(directory().resolve())) or not path.exists():
        raise FileNotFoundError(name)
    if path.suffix != ".db":
        raise ValueError("not a backup file")
    return path


async def restore(store, name: str, *, allow_downgrade: bool = True) -> dict[str, Any]:
    backup = _resolve(name)
    check = _integrity(backup)
    if not check["ok"]:
        raise ValueError(f"backup failed integrity_check: {check['integrity']}")

    safety = await create(store, "pre-restore")
    db_path = Path(store.path)
    if not allow_downgrade and db_path.exists() and db_path.stat().st_size > backup.stat().st_size * 4:
        raise ValueError("refusing: the live database is far bigger than this backup")

    await store.close()
    for suffix in ("-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)
    await asyncio.to_thread(_copy, backup, db_path)
    await store.open()
    return {"restored": backup.name, "pre_restore": safety["name"], "integrity": check,
            "bytes": db_path.stat().st_size}


def _copy(src: Path, dst: Path) -> None:
    tmp = dst.with_suffix(".restore-tmp")
    tmp.write_bytes(src.read_bytes())
    os.replace(tmp, dst)


EXPORT_TABLES = ("mem_vec", "facts", "entities", "entity_edges", "branches", "answer_cache",
                 "spend", "audit", "auth_tokens", "sessions", "reports", "blocks", "sources",
                 "jobs", "job_runs", "reminders", "pushes", "kv", "critic", "tool_runs", "tool_calls",
                 "crashes")


async def export(store, fmt: str = "json") -> tuple[bytes, str, str]:
    """Everything a human might want to read, in one file."""
    if fmt not in ("json", "jsonl"):
        raise ValueError("format must be json or jsonl")
    dump: dict[str, Any] = {"at": time.time(), "version": 1, "tables": {}}
    for table in EXPORT_TABLES:
        try:
            cur = await store.db.execute(f'SELECT * FROM "{table}"')
        except Exception:
            continue
        dump["tables"][table] = [dict(r) for r in await cur.fetchall()]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if fmt == "json":
        body = json.dumps(dump, ensure_ascii=False, default=str).encode()
        return body, f"ella-export-{stamp}.json", "application/json"
    lines = []
    for table, rows in dump["tables"].items():
        for row in rows:
            lines.append(json.dumps({"table": table, **row}, ensure_ascii=False, default=str))
    return ("\n".join(lines) + "\n").encode(), f"ella-export-{stamp}.jsonl", "application/x-ndjson"


def stats() -> dict[str, Any]:
    files = listing()
    return {"dir": str(directory()), "count": len(files), "keep": KEEP,
            "latest": files[0] if files else None,
            "bytes": sum(f.get("bytes", 0) for f in files)}
