"""Async HTTP tool execution with a pre-flight check against the report library.

The pre-flight step is the "knowledge to action" hop: before ELLA fires a
request she looks through what she has already researched about that host and
warns when the call looks like it needs a token or parameter nobody supplied.
"""
from __future__ import annotations

import json
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from .models import ToolRequest, ToolResult
from .store import Store

FORBIDDEN_HOSTS = {
    "169.254.169.254", "metadata.google.internal", "metadata", "instance-data",
}
MAX_BODY = 4000


async def preflight(req: ToolRequest, store: Store) -> dict[str, Any]:
    host = urlparse(req.url).hostname or ""
    warnings: list[str] = []
    knowledge: list[dict[str, Any]] = []
    if host in FORBIDDEN_HOSTS:
        warnings.append("That address is a cloud metadata endpoint; I will not call it.")
    try:
        hits = await store.search_context(f"{host} token auth api key", limit=4)
    except Exception:
        hits = []
    for h in hits:
        knowledge.append({"id": h["id"], "topic": h["topic"]})
    lower_summary = " ".join(h.get("summary", "") for h in hits).lower()
    if hits and not any(k.lower() in {"authorization", "x-api-key", "api-key", "token"} for k in req.headers):
        if "token" in lower_summary or "api key" in lower_summary or "auth" in lower_summary:
            warnings.append(
                f"Saved notes on {host} mention auth, and this request carries no token header."
            )
    if req.method in {"POST", "PUT", "PATCH"} and req.json_body is None and not req.body:
        warnings.append("Write request with an empty body — confirm that is intended.")
    return {
        "host": host,
        "warnings": warnings,
        "knowledge": knowledge,
        "requires_confirmation": bool(warnings) and not req.confirmed,
    }


async def execute(req: ToolRequest, store: Store) -> ToolResult:
    host = urlparse(req.url).hostname or ""
    if host in FORBIDDEN_HOSTS:
        return ToolResult(ok=False, error="blocked host", spoken="Blocked, boss — that is a metadata endpoint.")
    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=req.timeout_s, follow_redirects=True) as client:
            r = await client.request(
                req.method, req.url,
                headers=req.headers or None,
                json=req.json_body if req.json_body is not None else None,
                content=req.body.encode() if req.body and req.json_body is None else None,
            )
        ms = int((time.perf_counter() - t0) * 1000)
        preview = r.text[:MAX_BODY] if r.text else ""
        ok = r.status_code < 400
        spoken = f"{req.method} {r.status_code}. " + ("Result OK." if ok else "That came back an error.")
        return ToolResult(
            ok=ok, status=r.status_code, ms=ms,
            headers={k: v for k, v in list(r.headers.items())[:20]},
            body_preview=preview, spoken=spoken,
        )
    except Exception as exc:  # network, DNS, timeout
        ms = int((time.perf_counter() - t0) * 1000)
        return ToolResult(
            ok=False, ms=ms, error=f"{type(exc).__name__}: {exc}",
            spoken="That did not go through — the host did not answer.",
        )


def curl_preview(req: ToolRequest) -> str:
    parts = [f"curl -X {req.method} '{req.url}'"]
    for k, v in req.headers.items():
        parts.append(f"-H '{k}: {v}'")
    if req.json_body is not None:
        parts.append(f"-d '{json.dumps(req.json_body)}'")
    elif req.body:
        parts.append(f"-d '{req.body}'")
    return " \\\n  ".join(parts)
