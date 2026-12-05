"""Connectors: the outside accounts ELLA is allowed to reach.

Each connector declares the env var that holds its credential, the actions it
supports and whether an action changes something at the far end. `test()` makes
one small real request so the HUD can show "connected" only when the credential
actually works — it never reports a key as good because a variable is set.

Add a connector without touching this file by exporting
ELLA_CONNECTOR_URL (any endpoint that accepts a JSON POST) or
ELLA_CONNECTOR_MCP (an MCP server command, listed for the operator).

Env
  ANTHROPIC_API_KEY      Claude          actions: models, chat
  OPENAI_API_KEY         ChatGPT         actions: models, chat
  GEMINI_API_KEY         Gemini          actions: models, chat
  GOOGLE_OAUTH_TOKEN     Google Meet     actions: create_meet (Calendar API)
  ELLA_CONNECTOR_URL     Custom webhook  actions: post
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import httpx

TIMEOUT = 20.0


@dataclass(frozen=True)
class Connector:
    id: str
    label: str
    kind: str
    env: str
    actions: tuple[str, ...]
    docs: str
    writes: tuple[str, ...] = ()

    def token(self) -> str:
        return os.environ.get(self.env, "").strip()

    def configured(self) -> bool:
        if self.id == "custom":
            return bool(os.environ.get("ELLA_CONNECTOR_URL"))
        return bool(self.token())


CONNECTORS: tuple[Connector, ...] = (
    Connector("claude", "Claude", "anthropic", "ANTHROPIC_API_KEY", ("models", "chat"),
              "https://docs.anthropic.com/en/api", ()),
    Connector("chatgpt", "ChatGPT", "openai", "OPENAI_API_KEY", ("models", "chat"),
              "https://platform.openai.com/docs/api-reference", ()),
    Connector("gemini", "Gemini", "google", "GEMINI_API_KEY", ("models", "chat"),
              "https://ai.google.dev/api", ()),
    Connector("meet", "Google Meet", "google-oauth", "GOOGLE_OAUTH_TOKEN", ("create_meet",),
              "https://developers.google.com/calendar/api/v3/reference/events/insert",
              ("create_meet",)),
    Connector("custom", "Custom", "webhook", "ELLA_CONNECTOR_URL", ("post",),
              "Any endpoint that accepts a JSON POST.", ("post",)),
)

BY_ID = {c.id: c for c in CONNECTORS}
_STATE: dict[str, dict[str, Any]] = {}


def catalog() -> list[dict[str, Any]]:
    return [
        {
            "id": c.id, "label": c.label, "kind": c.kind, "env": c.env,
            "configured": c.configured(), "actions": list(c.actions),
            "writes": list(c.writes), "docs": c.docs,
            "last": _STATE.get(c.id),
        }
        for c in CONNECTORS
    ]


def _note(cid: str, ok: bool, detail: str, ms: int) -> dict[str, Any]:
    state = {"ok": ok, "detail": detail[:300], "ms": ms, "ts": time.time()}
    _STATE[cid] = state
    return state


# ── actions ─────────────────────────────────────────────────
async def _models(client: httpx.AsyncClient, c: Connector) -> dict[str, Any]:
    if c.kind == "anthropic":
        r = await client.get("https://api.anthropic.com/v1/models",
                             headers={"x-api-key": c.token(), "anthropic-version": "2023-06-01"})
        r.raise_for_status()
        data = r.json()
        return {"models": [m.get("id") for m in data.get("data", [])][:20]}
    if c.kind == "openai":
        r = await client.get("https://api.openai.com/v1/models",
                             headers={"authorization": f"Bearer {c.token()}"})
        r.raise_for_status()
        ids = [m["id"] for m in r.json().get("data", [])]
        return {"models": sorted(i for i in ids if "gpt" in i or i.startswith("o"))[:20]}
    r = await client.get("https://generativelanguage.googleapis.com/v1beta/models",
                         headers={"x-goog-api-key": c.token()})
    r.raise_for_status()
    return {"models": [m["name"].split("/")[-1] for m in r.json().get("models", [])][:20]}


async def _chat(client: httpx.AsyncClient, c: Connector, args: dict[str, Any]) -> dict[str, Any]:
    from . import providers
    text = str(args.get("text", "Say hi in five words."))[:800]
    reply = await providers.chat([{"role": "user", "content": text}], only=c.id, max_tokens=120)
    if reply is None or not reply.text:
        return {"ok": False, "attempts": reply.attempts if reply else [], "text": ""}
    return {"ok": True, "text": reply.text, "model": reply.model, "usd": round(reply.usd, 6),
            "ms": reply.ms}


async def _create_meet(client: httpx.AsyncClient, c: Connector, args: dict[str, Any]) -> dict[str, Any]:
    start = str(args.get("start", ""))
    if not start:
        raise ValueError("create_meet needs start (ISO 8601, e.g. 2026-12-05T10:00:00Z)")
    minutes = int(args.get("minutes", 30) or 30)
    title = str(args.get("title", "ELLA meeting"))[:120]
    from datetime import datetime, timedelta, timezone
    try:
        begin = datetime.fromisoformat(start.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"start is not ISO 8601: {exc}") from exc
    end = begin + timedelta(minutes=minutes)
    body = {
        "summary": title,
        "start": {"dateTime": begin.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")},
        "end": {"dateTime": end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")},
        "conferenceData": {"createRequest": {
            "requestId": f"ella-{int(time.time())}",
            "conferenceSolutionKey": {"type": "hangoutsMeet"},
        }},
    }
    if args.get("attendees"):
        body["attendees"] = [{"email": e} for e in args["attendees"] if isinstance(e, str)][:20]
    r = await client.post("https://www.googleapis.com/calendar/v3/calendars/primary/events",
                          params={"conferenceDataVersion": 1},
                          headers={"authorization": f"Bearer {c.token()}",
                                   "content-type": "application/json"},
                          json=body)
    r.raise_for_status()
    data = r.json()
    return {"ok": True, "link": data.get("hangoutLink", ""), "id": data.get("id", ""),
            "start": body["start"]["dateTime"], "end": body["end"]["dateTime"]}


async def _post(client: httpx.AsyncClient, c: Connector, args: dict[str, Any]) -> dict[str, Any]:
    url = os.environ["ELLA_CONNECTOR_URL"]
    r = await client.post(url, json={"source": "ella", **args}, timeout=TIMEOUT)
    r.raise_for_status()
    body = r.text[:500]
    return {"ok": True, "status": r.status_code, "body": body}


_ACTIONS: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {
    "models": _models, "chat": _chat, "create_meet": _create_meet, "post": _post,
}


async def test(connector_id: str) -> dict[str, Any]:
    """One small real request. Reports the provider's own answer, not the env state."""
    c = BY_ID.get(connector_id)
    if not c:
        return {"ok": False, "detail": f"unknown connector '{connector_id}'"}
    if not c.configured():
        return _note(c.id, False, f"{c.env} is not set", 0)
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            if c.id == "meet":
                r = await client.get("https://www.googleapis.com/calendar/v3/users/me/calendarList/primary",
                                     headers={"authorization": f"Bearer {c.token()}"})
                r.raise_for_status()
                detail = "calendar reachable as " + str(r.json().get("id", "primary"))
            else:
                out = await _models(client, c)
                detail = f"{len(out.get('models', []))} models visible"
            return _note(c.id, True, detail, int((time.perf_counter() - t0) * 1000))
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}"
        return _note(c.id, False, detail, int((time.perf_counter() - t0) * 1000))


async def call(connector_id: str, action: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    c = BY_ID.get(connector_id)
    if not c:
        return {"ok": False, "detail": f"unknown connector '{connector_id}'"}
    if action not in c.actions:
        return {"ok": False, "detail": f"{c.label} supports {list(c.actions)}"}
    if not c.configured():
        return {"ok": False, "detail": f"{c.env} is not set"}
    fn = _ACTIONS[action]
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            if action in ("chat",):
                out = await fn(client, c, args or {})
            elif action in ("create_meet", "post"):
                out = await fn(client, c, args or {})
            else:
                out = await fn(client, c)
        out.setdefault("ok", True)
        out["ms"] = int((time.perf_counter() - t0) * 1000)
        out["connector"] = c.id
        return out
    except Exception as exc:
        return {"ok": False, "connector": c.id, "detail": f"{type(exc).__name__}: {exc}"[:300],
                "ms": int((time.perf_counter() - t0) * 1000)}
