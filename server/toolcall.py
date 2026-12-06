"""Native tool calling: one schema set, vendor dialects, approval, traces.

ELLA may plan and read on her own; anything that writes, sends or spends needs
the owner's word. Every step — model text, tool name, arguments, result — lands
in `tool_runs`, so a turn can be replayed afterwards instead of guessed at.
"""

from __future__ import annotations

import html
import ipaddress
import json
import os
import re
import socket
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from . import advanced, ops, providers, push, security, websearch

MAX_STEPS = int(os.environ.get("ELLA_TOOL_STEPS", "5") or 5)
MAX_RESULT = 4000

SCHEMA = """
CREATE TABLE IF NOT EXISTS tool_runs (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  ts       REAL NOT NULL,
  session  TEXT NOT NULL DEFAULT '',
  question TEXT NOT NULL,
  messages TEXT NOT NULL DEFAULT '[]',
  steps    INTEGER NOT NULL DEFAULT 0,
  usd      REAL NOT NULL DEFAULT 0,
  ok       INTEGER NOT NULL DEFAULT 1,
  provider TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS tool_calls (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id   INTEGER NOT NULL,
  step     INTEGER NOT NULL,
  name     TEXT NOT NULL,
  args     TEXT NOT NULL DEFAULT '{}',
  result   TEXT NOT NULL DEFAULT '',
  ok       INTEGER NOT NULL DEFAULT 1,
  ms       INTEGER NOT NULL DEFAULT 0,
  approved INTEGER NOT NULL DEFAULT 0
);
"""


def _obj(props: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required or list(props)}


# The boundary is here, in two flags per tool. Read-only tools run alone;
# side-effecting ones stop and ask.
TOOLS: tuple[dict[str, Any], ...] = (
    {
        "name": "time_now",
        "description": "Current date and time on this machine, with the weekday.",
        "parameters": _obj({}),
        "side_effect": False, "scope": "read",
    },
    {
        "name": "recall_memory",
        "description": "Search ELLA's library and memory for what she already knows about a topic.",
        "parameters": _obj({"query": {"type": "string", "description": "what to look for"}}),
        "side_effect": False, "scope": "read",
    },
    {
        "name": "remember",
        "description": "Store one durable fact about the owner for later turns.",
        "parameters": _obj({"fact": {"type": "string", "description": "one sentence, in the owner's words"}}),
        "side_effect": True, "scope": "write",
    },
    {
        "name": "fetch_url",
        "description": "Read a public web page as plain text. Private and local addresses are refused.",
        "parameters": _obj({"url": {"type": "string", "description": "https URL"}}),
        "side_effect": False, "scope": "read",
    },
    {
        "name": "web_search",
        "description": "Search the live internet (no key needed) and get titles, URLs and snippets. "
                       "Use it for anything current, then fetch_url the best hit to read it.",
        "parameters": _obj({"query": {"type": "string", "description": "what to search for"},
                            "limit": {"type": "integer", "description": "1-8 results, default 5"}}),
        "side_effect": False, "scope": "read",
    },
    {
        "name": "notify",
        "description": "Send a push notification to the owner's paired devices.",
        "parameters": _obj({"title": {"type": "string"}, "body": {"type": "string"}}),
        "side_effect": True, "scope": "write",
    },
    {
        "name": "adv",
        "description": "Run one of ELLA's built-in utilities and get the real answer. Names: tldr, keywords, "
                       "reading_time, sentences, text_diff, readability, slugify, redact, sentiment, "
                       "detect_language, title_case, json_query, json_pretty, regex_test, cron_explain, "
                       "cron_next, b64, url_codec, jwt_decode, digest, uuid_new, password_strength, "
                       "password_make, md_toc, date_diff, business_days, tz_convert, duration_human, "
                       "unit_convert, percent_change, compound, emi, bill_split, stats, percentile, "
                       "histogram, csv_to_json, csv_stats, disk_usage, large_files, dup_files, secret_scan, "
                       "url_safety, rate_limit_plan, health_score, checksum_tree, pomodoro, agenda, "
                       "checklist, eisenhower, pert. Pass the arguments the utility expects as an object.",
        "parameters": _obj({"name": {"type": "string", "description": "utility name, e.g. emi or tldr"},
                            "args": {"type": "object", "description": "that utility's arguments"}},
                           ["name"]),
        "side_effect": False, "scope": "read",
    },
)

