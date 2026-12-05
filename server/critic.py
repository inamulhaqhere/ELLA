"""The critic pass: one cheap second look before a reply leaves the house.

Small model, short rubric, strict JSON. It scores faithfulness, tone and
usefulness, keeps a row per review so the score is measurable over time, and
only asks for a rewrite when the score is genuinely poor — a critic that
rewrites everything costs as much as the answer.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from . import budget, ops, providers, security

SCHEMA = """
CREATE TABLE IF NOT EXISTS critic (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  ts       REAL NOT NULL,
  question TEXT NOT NULL,
  answer   TEXT NOT NULL,
  score    REAL NOT NULL,
  issues   TEXT NOT NULL DEFAULT '[]',
  verdict  TEXT NOT NULL DEFAULT '',
  provider TEXT NOT NULL DEFAULT '',
  usd      REAL NOT NULL DEFAULT 0,
  revised  INTEGER NOT NULL DEFAULT 0
);
"""

RUBRIC = (
    "You are ELLA's critic. Judge the reply against the question.\n"
    "Score 0.0-1.0 on: does it answer what was asked; is anything invented; "
    "is the tone warm and direct; is it free of filler.\n"
    'Reply as JSON only: {"score": 0.0, "issues": ["..."], "verdict": "ok|thin|wrong", '
    '"fix": "one line of advice for the writer"}'
)

THRESHOLD = float(os.environ.get("ELLA_CRITIC_THRESHOLD", "0.45") or 0.45)


def enabled() -> bool:
    return os.environ.get("ELLA_CRITIC", "on").strip().lower() not in ("0", "off", "no", "false")


async def init(db) -> None:
    await db.executescript(SCHEMA)
    await db.commit()


def parse(text: str) -> dict[str, Any]:
    """Models wrap JSON in prose. Take the first object that parses."""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        raw = raw[raw.find("{"):] if "{" in raw else raw
    start = raw.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(raw)):
            if raw[i] == "{":
                depth += 1
            elif raw[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(raw[start:i + 1])
                        if isinstance(obj, dict) and "score" in obj:
                            return obj
                    except ValueError:
                        pass
                    break
        start = raw.find("{", start + 1)
    return {}


async def review(db, question: str, answer: str, *, provider: str | None = None,
                 force: bool = False) -> dict[str, Any]:
    """Score one reply. Never raises: a failed critic is a skipped critic."""
    if not force and (not enabled() or not providers.configured()):
        return {"skipped": not enabled() and "off" or "no provider", "score": None}
    gate = await budget.allow(db, "critic")
    if not gate["ok"]:
        return {"skipped": gate["reason"], "score": None}

    msgs = [
        {"role": "system", "content": RUBRIC},
        {"role": "user", "content": f"QUESTION:\n{question[:1500]}\n\nREPLY:\n{answer[:3000]}"},
    ]
    reply = await providers.chat(msgs, temperature=0.0, max_tokens=220, json_mode=True, only=provider)
    if reply is None or not reply.text:
        return {"skipped": "critic provider failed", "score": None}
    parsed = parse(reply.text)
    if "score" not in parsed:
        return {"skipped": "unparsable critic reply", "score": None}
    try:
        score = max(0.0, min(1.0, float(parsed.get("score"))))
    except (TypeError, ValueError):
        return {"skipped": "score not a number", "score": None}
    issues = [str(i)[:200] for i in (parsed.get("issues") or [])][:5]
    verdict = str(parsed.get("verdict") or "")[:20]
    await db.execute(
        "INSERT INTO critic(ts, question, answer, score, issues, verdict, provider, usd) VALUES (?,?,?,?,?,?,?,?)",
        (time.time(), question[:2000], answer[:4000], score, json.dumps(issues), verdict,
         reply.provider, reply.usd),
    )
    await db.commit()
    await ops.spend_add(db, reply.provider, reply.model, reply.usd, kind="critic")
    await security.log(db, "critic", "review", "read",
                       {"score": score, "verdict": verdict, "provider": reply.provider})
    return {"score": round(score, 3), "issues": issues, "verdict": verdict,
            "fix": str(parsed.get("fix") or "")[:200], "provider": reply.provider,
            "usd": round(reply.usd, 6), "poor": score < THRESHOLD}


async def stats(db, limit: int = 200) -> dict[str, Any]:
    cur = await db.execute("SELECT score, verdict, provider, ts FROM critic ORDER BY id DESC LIMIT ?", (limit,))
    rows = [dict(r) for r in await cur.fetchall()]
    if not rows:
        return {"reviews": 0, "avg": None, "poor": 0, "by_verdict": {}}
    by_verdict: dict[str, int] = {}
    for r in rows:
        by_verdict[r["verdict"] or "?"] = by_verdict.get(r["verdict"] or "?", 0) + 1
    return {
        "reviews": len(rows),
        "avg": round(sum(r["score"] for r in rows) / len(rows), 3),
        "poor": sum(1 for r in rows if r["score"] < THRESHOLD),
        "by_verdict": by_verdict,
        "threshold": THRESHOLD,
    }
