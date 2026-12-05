"""Evaluation set for ELLA's helpers.

A golden set of tasks runs through the real `agents.run` loop against a local
OpenAI-compatible stub (this file is the only place a scripted model reply is
allowed). It measures, per case: the tool the helper actually called, whether
the final answer contains the expected fact, the number of steps, latency and
cost. Prints a table and a summary line, exits non-zero if a case fails.

    .venv/bin/python tests/agents_eval.py

The stub speaks the same wire shape as OpenAI, so the code under test is the
production path (`providers._call_openai` → `agents.run` → `fetch`/`library`),
not a mock of it.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PAGE = b"<html><head><title>Status</title></head><body>Reactor is at 62 percent. Coolant nominal.</body></html>"

# Each request pops the next planned reply. `plans` is reset per case.
PLANS: list[dict] = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # keep the eval output clean
        return

    def do_GET(self):
        body = PAGE if self.path.startswith("/page") else b"nope"
        self.send_response(200 if self.path.startswith("/page") else 404)
        self.send_header("content-type", "text/html")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("content-length", 0))
        self.rfile.read(n)
        plan = PLANS.pop(0) if PLANS else {"final": "no plan left"}
        payload = json.dumps({
            "choices": [{"message": {"content": json.dumps(plan)}}],
            "usage": {"prompt_tokens": 60, "completion_tokens": 25},
        }).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def serve(port: int = 0) -> HTTPServer:
    srv = HTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# ── golden set ──────────────────────────────────────────────
# expected_tool: the tool the helper must reach for, or None when it should
# answer straight away. expect: a substring the final answer must contain.
CASES = [
    {
        "name": "reads a page before answering",
        "agent": "researcher",
        "task": "What is the reactor at?",
        "plans": [
            {"thought": "read the status page", "tool": "fetch",
             "args": {"url": "http://127.0.0.1:8911/page"}},
            {"thought": "have the number", "final": "Reactor at 62 percent, coolant nominal."},
        ],
        "expected_tool": "fetch",
        "expect": "62",
    },
    {
        "name": "answers without a tool when it can",
        "agent": "analyst",
        "task": "Is 62 percent good?",
        "plans": [{"thought": "known", "final": "62 percent is within range; watch the trend."}],
        "expected_tool": None,
        "expect": "62",
    },
    {
        "name": "saves a finding to the library",
        "agent": "analyst",
        "task": "Remember the reactor figure",
        "plans": [
            {"thought": "store it", "tool": "remember",
             "args": {"topic": "reactor", "summary": "Reactor at 62 percent today."}},
            {"thought": "stored", "final": "Saved: reactor 62 percent."},
        ],
        "expected_tool": "remember",
        "expect": "Saved",
    },
    {
        "name": "refuses a tool it was not given",
        "agent": "writer",
        "task": "Read the page and send the number",
        "plans": [
            {"thought": "try a tool I do not have", "tool": "fetch",
             "args": {"url": "http://127.0.0.1:8911/page"}},
            {"thought": "correct", "final": "I cannot read pages as the writer; ask the researcher."},
        ],
        "expected_tool": None,
        "expect": "writer",
        "denied": "fetch",
    },
    {
        "name": "library search finds a saved note",
        "agent": "researcher",
        "task": "What do we know about the reactor?",
        "plans": [
            {"thought": "check the library", "tool": "library", "args": {"query": "reactor"}},
            {"thought": "found it", "final": "Library says reactor 62 percent."},
        ],
        "expected_tool": "library",
        "expect": "62",
    },
]


async def main() -> int:
    from server import agents
    from server.store import Store

    srv = serve()
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    os.environ["ELLA_CUSTOM_LLM_URL"] = f"{base}/v1"
    os.environ.pop("ELLA_LLM_PROVIDER", None)
    os.environ.pop("ELLA_LLM_URL", None)

    db = "/tmp/ella-eval.db"
    if os.path.exists(db):
        os.remove(db)
    store = Store(db)
    await store.open()

    passed = 0
    total_usd = 0.0
    total_ms = 0
    rows: list[str] = []
    try:
        for case in CASES:
            PLANS[:] = json.loads(json.dumps(case["plans"]).replace("8911", str(port)))
            t0 = time.perf_counter()
            out = await agents.run(case["agent"], case["task"], store)
            ms = int((time.perf_counter() - t0) * 1000)
            tools = [s.get("tool") for s in out.get("trace", []) if s.get("tool")]
            final = out.get("final", "")
            ok = (
                out.get("status") == "done"
                and case["expect"].lower() in final.lower()
                and (tools[0] if tools else None) == case["expected_tool"]
            )
            if case.get("denied"):
                ok = ok and not any(t == case["denied"] for t in tools) or all(
                    s.get("error") for s in out.get("trace", []) if s.get("tool") == case["denied"]
                )
            passed += bool(ok)
            total_usd += out.get("usd", 0.0)
            total_ms += ms
            rows.append(
                f"{'PASS' if ok else 'FAIL'}  {case['name']:<38} "
                f"agent={case['agent']:<10} tools={tools or ['-']} steps={out.get('steps')} "
                f"{ms:>4}ms  usd=${out.get('usd', 0.0):.6f}"
            )
    finally:
        await store.close()
        srv.shutdown()

    print("\n".join(rows))
    n = len(CASES)
    print(
        f"\naccuracy {passed}/{n} = {passed / n:.0%}  ·  latency avg {total_ms // n} ms  "
        f"·  cost total ${total_usd:.6f}  ·  traces stored: {n}"
    )
    print("ALL PASS" if passed == n else f"{n - passed} CASE(S) FAILED")
    return 0 if passed == n else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