BY_NAME = {t["name"]: t for t in TOOLS}


async def init(db) -> None:
    await db.executescript(SCHEMA)
    await db.commit()


def schemas() -> list[dict[str, Any]]:
    return [{"name": t["name"], "description": t["description"], "parameters": t["parameters"],
             "side_effect": t["side_effect"], "scope": t["scope"]} for t in TOOLS]


def _tagfree(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|template).*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    raw = html.unescape(raw)
    return re.sub(r"\s+", " ", raw).strip()


def _private_url(url: str) -> bool:
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return True
    if not host:
        return True
    if host in ("localhost", "metadata.google.internal"):
        return True
    try:
        for info in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return True
    except (socket.gaierror, ValueError):
        return True
    return False


async def execute(db, name: str, args: dict[str, Any], *, session: str = "") -> dict[str, Any]:
    """Run one tool. Returns {ok, result}. Never raises for ordinary failures."""
    args = args if isinstance(args, dict) else {}
    t0 = time.perf_counter()
    try:
        if name == "time_now":
            now = time.localtime()
            out = time.strftime("%A, %d %B %Y, %H:%M", now) + time.strftime(" %Z", now).rstrip()
        elif name == "recall_memory":
            hits = await ops.hybrid(db, str(args.get("query") or "")[:500], 5)
            out = [{"score": h.get("score"), "text": h.get("text", "")[:400]} for h in hits] or "nothing stored yet"
        elif name == "remember":
            ident = await ops.fact_remember(db, str(args.get("fact") or "")[:1000])
            out = {"stored": ident}
        elif name == "fetch_url":
            url = str(args.get("url") or "")
            if not url.startswith(("http://", "https://")) or _private_url(url):
                return {"ok": False, "result": "refused: only public http(s) URLs are readable"}
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True,
                                         headers={"user-agent": "ELLA/1.0 (+local assistant)"}) as client:
                r = await client.get(url)
            out = {"status": r.status_code, "url": str(r.url), "text": _tagfree(r.text)[:MAX_RESULT]}
        elif name == "web_search":
            try:
                limit = int(args.get("limit") or 5)
            except (TypeError, ValueError):
                limit = 5
            found = await websearch.search(str(args.get("query") or "")[:300], max(1, min(limit, 8)))
            out = found if found.get("ok") else f"no results ({'; '.join(found.get('notes') or [])})"
        elif name == "adv":
            try:
                out = advanced.run(str(args.get("name") or ""), args.get("args") or {})["result"]
            except KeyError:
                out = "unknown utility; call one of the names in the tool description"
            except ValueError as exc:
                out = f"could not run that: {exc}"
        elif name == "notify":
            sent = await push.notify(db, str(args.get("title") or "ELLA")[:80], str(args.get("body") or "")[:300])
            out = {"sent": sent}
        else:
            return {"ok": False, "result": f"unknown tool {name}"}
    except Exception as exc:
        return {"ok": False, "result": f"{type(exc).__name__}: {str(exc)[:200]}",
                "ms": int((time.perf_counter() - t0) * 1000)}
    return {"ok": True, "result": out, "ms": int((time.perf_counter() - t0) * 1000)}


