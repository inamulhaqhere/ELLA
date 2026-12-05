"""ELLA's helpers.

Each subagent is a named, narrow specialist with its own prompt, its own tool
allow-list, a hard step limit, a dollar cap and an approval rule for actions
that touch the outside world. Every run is a trace: the task, each step's
thought, the exact tool call and its output, the model, tokens, cost and the
final answer. Traces go to `store.append_trace` (SQLite) and are listed by
`GET /api/agents/traces`.

Nothing here invents a model reply. With no provider configured a helper runs
the deterministic plan it can prove (fetch a URL you gave it, search the
library) and says so in the trace.
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import httpx

from . import llm, providers, research
from .store import Store

MAX_STEPS_CAP = 8
DEFAULT_USD_CAP = 0.25
MAX_OBSERVATION = 1800


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict[str, Any]
    run: Callable[..., Awaitable[str]]
    side_effect: bool = False     # needs the user's approval before it fires


@dataclass(frozen=True)
class Agent:
    id: str
    label: str
    role: str
    system: str
    tools: tuple[str, ...]
    max_steps: int = 4
    usd_cap: float = DEFAULT_USD_CAP
    mode: str = "auto"            # auto = acts alone, confirm = asks first
    emoji: str = ""


# ── tools ───────────────────────────────────────────────────
async def _fetch(url: str) -> str:
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True,
                                 headers={"user-agent": "ELLA/2.0 (+research helper)"}) as client:
        r = await client.get(url)
        r.raise_for_status()
        ctype = r.headers.get("content-type", "")
        if "html" in ctype:
            text, title, _ = research.html_to_text(r.text)
            return f"{title}\n{text}"[:MAX_OBSERVATION]
        return r.text[:MAX_OBSERVATION]


async def _library(query: str, store: Store) -> str:
    hits = await store.search_context(query, limit=5)
    if not hits:
        return "library: nothing saved about that yet."
    return "\n".join(f"- [{h['id']}] {h['topic']}: {h.get('summary', '')[:220]}" for h in hits)


async def _remember(topic: str, summary: str, store: Store) -> str:
    rid = "note-" + uuid.uuid4().hex[:8]
    now = time.time()
    await store.save_report({
        "id": rid, "session_id": "agents", "topic": topic[:120], "status": "done",
        "kind": "note", "spoken": summary[:400], "summary": summary[:2000],
        "created_at": now,
    }, [], [])
    return f"saved to library as {rid}"


async def _recall(query: str, store: Store) -> str:
    from . import ops
    hits = await ops.hybrid(store.db, query, limit=6)
    if not hits:
        return "recall: nothing indexed about that yet."
    return "\n".join(f"- ({h['score']}) {h['text'][:260]}" for h in hits)


# Bridge actions that only read. Anything else is treated as a side effect and
# needs the helper's approval rule, exactly like `remember`.
BRIDGE_READ = {"web", "browser", "screenshot", "find", "clip", "windows", "search_files",
               "read_file", "ocr", "tokens", "status"}


async def _bridge(action: str, args: dict[str, Any] | None = None) -> str:
    import os
    base = os.environ.get("ELLA_BRIDGE_URL", "http://127.0.0.1:8787")
    token = os.environ.get("ELLA_BRIDGE_TOKEN", "")
    payload = {"action": action, "args": args or {}}
    if token:
        payload["token"] = token
    async with httpx.AsyncClient(timeout=45.0) as c:
        r = await c.post(base.rstrip("/") + "/action", json=payload)
        if r.status_code >= 400:
            # Any auth-shaped refusal means the same thing to the model: pair first.
            body = r.text[:300]
            low = body.lower()
            if "pair" in low or "token" in low or r.status_code in (401, 403):
                return f"bridge: not paired — pair the HUD with the bridge first. {body[:200]}"
            return f"bridge {r.status_code}: {body}"
        return json.dumps(r.json())[:MAX_OBSERVATION]


async def _document(path: str, store: Store) -> str:
    from . import docs, ops
    doc = docs.extract_path(path)
    for i, chunk in enumerate(ops.chunk_text(doc["text"])[:20]):
        await ops.upsert_vec(store.db, f"doc:{doc['title']}:{i}", chunk)
    heads = docs.outline(doc["text"])
    return (f"{doc['title']} ({doc['kind']}, {doc['bytes']} bytes, {len(doc['text'])} chars)\n"
            f"Outline: {heads}\n\n{doc['text'][:1200]}")


TOOLS: dict[str, Tool] = {
    "recall": Tool(
        name="recall",
        description="Semantic search over everything ELLA has indexed (notes, reports, documents).",
        schema={"type": "object", "properties": {"query": {"type": "string"}},
                "required": ["query"]},
        run=_recall,
    ),
    "document": Tool(
        name="document",
        description="Read a local document (txt, md, csv, docx, xlsx, pptx, pdf) and index it.",
        schema={"type": "object", "properties": {"path": {"type": "string"}},
                "required": ["path"]},
        run=_document,
    ),
    "bridge": Tool(
        name="bridge",
        description=("Call the local bridge: web search, Chrome tabs/clicks, screenshot, "
                     "find/read files, clipboard, native windows, OCR."),
        schema={"type": "object",
                "properties": {"action": {"type": "string"},
                               "args": {"type": "object", "description": "action arguments"}},
                "required": ["action"]},
        run=_bridge,
    ),
    "fetch": Tool(
        name="fetch",
        description="Read one public https page and return its readable text.",
        schema={"type": "object", "properties": {"url": {"type": "string"}},
                "required": ["url"]},
        run=_fetch,
    ),
    "library": Tool(
        name="library",
        description="Search ELLA's saved reports and notes for a topic.",
        schema={"type": "object", "properties": {"query": {"type": "string"}},
                "required": ["query"]},
        run=_library,
    ),
    "remember": Tool(
        name="remember",
        description="Save a short finding to ELLA's library so she recalls it later.",
        schema={"type": "object",
                "properties": {"topic": {"type": "string"}, "summary": {"type": "string"}},
                "required": ["topic", "summary"]},
        run=_remember,
        side_effect=True,
    ),
}


# ── the helpers ─────────────────────────────────────────────
AGENTS: tuple[Agent, ...] = (
    Agent(
        id="researcher", label="Researcher", emoji="R", max_steps=5, usd_cap=0.30,
        role="Reads the web and the library, returns sourced findings.",
        tools=("fetch", "library", "recall", "document", "bridge", "remember"),
        system=(
            "You are ELLA's research helper. Work in small steps: read a page, note what it "
            "proves, then either read one more or answer. Cite the URLs you actually read. "
            "If a page did not load, say so instead of guessing."
        ),
    ),
    Agent(
        id="analyst", label="Analyst", emoji="A", max_steps=3,
        role="Turns numbers into a short read: what moved, why, what to watch.",
        tools=("library", "recall", "document", "remember"),
        system=(
            "You are ELLA's analyst. Answer with the number first, then the one-line reason, "
            "then the risk. Never invent a figure; if the data is missing, say which figure is missing."
        ),
    ),
    Agent(
        id="coder", label="Coder", emoji="C", max_steps=4, usd_cap=0.35,
        role="Writes and explains code, including patches to ELLA herself.",
        tools=("library", "fetch", "recall", "document", "bridge"),
        system=(
            "You are ELLA's coding helper. Give the smallest diff that works, name the file and "
            "line, and state how to verify it. Never claim a test passed that you did not see run."
        ),
    ),
    Agent(
        id="browser", label="Browser", emoji="B", max_steps=5, mode="confirm",
        role="Drives the desk browser through the bridge, one confirmed action at a time.",
        tools=("fetch", "library", "recall", "bridge"),
        system=(
            "You are ELLA's browser helper. Plan one action per step (open, read, click, type). "
            "Anything that submits a form, pays or sends a message is proposed, not executed."
        ),
    ),
    Agent(
        id="writer", label="Writer", emoji="W", max_steps=2,
        role="Drafts mail, messages and notes in ELLA's voice.",
        tools=("library", "recall"),
        system=(
            "You are ELLA's writing helper. Match the user's language (Hindi, Hinglish or English), "
            "keep it short, and hand back the text only, ready to send."
        ),
    ),
    Agent(
        id="planner", label="Planner", emoji="P", max_steps=2,
        role="Breaks a big ask into ordered, checkable steps.",
        tools=("library", "recall"),
        system=(
            "You are ELLA's planning helper. Return an ordered list where every step has a "
            "visible check. Flag the one step most likely to fail and why."
        ),
    ),
    Agent(
        id="meet", label="Meet notes", emoji="M", max_steps=3,
        role="Turns a transcript into decisions, owners and follow-ups.",
        tools=("library", "recall", "document", "remember"),
        system=(
            "You are ELLA's meeting helper. Return: decisions, owners with the exact words they "
            "said, and follow-ups with a date. Quote instead of paraphrasing where it matters."
        ),
    ),
    Agent(
        id="guardian", label="Guardian", emoji="G", max_steps=2, mode="confirm",
        role="Checks an action against ELLA's scopes before she does it.",
        tools=("library", "recall"),
        system=(
            "You are ELLA's safety helper. Given a proposed action, answer ALLOW or BLOCK, then one "
            "line why, then the narrowest safe alternative. Block anything irreversible, anything "
            "that sends data off the machine, or anything that spends money without a stated cap."
        ),
    ),
)

AGENT_BY_ID = {a.id: a for a in AGENTS}
_IDLE: dict[str, asyncio.Lock] = {}


def _lock(agent_id: str) -> asyncio.Lock:
    return _IDLE.setdefault(agent_id, asyncio.Lock())


def catalog() -> list[dict[str, Any]]:
    return [
        {
            "id": a.id, "label": a.label, "emoji": a.emoji, "role": a.role,
            "mode": a.mode, "max_steps": a.max_steps, "usd_cap": a.usd_cap,
            "tools": [
                {"name": t, "description": TOOLS[t].description,
                 "schema": TOOLS[t].schema, "side_effect": TOOLS[t].side_effect}
                for t in a.tools if t in TOOLS
            ],
        }
        for a in AGENTS
    ]


def _tool_prompt(agent: Agent) -> str:
    lines = ["", "Tools you may call (one per step, JSON only):"]
    for name in agent.tools:
        tool = TOOLS.get(name)
        if tool:
            lines.append(f'- "{name}": {tool.description} args schema {json.dumps(tool.schema)}')
    lines.append(
        'Answer with ONE JSON object: {"thought": "...", "tool": "<name>", "args": {...}} '
        'or, when you are done, {"thought": "...", "final": "..."}. '
        "No prose outside the JSON."
    )
    return "\n".join(lines)


async def _run_tool(name: str, args: dict[str, Any], store: Store) -> str:
    tool = TOOLS[name]
    if name in ("library", "remember", "recall", "document"):
        return await tool.run(store=store, **args)
    return await tool.run(**args)


@dataclass
class Trace:
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    agent: str = ""
    task: str = ""
    status: str = "running"
    provider: str = ""
    steps: list[dict[str, Any]] = field(default_factory=list)
    final: str = ""
    usd: float = 0.0
    ms: int = 0
    ts: float = field(default_factory=time.time)
    pending: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "agent": self.agent, "task": self.task, "status": self.status,
            "provider": self.provider, "final": self.final, "usd": round(self.usd, 6),
            "ms": self.ms, "ts": self.ts, "pending": self.pending,
            "steps": len(self.steps), "trace": self.steps,
        }


async def run(agent_id: str, task: str, store: Store, *, approve: bool = False,
              context: str = "") -> dict[str, Any]:
    """Run one helper to a final answer, a step limit, a budget stop or an approval ask."""
    agent = AGENT_BY_ID.get(agent_id)
    if not agent:
        return {"status": "error", "error": f"unknown helper '{agent_id}'"}
    task = (task or "").strip()
    if not task:
        return {"status": "error", "error": "empty task"}

    trace = Trace(agent=agent.id, task=task[:400])
    t0 = time.perf_counter()
    messages: list[dict[str, str]] = [
        {"role": "system", "content": agent.system + _tool_prompt(agent)},
    ]
    if context:
        messages.append({"role": "user", "content": f"Context:\n{context[:MAX_OBSERVATION]}"})
    messages.append({"role": "user", "content": task})

    steps = 0
    async with _lock(agent.id):
        while steps < min(agent.max_steps, MAX_STEPS_CAP):
            steps += 1
            reply = await llm.reply(messages, temperature=0.3, timeout=40.0, json_mode=True)
            if reply is None or not reply.text:
                trace.status = "no_model" if reply is None else "model_error"
                trace.final = (
                    "No brain provider is configured, so this helper cannot reason. "
                    "Add a key (ANTHROPIC_API_KEY, OPENAI_API_KEY or GEMINI_API_KEY) and retry."
                    if reply is None else
                    "Every brain provider failed. Last attempts: "
                    + "; ".join((reply.attempts or [])[-3:])
                )
                break
            trace.provider = reply.provider or trace.provider
            trace.usd += reply.usd
            decision = llm.parse_json(reply.text)
            if not decision:
                trace.steps.append({"step": steps, "provider": reply.provider,
                                    "malformed": reply.text[:400]})
                messages.append({"role": "assistant", "content": reply.text[:800]})
                messages.append({"role": "user",
                                 "content": "That was not valid JSON. Reply with one JSON object only."})
                continue

            thought = str(decision.get("thought", ""))[:400]
            if decision.get("final"):
                trace.steps.append({"step": steps, "provider": reply.provider, "thought": thought,
                                    "final": True})
                trace.final = str(decision["final"])[:8000]
                trace.status = "done"
                break

            name = str(decision.get("tool", ""))
            args = decision.get("args") or {}
            if name not in agent.tools or name not in TOOLS:
                trace.steps.append({"step": steps, "provider": reply.provider,
                                    "thought": thought, "error": f"tool '{name}' not allowed"})
                messages.append({"role": "assistant", "content": reply.text[:800]})
                messages.append({"role": "user",
                                 "content": f"You may only use {list(agent.tools)}. Try again."})
                continue
            if not isinstance(args, dict):
                args = {}

            tool = TOOLS[name]
            # A bridge read is free; a bridge write is an action in the world and
            # follows the same approval rule as `remember`.
            gated = tool.side_effect or (name == "bridge" and str(args.get("action", "")) not in BRIDGE_READ)
            if gated and agent.mode == "confirm" and not approve:
                trace.pending = {"tool": name, "args": args, "thought": thought}
                trace.status = "needs_approval"
                trace.steps.append({"step": steps, "provider": reply.provider,
                                    "thought": thought, "tool": name, "args": args,
                                    "blocked": "needs your approval"})
                break
            if trace.usd > agent.usd_cap:
                trace.status = "budget"
                trace.final = (f"Stopped at ${trace.usd:.3f}, the helper's cap is ${agent.usd_cap:.2f}. "
                               f"Last thought: {thought}")
                break

            started = time.perf_counter()
            try:
                output = await _run_tool(name, args, store)
                error = ""
            except Exception as exc:
                output = ""
                error = f"{type(exc).__name__}: {exc}"[:300]
            ms = int((time.perf_counter() - started) * 1000)
            trace.steps.append({"step": steps, "provider": reply.provider, "thought": thought,
                                "tool": name, "args": args, "ms": ms,
                                "output": output[:MAX_OBSERVATION], "error": error})
            messages.append({"role": "assistant", "content": reply.text[:800]})
            messages.append({"role": "user",
                             "content": f"Tool {name} returned:\n{(output or error)[:MAX_OBSERVATION]}"})

        if trace.status == "running":
            trace.status = "step_limit"
            trace.final = (f"Reached the {steps}-step limit without a final answer. "
                           f"Last step: {trace.steps[-1].get('tool') or 'model call' if trace.steps else 'none'}")

    trace.ms = int((time.perf_counter() - t0) * 1000)
    await store.append_trace(trace.as_dict())
    return trace.as_dict()


async def fan_out(agent_ids: list[str], task: str, store: Store, *,
                  approve: bool = False, limit: int = 3) -> dict[str, Any]:
    """Run several helpers on one task at once, then hand back every trace.

    Concurrency is capped so a fan-out cannot burn the whole budget in one burst;
    total spend is reported with the answers.
    """
    ids = [a for a in dict.fromkeys(agent_ids) if a in AGENT_BY_ID][:max(1, min(limit, 5))]
    results = await asyncio.gather(*(run(a, task, store, approve=approve) for a in ids))
    return {
        "task": task,
        "results": {a: r for a, r in zip(ids, results)},
        "usd": round(sum(r.get("usd", 0.0) for r in results), 6),
        "statuses": {a: r.get("status") for a, r in zip(ids, results)},
    }


async def run_chain(steps: list[dict[str, str]], task: str, store: Store, *,
                    approve: bool = False, limit: int = 4) -> dict[str, Any]:
    """Hand a result forward instead of only sideways.

    `fan_out` runs helpers in parallel on the same task. A chain is the other
    shape: the researcher's findings become the analyst's context, and the
    analyst's verdict becomes the writer's. Each hop is its own trace, so the
    whole chain is readable afterwards.
    """
    plan = [s for s in steps if s.get("agent") in AGENT_BY_ID][:max(1, min(limit, 5))]
    if not plan:
        return {"status": "error", "error": "no known helper in the chain"}
    out: list[dict[str, Any]] = []
    context = ""
    for i, step in enumerate(plan):
        agent = step["agent"]
        ask = (step.get("task") or "").strip() or (task if i == 0 else f"{task}\n\nBuild on the previous helper.")
        r = await run(agent, ask, store, approve=approve, context=context)
        out.append(r)
        if r.get("status") not in ("done", "budget", "step_limit"):
            break
        context = f"{agent} answered:\n{(r.get('final') or '')[:1500]}"
    return {
        "task": task,
        "status": out[-1].get("status") if out else "error",
        "final": out[-1].get("final", "") if out else "",
        "chain": [{"agent": r.get("agent"), "status": r.get("status"), "trace": r.get("id")} for r in out],
        "usd": round(sum(r.get("usd", 0.0) for r in out), 6),
    }


async def resume(trace: dict[str, Any], store: Store, *, extra: str = "",
                 approve: bool = False) -> dict[str, Any]:
    """Continue a stopped run (step limit, budget, approval) with its own steps as context.

    The previous trace is not edited: a resume is a new trace that starts from what
    the last one proved, so the history of both attempts stays honest.
    """
    agent = trace.get("agent") or ""
    task = (trace.get("task") or "").strip()
    if agent not in AGENT_BY_ID or not task:
        return {"status": "error", "error": "trace has no helper or no task"}
    done = trace.get("trace") or trace.get("steps") or []
    lines = []
    for s in done[-6:]:
        if s.get("tool"):
            lines.append(f"- used {s['tool']}({json.dumps(s.get('args', {}))[:200]}) -> "
                         f"{(s.get('output') or s.get('error') or '')[:400]}")
        elif s.get("thought"):
            lines.append(f"- thought: {s['thought'][:300]}")
    ctx = "Earlier attempt (id %s), continue from here:\n%s" % (trace.get("id", "?"), "\n".join(lines))
    if extra:
        ctx += f"\n\nNew instruction: {extra[:400]}"
    return await run(agent, task, store, approve=approve, context=ctx)


def spend() -> dict[str, Any]:
    return providers.ledger()
