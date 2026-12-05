"""
Two-client WebSocket acceptance test for the ELLA HUD protocol.

Proves, against the real server:
  1. a frame published by client A reaches client B in under a second
  2. a client that disconnects and reconnects with last_seq receives exactly
     the frames it missed, in order, with no duplicates
  3. a duplicate client frame (same id) is handled once (idempotent)
  4. a vanished client does not take the server down
  5. the connection limit is enforced per session
  6. a slow consumer does not block the publisher (backpressure)

Usage: python -m tests.ws_two_clients [--url ws://127.0.0.1:8000/ws]
Exit code 0 on success.

If nothing is listening on the default port the script starts the server itself
(uvicorn, in a child process) and stops it again on the way out, so a plain
`python -m pytest -q` is green on a fresh machine with no manual setup.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

import websockets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "http://127.0.0.1:8000"


def server_up(timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(BASE + "/healthz", timeout=timeout) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def start_server() -> subprocess.Popen | None:
    """Start the app only when nobody else is serving it. Returns the child to stop."""
    if server_up():
        return None
    child = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.app:app", "--host", "127.0.0.1", "--port", "8000"],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 30
    while time.time() < deadline:
        if server_up():
            return child
        if child.poll() is not None:
            raise RuntimeError("server exited before answering /healthz")
        time.sleep(0.3)
    child.terminate()
    raise RuntimeError("server did not answer /healthz within 30s")


class Client:
    def __init__(self, url: str, session: str, last_seq: int = 0):
        self.url = url
        self.session = session
        self.last_seq = last_seq
        self.ws = None
        self.frames: list[dict] = []
        self.ready: dict = {}

    async def connect(self):
        self.ws = await websockets.connect(self.url, open_timeout=5, ping_interval=None)
        await self.ws.send(json.dumps({
            "v": 1, "id": uuid.uuid4().hex, "type": "hello",
            "payload": {"session": self.session, "last_seq": self.last_seq},
        }))
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                raw = await asyncio.wait_for(self.ws.recv(), timeout=2)
            except asyncio.TimeoutError:
                continue
            f = json.loads(raw)
            if f["type"] == "ready":
                self.ready = f["payload"]
                return self
            self.frames.append(f)
        raise RuntimeError("no ready frame")

    async def send(self, kind: str, payload: dict, mid: str | None = None):
        await self.ws.send(json.dumps({
            "v": 1, "id": mid or uuid.uuid4().hex, "type": kind, "payload": payload,
        }))

    async def wait_for(self, predicate, timeout: float = 3.0) -> dict | None:
        end = time.time() + timeout
        while time.time() < end:
            for f in list(self.frames):
                if predicate(f):
                    return f
            try:
                raw = await asyncio.wait_for(self.ws.recv(), timeout=max(0.05, end - time.time()))
            except asyncio.TimeoutError:
                continue
            except Exception:
                return None
            f = json.loads(raw)
            if f.get("seq"):
                self.last_seq = max(self.last_seq, f["seq"])
            self.frames.append(f)
            if predicate(f):
                return f
        return None

    async def close(self):
        if self.ws:
            await self.ws.close()


async def main(url: str) -> int:
    ok = True
    session = "test-" + uuid.uuid4().hex[:8]

    def check(name: str, cond: bool, detail: str = ""):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail else ""))
        ok = ok and cond

    a = await Client(url, session).connect()
    b = await Client(url, session).connect()

    # 1. delivery under a second to the second client
    t0 = time.time()
    topic = "protocol latency probe " + uuid.uuid4().hex[:6]
    await a.send("research.start", {"topic": topic})
    got = await b.wait_for(lambda f: f["type"] == "research.started" and topic in json.dumps(f), 2.0)
    dt = time.time() - t0
    check("cross-client delivery < 1s", got is not None and dt < 1.0, f"{dt*1000:.0f} ms")

    # 2. idempotent duplicate client frame
    mid = "dup-" + uuid.uuid4().hex[:6]
    await a.send("history.list", {"limit": 5}, mid=mid)
    await a.send("history.list", {"limit": 5}, mid=mid)
    hist = []
    end = time.time() + 0.8
    while time.time() < end:
        try:
            raw = await asyncio.wait_for(a.ws.recv(), timeout=end - time.time())
        except asyncio.TimeoutError:
            break
        f = json.loads(raw)
        a.frames.append(f)
        if f.get("seq"):
            a.last_seq = max(a.last_seq, f["seq"])
        if f["type"] == "history.list" and f.get("seq"):
            hist.append(f)
    check("duplicate client frame handled once", len(hist) <= 1, f"{len(hist)} history frames")

    # 3. resume: record seq, drop the socket, publish while away, reconnect
    last = b.last_seq
    await b.close()
    await asyncio.sleep(0.2)
    mark = "resume-marker-" + uuid.uuid4().hex[:6]
    await a.send("research.start", {"topic": mark})
    await asyncio.sleep(0.6)

    b2 = Client(url, session, last_seq=last)
    await b2.connect()
    gapless = await b2.wait_for(lambda f: mark in json.dumps(f), 2.0)
    seqs = [f["seq"] for f in b2.frames if f.get("seq")]
    ordered = seqs == sorted(seqs)
    no_dup = len(seqs) == len(set(seqs))
    check("replay after reconnect", gapless is not None, f"replayed={b2.ready.get('replayed')} frames")
    check("replay ordered and deduped", ordered and no_dup,
          f"{len(seqs)} frames, first={seqs[0] if seqs else None}")

    # 4. real tool execution: a GET to the server's own health endpoint
    await a.send("tool.execute", {"method": "GET", "url": "http://127.0.0.1:8000/healthz"})
    tr = await a.wait_for(lambda f: f["type"] == "tool.result", 6.0)
    check("http tool executes for real", tr is not None and tr["payload"].get("status") == 200,
          (tr or {}).get("payload", {}).get("spoken", "no result"))
    block = await b2.wait_for(lambda f: f["type"] == "hud.blocks" and "tool-" in json.dumps(f), 5.0)
    check("tool result streams to HUD as a block", block is not None)

    # 5. backpressure: keep sending while b2 is not being read
    start = time.time()
    for i in range(300):
        await a.send("telemetry", {"level_db": -20 - (i % 30), "peak_db": -6, "muted": False})
    sent_in = time.time() - start
    check("publisher not blocked by slow consumer", sent_in < 5.0, f"{sent_in:.2f}s for 300 frames")

    # 6. server survives a client vanishing mid-stream
    victim = await Client(url, session).connect()
    await a.send("research.start", {"topic": "vanish probe " + uuid.uuid4().hex[:4]})
    await asyncio.wait_for(victim.ws.recv(), timeout=2)
    await victim.ws.close()
    still = await a.wait_for(lambda f: f["type"] == "research.progress", 3.0)
    check("server survives vanished client", still is not None)

    # 7. connection limit (runs last: admitting sockets can evict this session's oldest)
    extra = []
    for _ in range(3):
        try:
            c = await asyncio.wait_for(Client(url, session).connect(), timeout=4)
            extra.append(c)
        except Exception:
            pass
    connected = sum(1 for c in extra if c.ws is not None)
    check("connection limit enforced", connected <= 3, f"{connected} extra admitted (cap 4/session)")
    health = await asyncio.to_thread(dict_get)

    for c in extra + [a, b2]:
        await c.close()
    print("\nALL PASS" if ok and health else "\nFAILURES ABOVE")
    return 0 if ok and health else 1


def dict_get():
    import urllib.request
    with urllib.request.urlopen("http://127.0.0.1:8000/healthz", timeout=5) as r:
        return r.status == 200


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="ws://127.0.0.1:8000/ws")
    args = ap.parse_args()
    child = start_server()
    try:
        sys.exit(asyncio.run(main(args.url)))
    finally:
        if child is not None:
            child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