async def run(db, question: str, history: list[dict[str, str]] | None = None, *,
              approve: bool = False, max_steps: int = MAX_STEPS,
              provider: str | None = None, session: str = "",
              system: str = "") -> dict[str, Any]:
    """Think → call tools → answer, bounded by steps and by the owner's approval."""
    messages: list[dict[str, Any]] = []
    if system:
        messages.append({"role": "system", "content": system})
    for m in (history or [])[-8:]:
        if m.get("content"):
            messages.append({"role": "assistant" if m.get("role") == "assistant" else "user",
                             "content": str(m["content"])[:2000]})
    messages.append({"role": "user", "content": question[:4000]})

    trace: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    usd = 0.0
    steps = 0
    text = ""
    used_provider = ""
    started = time.time()

    cur = await db.execute(
        "INSERT INTO tool_runs(ts, session, question, messages, steps, usd, ok, provider) VALUES (?,?,?,?,?,?,?,?)",
        (started, session, question[:2000], "[]", 0, 0.0, 1, ""),
    )
    run_id = int(cur.lastrowid or 0)
    await db.commit()

    while steps < max_steps:
        steps += 1
        reply = await providers.tool_turn(messages, schemas(), only=provider)
        if reply is None:
            return {"ok": False, "text": "", "error": "no brain provider configured", "trace": trace}
        used_provider = reply.provider or used_provider
        usd += reply.usd
        await ops.spend_add(db, reply.provider or "chain", reply.model, reply.usd, kind="tools")
        text = reply.text or text
        trace.append({"step": steps, "provider": reply.provider, "text": reply.text,
                      "calls": [{"name": c["name"], "args": c["args"]} for c in reply.calls]})
        if not reply.calls:
            break

        results: list[dict[str, Any]] = []
        for call in reply.calls:
            spec = BY_NAME.get(call["name"])
            needs = bool(spec and spec["side_effect"])
            if needs and not approve:
                pending.append({"name": call["name"], "args": call["args"], "scope": spec["scope"]})
                continue
            out = await execute(db, call["name"], call["args"], session=session)
            await _record_call(db, run_id, steps, call["name"], call["args"], out, needs)
            results.append({"call": call, "out": out})
        if pending and not results:
            # Nothing may run without approval: hand the plan back to the owner.
            break
        messages.append({"role": "assistant", "content": reply.text,
                         "tool_calls": [r["call"] for r in results]})
        for r in results:
            messages.append({"role": "tool", "tool_call_id": r["call"]["id"], "name": r["call"]["name"],
                             "content": json.dumps(r["out"]["result"], default=str)[:MAX_RESULT],
                             "ok": r["out"]["ok"]})
        if pending:
            break

    ok = not pending
    await db.execute(
        "UPDATE tool_runs SET messages=?, steps=?, usd=?, ok=?, provider=? WHERE id=?",
        (json.dumps(messages[-12:], default=str)[:20000], steps, round(usd, 6),
         1 if ok else 0, used_provider, run_id),
    )
    await db.commit()
    await security.log(db, "assistant", "tools.run", "write",
                       {"steps": steps, "provider": used_provider, "approved": approve,
                        "pending": [p["name"] for p in pending]})
    return {
        "ok": ok, "text": text, "provider": used_provider, "steps": steps,
        "usd": round(usd, 6), "ms": int((time.time() - started) * 1000),
        "needs_approval": pending, "trace": trace,
        "tools": [{"name": t["name"], "side_effect": t["side_effect"]} for t in TOOLS],
    }


async def _record_call(db, run_id: int, step: int, name: str, args: dict[str, Any],
                       out: dict[str, Any], approved: bool) -> None:
    await db.execute(
        "INSERT INTO tool_calls(run_id, step, name, args, result, ok, ms, approved) VALUES (?,?,?,?,?,?,?,?)",
        (run_id, step, name, json.dumps(args, default=str)[:2000],
         json.dumps(out.get("result"), default=str)[:4000], 1 if out.get("ok") else 0,
         int(out.get("ms") or 0), 1 if approved else 0),
    )
    await db.commit()


async def runs(db, limit: int = 20) -> list[dict[str, Any]]:
    cur = await db.execute(
        "SELECT id, ts, session, question, steps, usd, ok, provider FROM tool_runs ORDER BY id DESC LIMIT ?",
        (max(1, min(limit, 100)),),
    )
    return [dict(r) for r in await cur.fetchall()]


async def run_detail(db, run_id: int) -> dict[str, Any]:
    cur = await db.execute("SELECT * FROM tool_runs WHERE id=?", (run_id,))
    row = await cur.fetchone()
    if not row:
        raise LookupError("no such run")
    cur = await db.execute("SELECT * FROM tool_calls WHERE run_id=? ORDER BY id", (run_id,))
    calls = []
    for r in await cur.fetchall():
        item = dict(r)
        for key in ("args", "result"):
            try:
                item[key] = json.loads(item[key])
            except Exception:
                pass
        calls.append(item)
    out = dict(row)
    try:
        out["messages"] = json.loads(out["messages"])
    except Exception:
        pass
    out["calls"] = calls
    return out
