"""ELLA realtime protocol, version 1.

Every frame on the socket is a JSON envelope:

    {"v": 1, "id": "<uuid>", "seq": <int|null>, "ts": <epoch seconds>,
     "type": "<type>", "session": "<session id>", "payload": {...}}

Client frames carry seq=null; the server assigns a strictly increasing seq per
session and stores the frame before broadcasting it, so a client can reconnect
with the last seq it saw and receive exactly what it missed.
"""
from __future__ import annotations

import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

PROTOCOL_VERSION = 1

# Client -> server
C_HELLO = "hello"
C_USER_MESSAGE = "user_message"
C_RESEARCH_START = "research.start"
C_RESEARCH_CANCEL = "research.cancel"
C_TOOL_PREFLIGHT = "tool.preflight"
C_TOOL_EXECUTE = "tool.execute"
C_TELEMETRY = "telemetry"
C_VIEW = "view"
C_HISTORY_LIST = "history.list"
C_HISTORY_OPEN = "history.open"
C_HISTORY_DELETE = "history.delete"
C_CANCEL = "cancel"
C_PING = "ping"
C_PONG = "pong"

# Server -> client
S_READY = "ready"
S_SPEECH = "assistant.speech"
S_BLOCKS = "hud.blocks"
S_RESEARCH_PROGRESS = "research.progress"
S_RESEARCH_DONE = "research.done"
S_TOOL_PREFLIGHT = "tool.preflight"
S_TOOL_RESULT = "tool.result"
S_HISTORY = "history.list"
S_HISTORY_REPORT = "history.report"
S_STATE = "state"
S_NOTICE = "notice"
S_ERROR = "error"
S_PONG = "pong"

# Frame types the client may send many times per second; when a connection's
# outbound queue is full these are dropped before anything else is.
DROPPABLE = {S_RESEARCH_PROGRESS, S_STATE}


class Envelope(BaseModel):
    v: int = PROTOCOL_VERSION
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    seq: int | None = None
    ts: float = Field(default_factory=time.time)
    type: str
    session: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class ClientFrame(BaseModel):
    v: int = PROTOCOL_VERSION
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    type: str
    ts: float = 0.0
    payload: dict[str, Any] = Field(default_factory=dict)


def make(kind: str, session: str, seq: int | None = None, **payload: Any) -> dict[str, Any]:
    env = Envelope(type=kind, session=session, seq=seq, payload=payload)
    return env.model_dump()


def err(session: str, code: str, message: str, **extra: Any) -> dict[str, Any]:
    return make(S_ERROR, session, code=code, message=message, **extra)


class ViewState(BaseModel):
    """What the HUD currently shows. Server-authoritative: the client renders
    this, it does not decide it."""
    mode: Literal["idle", "workspace"] = "idle"
    report_id: str | None = None
    notes_open: bool = False
    camera: bool = False
    camera_source: str = "default"
    screen: str = "primary"
    muted: bool = False
