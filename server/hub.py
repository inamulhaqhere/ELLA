"""Connection hub: bounded per-connection queues, replay on resume, limits.

Delivery guarantee is at-least-once per session, ordered by seq. The client
dedupes on frame id. A slow consumer loses telemetry first; if its queue is
still full of durable frames the socket is closed with 1013 and the client
reconnects and resumes from its last seq, so nothing durable is lost.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from .protocol import DROPPABLE

QUEUE_MAX = 256
MAX_CONNS_PER_SESSION = 4
MAX_CONNS_TOTAL = 64
HEARTBEAT_S = 15.0
CLIENT_TIMEOUT_S = 45.0


@dataclass
class Conn:
    id: str
    ws: Any
    session: str
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=QUEUE_MAX))
    last_pong: float = field(default_factory=time.time)
    sent: int = 0
    dropped: int = 0
    closed: bool = False

    def push(self, frame: dict[str, Any]) -> None:
        try:
            self.queue.put_nowait(frame)
            return
        except asyncio.QueueFull:
            pass
        if frame.get("type") in DROPPABLE:
            self._drop_oldest_droppable()
            try:
                self.queue.put_nowait(frame)
                self.dropped += 1
            except asyncio.QueueFull:
                self.dropped += 1
            return
        # Durable frame and the buffer is full: shed telemetry, then give up.
        if self._drop_oldest_droppable():
            try:
                self.queue.put_nowait(frame)
                return
            except asyncio.QueueFull:
                pass
        self.dropped += 1
        self.closed = True

    def _drop_oldest_droppable(self) -> bool:
        items = list(self.queue._queue)  # noqa: SLF001 - bounded, small
        for i, f in enumerate(items):
            if f.get("type") in DROPPABLE:
                del items[i]
                q = asyncio.Queue(maxsize=QUEUE_MAX)
                for x in items:
                    q.put_nowait(x)
                self.queue._queue = q._queue  # noqa: SLF001
                return True
        return False


class Hub:
    def __init__(self) -> None:
        self.conns: dict[str, Conn] = {}
        self._lock = asyncio.Lock()
        self.rejected = 0
        self.delivered = 0

    async def register(self, conn: Conn) -> str | None:
        """Returns a rejection reason, or None when the connection is admitted."""
        async with self._lock:
            if len(self.conns) >= MAX_CONNS_TOTAL:
                self.rejected += 1
                return "server at connection limit"
            same = [c for c in self.conns.values() if c.session == conn.session]
            if len(same) >= MAX_CONNS_PER_SESSION:
                # Evict the oldest socket of this session rather than refuse the
                # newest one: a reloading phone should win over a stale tab.
                same.sort(key=lambda c: c.last_pong)
                old = same[0]
                old.closed = True
                self.conns.pop(old.id, None)
            self.conns[conn.id] = conn
            return None

    def unregister(self, conn: Conn) -> None:
        self.conns.pop(conn.id, None)

    def publish(self, session: str, frame: dict[str, Any]) -> int:
        n = 0
        for c in list(self.conns.values()):
            if c.session != session or c.closed:
                continue
            c.push(frame)
            n += 1
        self.delivered += n
        return n

    def publish_all(self, frame: dict[str, Any]) -> None:
        for c in list(self.conns.values()):
            if not c.closed:
                c.push(frame)

    def stats(self) -> dict[str, Any]:
        return {
            "connections": len(self.conns),
            "sessions": len({c.session for c in self.conns.values()}),
            "rejected": self.rejected,
            "delivered": self.delivered,
            "dropped": sum(c.dropped for c in self.conns.values()),
        }


hub = Hub()
