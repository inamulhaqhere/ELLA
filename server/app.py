"""ELLA HUD server: FastAPI + WebSocket state/telemetry, SQLite library.

Run:  uvicorn server.app:app --host 0.0.0.0 --port 8000
HUD:  http://127.0.0.1:8000/hud
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import (FileResponse, JSONResponse, RedirectResponse, Response,
                               StreamingResponse)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from . import advanced, agents, budget, chat, connectors, keys, keymodels, llm, ops, pc, pcintent, persona, providers, security, selftest, state, status, tools, tts, websearch
from .hub import CLIENT_TIMEOUT_S, HEARTBEAT_S, Conn, hub
from .models import BlocksPayload, ToolRequest
from .protocol import (
    C_CANCEL, C_HELLO, C_HISTORY_DELETE, C_HISTORY_LIST, C_HISTORY_OPEN, C_PING,
    C_PONG, C_RESEARCH_CANCEL, C_RESEARCH_START, C_TELEMETRY, C_TOOL_EXECUTE,
    C_TOOL_PREFLIGHT, C_USER_MESSAGE, C_VIEW, PROTOCOL_VERSION, S_BLOCKS, S_ERROR,
    S_HISTORY, S_HISTORY_REPORT, S_NOTICE, S_READY, S_SPEECH, S_STATE,
    S_TOOL_PREFLIGHT, S_TOOL_RESULT, ViewState,
)
from .research import ResearchManager
from .store import Store

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = os.environ.get("ELLA_DB", str(ROOT / "var" / "ella.db"))
WEB_DIST = ROOT / "web" / "dist"

store = Store(DB_PATH)
research: ResearchManager | None = None
VIEWS: dict[str, ViewState] = {}
TELEMETRY: dict[str, dict[str, Any]] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global research
    from . import keys

    keys.load()
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    await store.open()

    def publish(session: str, payload: dict[str, Any]) -> None:
        pass

    research = ResearchManager(store, publish)
    from . import branches, crash, critic, ops, push, scheduler, state, toolcall, vectors
    await ops.init(store.db)
    await security.init(store.db)
    await critic.init(store.db)
    await toolcall.init(store.db)
    await vectors.init(store.db)
    await branches.init(store.db)
    await crash.init(store.db)
    await scheduler.init(store.db)
    await push.init(store.db)
    await state.init(store.db)

    async def _job_runner(spec: dict[str, Any]):
        """A due job goes through the same helper runner the HUD uses."""
        if spec.get("agent") == "notify":
            # Reminders need no model: queue the line and tickle the phone.
            await push.notify(store.db, "ELLA reminder", str(spec.get("task", ""))[:200], tag="remind")
            await push.flush(store.db)
            return {"status": "done"}
        return await agents.run(spec.get("agent", "researcher"),
                                spec.get("task", spec.get("name", "scheduled run")),
                                store, approve=bool(spec.get("approve")))

    async def _job_loop():
        while True:
            try:
                await scheduler.tick(store.db, _job_runner)
                await ops.cache_prune(store.db)
            except Exception:
                pass
            await asyncio.sleep(20)

    job_task = asyncio.create_task(_job_loop())
    yield
    job_task.cancel()
    await store.close()


app = FastAPI(title="ELLA HUD", version="1.0.0", lifespan=lifespan)


# ── security layer: CORS allowlist, bearer token, route scope, audit ──────
def _with_cors(response: Response, origin: str | None) -> Response:
    if origin:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Allow-Credentials"] = "true"
    response.headers["Access-Control-Allow-Headers"] = "content-type, authorization, x-ella-token"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response


@app.middleware("http")
async def security_layer(request, call_next):
    origin = request.headers.get("origin")
    allowed_origin = security.cors_origin(origin, request.headers.get("host"))
    if origin and not allowed_origin:
        return JSONResponse({"ok": False, "error": "origin not allowed"}, status_code=403,
                            headers={"Vary": "Origin"})

    if request.method == "OPTIONS":
        return _with_cors(Response(status_code=204), allowed_origin or origin)

    path = request.url.path
    need = security.scope_for(request.method, path)
    client = request.client.host if request.client else ""
    token = request.headers.get("authorization", "").replace("Bearer ", "", 1) or request.headers.get("x-ella-token") or ""
    verdict = {"ok": True, "actor": "local", "scopes": [], "reason": "public"}
    if need is not None:
        verdict = await security.authorize(store.db, token, need, client)
        if not verdict["ok"]:
            await security.log(store.db, verdict["actor"], "deny", need,
                               {"path": path, "method": request.method, "ip": client,
                                "reason": verdict["reason"]})
            return _with_cors(JSONResponse(
                {"ok": False, "error": verdict["reason"], "scope": need,
                 "hint": "POST /api/pair with the 6-digit code from the server terminal"},
                status_code=401), allowed_origin)

    started = time.time()
    response = await call_next(request)
    ms = int((time.time() - started) * 1000)
    if need in ("write", "shell"):
        await security.log(store.db, verdict["actor"], f"{request.method} {path}", need,
                           {"status": response.status_code, "ms": ms, "ip": client})
    return _with_cors(response, allowed_origin)


# ── helpers ─────────────────────────────────────────────────
async def emit_factory(conn: Conn):
    session = conn.session

    async def emit(event: dict[str, Any]) -> None:
        kind = event.pop("type")
        frame = await store.append_event(session, kind, event)
        hub.publish(session, frame)

    return emit


def view_of(session: str) -> ViewState:
    return VIEWS.setdefault(session, ViewState())


async def publish_state(session: str) -> None:
    v = view_of(session)
    frame = await store.append_event(session, S_STATE, {"view": v.model_dump(), "telemetry": TELEMETRY.get(session, {})})
    hub.publish(session, frame)


async def handle_user_message(conn: Conn, text: str, emit) -> None:
    session = conn.session
    text = text.strip()[:2000]
    if not text:
        return
    hits = await store.search_context(text, limit=3)
    recent = await store.list_reports(session, limit=5)

    recall = re.search(r"(pull up|recall|show me|open|what do you have|everything).*(on|about)\s+(.+)", text, re.I)
    if recall:
        topic = recall.group(3).strip(" ?.!")
        await open_library(conn, topic)
        await emit({"type": S_SPEECH, "text": f"Pulling up everything I have on {topic}, boss.", "style": persona.style_for()[0]})
        return

    system = persona.build_system_prompt({
        "recent_reports": recent,
        "library_hits": hits,
        "user_name": os.environ.get("ELLA_USER_NAME", ""),
        "locale": "the user's language",
    })

    if llm.configured():
        raw = await llm.chat(
            [{"role": "system", "content": system},
             {"role": "user", "content": text + "\n\nReply as JSON {\"spoken\": \"1-3 sentences\", "
              "\"blocks\": [ ...HUD blocks, may be empty... ]}. Block types: markdown_note{title,body[]}, "
              "metric_kpi{label,value,context}, bar_chart{title,bars[{label,value}]}, code_payload{title,code}, "
              "notes_rail{notes[],sources[]}. Every block needs id and optional span."}],
            temperature=0.65, json_mode=True,
        )
        parsed = llm.parse_json(raw)
        spoken = persona.spoken_short(str(parsed.get("spoken", ""))) if parsed else persona.spoken_short(raw or "")
        await emit({"type": S_SPEECH, "text": spoken, "style": persona.style_for()[0]})
        if parsed and isinstance(parsed.get("blocks"), list) and parsed["blocks"]:
            try:
                payload = BlocksPayload(
                    report_id="chat-" + uuid.uuid4().hex[:8], title=text[:60],
                    blocks=parsed["blocks"], spoken=spoken,
                )
                await emit({"type": S_BLOCKS, **payload.model_dump()})
            except ValidationError as exc:
                await emit({"type": S_NOTICE, "level": "warn",
                            "text": f"{len(parsed['blocks'])} model blocks failed validation and were dropped."})
        return

    # No model: answer honestly from what is actually stored.
    if hits:
        blocks = [
            {
                "id": f"hit-{i}", "type": "markdown_note", "span": 2, "tone": "cyan",
                "title": h["topic"][:90],
                "body": [(h.get("summary") or "saved earlier this session")[:240]],
            }
            for i, h in enumerate(hits)
        ]
        await emit({
            "type": S_BLOCKS,
            "report_id": hits[0]["id"],
            "title": f"LIBRARY // {text[:40]}",
            "spoken": "",
            "blocks": BlocksPayload(report_id=hits[0]["id"], title=text[:60], blocks=blocks).model_dump()["blocks"],
        })
        await emit({"type": S_SPEECH, "style": persona.style_for()[0],
                    "text": f"Found {len(hits)} saved report{'s' if len(hits) != 1 else ''}. On the board."})
        return

    await emit({
        "type": S_NOTICE, "level": "warn",
        "text": "No model endpoint is configured (ELLA_LLM_URL), so I cannot hold a conversation yet. "
                "Ask me to research something or run an API call — those work.",
    })
    await emit({"type": S_SPEECH, "text": "My brain endpoint is not wired yet, boss. Research and tools still work.",
                "style": persona.style_for()[0]})


async def open_library(conn: Conn, query: str) -> None:
    session = conn.session
    hits = await store.list_reports(query=query, limit=20) if query else await store.list_reports(session, limit=20)
    if not hits:
        v = view_of(session)
        v.mode = "idle"
        frame = await store.append_event(session, S_NOTICE, {"level": "info", "text": f"Nothing saved on “{query}” yet."})
        hub.publish(session, frame)
        await publish_state(session)
        return
    latest = hits[0]
    full = await store.load_report(latest["id"])
    v = view_of(session)
    v.mode = "workspace"
    v.report_id = latest["id"]
    v.notes_open = True
    payload = BlocksPayload(
        report_id=latest["id"], title=latest["topic"],
        blocks=full["blocks"], spoken=full.get("spoken", ""),
    ).model_dump()
    frame = await store.append_event(session, S_BLOCKS, payload)
    hub.publish(session, frame)
    frame = await store.append_event(session, S_HISTORY, {"query": query, "items": [
        {"id": h["id"], "topic": h["topic"], "updated_at": h["updated_at"], "status": h["status"]} for h in hits
    ]})
    hub.publish(session, frame)
    await publish_state(session)


async def handle_frame(conn: Conn, frame: dict[str, Any]) -> None:
    session = conn.session
    kind = frame.get("type")
    payload = frame.get("payload") or {}
    emit = await emit_factory(conn)

    if kind == C_PING:
        conn.push({"v": 1, "id": uuid.uuid4().hex, "seq": None, "ts": time.time(),
                   "type": "pong", "session": session, "payload": {"t": time.time()}})
        return
    if kind == C_PONG:
        conn.last_pong = time.time()
        return
    if kind == C_USER_MESSAGE:
        await handle_user_message(conn, str(payload.get("text", "")), emit)
        return
    if kind == C_RESEARCH_START:
        topic = str(payload.get("topic", "")).strip()[:300]
        if not topic:
            conn.push(await store.append_event(session, S_ERROR, {"code": "bad_topic", "message": "Empty topic"}))
            return
        assert research
        if research.active.get(session):
            research.cancel(session)
        job = research.start(session, topic, emit, int(payload.get("version", 1)))
        v = view_of(session)
        v.mode = "workspace"
        v.report_id = None
        await publish_state(session)
        frame = await store.append_event(session, "research.started", {"job": research.info(job)})
        hub.publish(session, frame)
        await emit({"type": S_SPEECH, "style": persona.style_for()[0],
                    "text": f"On it — digging into {topic[:70]}."})
        return
    if kind == C_RESEARCH_CANCEL:
        assert research
        conn.push(await store.append_event(session, S_NOTICE,
                                           {"level": "info", "text": "Research cancelled." if research.cancel(session) else "Nothing running."}))
        return
    if kind == C_TOOL_PREFLIGHT:
        try:
            req = ToolRequest(**payload)
        except ValidationError as exc:
            conn.push(await store.append_event(session, S_ERROR, {"code": "bad_request", "message": str(exc)[:300]}))
            return
        pre = await tools.preflight(req, store)
        conn.push(await store.append_event(session, S_TOOL_PREFLIGHT, {
            "request": {"method": req.method, "url": req.url}, "preflight": pre,
            "curl": tools.curl_preview(req),
        }))
        return
    if kind == C_TOOL_EXECUTE:
        try:
            req = ToolRequest(**payload)
        except ValidationError as exc:
            conn.push(await store.append_event(session, S_ERROR, {"code": "bad_request", "message": str(exc)[:300]}))
            return
        pre = await tools.preflight(req, store)
        if pre["requires_confirmation"]:
            conn.push(await store.append_event(session, S_TOOL_PREFLIGHT, {
                "request": {"method": req.method, "url": req.url}, "preflight": pre,
                "curl": tools.curl_preview(req), "needs_confirm": True,
            }))
            await emit({"type": S_SPEECH, "style": persona.style_for()[0],
                        "text": "Hold on, boss — " + pre["warnings"][0]})
            return
        result = await tools.execute(req, store)
        conn.push(await store.append_event(session, S_TOOL_RESULT, result.model_dump()))
        block = {
            "id": "tool-" + uuid.uuid4().hex[:6], "type": "code_payload", "span": 2,
            "title": f"{req.method} {pre['host']} → {result.status or 'ERR'}",
            "language": "json" if "json" in result.headers.get("content-type", "") else "text",
            "code": result.body_preview or result.error,
            "caption": f"{result.ms} ms · pre-flight: {'warnings' if pre['warnings'] else 'clean'}",
        }
        payload_blocks = BlocksPayload(
            report_id="tool-" + uuid.uuid4().hex[:6], title=f"TOOL // {req.method}", spoken=result.spoken,
            blocks=[block],
        ).model_dump()
        await emit({"type": S_BLOCKS, **payload_blocks})
        await emit({"type": S_SPEECH, "style": persona.style_for()[0], "text": result.spoken})
        return
    if kind == C_VIEW:
        v = view_of(session)
        for k in ("mode", "notes_open", "camera", "camera_source", "screen", "muted"):
            if k in payload:
                setattr(v, k, payload[k])
        await publish_state(session)
        return
    if kind == C_HISTORY_LIST:
        items = await store.list_reports(query=str(payload.get("query", "")), limit=int(payload.get("limit", 50)))
        conn.push(await store.append_event(session, S_HISTORY, {
            "query": payload.get("query", ""),
            "items": [{"id": h["id"], "topic": h["topic"], "updated_at": h["updated_at"],
                       "status": h["status"], "kind": h["kind"]} for h in items],
        }))
        return
    if kind == C_HISTORY_OPEN:
        rep = await store.load_report(str(payload.get("id", "")))
        if not rep:
            conn.push(await store.append_event(session, S_ERROR, {"code": "not_found", "message": "No such report"}))
            return
        v = view_of(session)
        v.mode = "workspace"
        v.report_id = rep["id"]
        v.notes_open = True
        blocks = BlocksPayload(report_id=rep["id"], title=rep["topic"],
                               blocks=rep["blocks"], spoken=rep.get("spoken", "")).model_dump()
        conn.push(await store.append_event(session, S_BLOCKS, blocks))
        await publish_state(session)
        await emit({"type": S_SPEECH, "style": persona.style_for()[0], "text": f"{rep['topic']}, boss."})
        return
    if kind == C_HISTORY_DELETE:
        ok = await store.delete_report(str(payload.get("id", "")))
        conn.push(await store.append_event(session, S_NOTICE,
                                           {"level": "info", "text": "Report discarded." if ok else "Already gone."}))
        view = view_of(session)
        if view.report_id == payload.get("id"):
            view.mode = "idle"
            view.report_id = None
        await publish_state(session)
        return
    if kind == C_TELEMETRY:
        TELEMETRY[session] = {"level_db": payload.get("level_db"), "peak_db": payload.get("peak_db"),
                              "muted": payload.get("muted", False), "ts": time.time()}
        return
    if kind == C_CANCEL:
        conn.push(await store.append_event(session, S_NOTICE, {"level": "info", "text": "Stopped."}))
        return
    conn.push(await store.append_event(session, S_ERROR, {"code": "unknown_type", "message": f"{kind}"}))


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    ws_client = ws.client.host if ws.client else ""
    token = ws.query_params.get("token") or (ws.headers.get("authorization", "").replace("Bearer ", "", 1))
    gate = await security.authorize(store.db, token, "read", ws_client)
    if not gate["ok"]:
        await ws.accept()
        await security.log(store.db, gate["actor"], "deny", "read",
                           {"path": "/ws", "ip": ws_client, "reason": gate["reason"]})
        await ws.send_json({"v": 1, "type": "error", "session": "", "payload": {
            "code": "unauthorised", "message": gate["reason"]}})
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        first = await asyncio.wait_for(ws.receive_json(), timeout=10)
    except (asyncio.TimeoutError, WebSocketDisconnect, json.JSONDecodeError, ValueError):
        await ws.close(code=1008)
        return
    if first.get("v") != PROTOCOL_VERSION or first.get("type") != C_HELLO:
        await ws.send_json({"v": 1, "type": "error", "session": "", "payload": {
            "code": "bad_hello", "message": f"expected protocol v{PROTOCOL_VERSION} hello"}})
        await ws.close(code=1008)
        return
    hp = first.get("payload") or {}
    session = str(hp.get("session") or uuid.uuid4().hex)
    last_seq = int(hp.get("last_seq") or 0)
    conn = Conn(id=uuid.uuid4().hex[:8], ws=ws, session=session)
    reason = await hub.register(conn)
    if reason:
        await ws.send_json({"v": 1, "type": S_ERROR, "session": session,
                            "payload": {"code": "busy", "message": reason}})
        await ws.close(code=1013)
        return
    await store.ensure_session(session)

    async def sender() -> None:
        while True:
            frame = await conn.queue.get()
            if conn.closed:
                break
            await ws.send_json(frame)
            conn.sent += 1

    async def heartbeat() -> None:
        while not conn.closed:
            await asyncio.sleep(HEARTBEAT_S)
            if time.time() - conn.last_pong > CLIENT_TIMEOUT_S:
                conn.closed = True
                await ws.close(code=1001)
                return
            conn.push({"v": 1, "id": uuid.uuid4().hex, "seq": None, "ts": time.time(), "type": "ping",
                       "session": session, "payload": {}})

    send_task = asyncio.create_task(sender())
    hb_task = asyncio.create_task(heartbeat())
    try:
        head = await store.head_seq(session)
        missed = await store.events_after(session, last_seq, limit=1000) if last_seq else []
        await ws.send_json({"v": 1, "id": uuid.uuid4().hex, "seq": None, "ts": time.time(),
                            "type": S_READY, "session": session,
                            "payload": {"head_seq": head, "replayed": len(missed),
                                        "protocol": PROTOCOL_VERSION, "view": view_of(session).model_dump(),
                                        "style": persona.style_for()[0], "name": persona.NAME,
                                        "llm": llm.configured(),
                                        "limits": {"queue": 256, "per_session": 4}}})
        for f in missed:
            conn.push(f)
        await publish_state(session)

        while True:
            raw = await ws.receive_json()
            try:
                if raw.get("v") != PROTOCOL_VERSION:
                    conn.push({"v": 1, "type": S_ERROR, "session": session,
                               "payload": {"code": "version", "message": f"client v{raw.get('v')} != {PROTOCOL_VERSION}"}})
                    continue
                cid = str(raw.get("id") or "")
                if cid and await store.seen_client_id(session, cid):
                    continue  # duplicate delivery of the same client frame
                await handle_frame(conn, raw)
            except WebSocketDisconnect:
                break
            except Exception as exc:
                conn.push(await store.append_event(session, S_ERROR,
                                                   {"code": "handler", "message": f"{type(exc).__name__}: {exc}"[:300]}))
            if conn.closed:
                break
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        conn.closed = True
        hub.unregister(conn)
        send_task.cancel()
        hb_task.cancel()
        try:
            await ws.close()
        except Exception:
            pass


# ── REST ────────────────────────────────────────────────────
@app.get("/healthz")
async def healthz():
    return {"ok": True, "protocol": PROTOCOL_VERSION, "llm": llm.configured(),
            "search": bool(os.environ.get("ELLA_SEARX_URL")),
            "auth": security.MODE, "pair": security.pending(), **hub.stats()}


@app.get("/api/stats")
async def stats():
    return hub.stats()


# ── pairing: one 6-digit code, one token, one scope set ───────────────────
def _lan_urls(path: str = "/app") -> list[str]:
    import socket
    host = os.environ.get("ELLA_PUBLIC_URL", "")
    if host:
        return [host.rstrip("/") + path]
    port = os.environ.get("ELLA_PORT", "8000")
    out = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                out.append(f"http://{ip}:{port}{path}")
    except Exception:
        pass
    return out


class PairRequest(BaseModel):
    code: str
    name: str = "phone"


@app.post("/api/pair/new")
async def pair_new(scopes: str = "read,write", ttl: float = 0):
    """Mint a pairing code. Loopback only: a code is a key, not a flyer."""
    rec = security.new_code([s.strip() for s in scopes.split(",") if s.strip()], ttl=ttl or None)
    urls = _lan_urls()
    qr = f"{urls[0]}/?pair={rec['code']}" if urls else f"http://127.0.0.1:{os.environ.get('ELLA_PORT', '8000')}/?pair={rec['code']}"
    await security.log(store.db, "owner", "pair.code", "shell", {"scopes": rec["scopes"]})
    return {**rec, "url": qr, "urls": urls, "qr": qr}


@app.post("/api/pair")
async def pair(req: PairRequest, request: Request):
    ip = request.client.host if request.client else ""
    try:
        out = await security.redeem(store.db, req.code, ip, actor=req.name)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    return out


@app.get("/api/pair/status")
async def pair_status():
    return {"pending": security.pending(), **security.status()}


@app.get("/api/auth/tokens")
async def auth_tokens():
    return {"tokens": await security.tokens(store.db), "mode": security.MODE}


@app.delete("/api/auth/tokens/{prefix}")
async def auth_revoke(prefix: str):
    try:
        return {"revoked": await security.revoke(store.db, prefix)}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/audit")
async def audit_tail(limit: int = 50):
    return {"rows": await security.tail(store.db, limit), "chain": await security.verify_chain(store.db)}


@app.get("/api/audit/verify")
async def audit_verify():
    return await security.verify_chain(store.db)


# ── budget, critic, tools ─────────────────────────────────────────────────
@app.get("/api/ops/budget")
async def ops_budget():
    return await budget.state(store.db)


@app.get("/api/ops/status")
async def ops_status():
    """Honest numbers: tokens and spend measured, remaining only if a vendor sent it."""
    return await status.brief(store.db)


class CriticRequest(BaseModel):
    question: str
    answer: str


@app.post("/api/critic")
async def critic_review(req: CriticRequest):
    return await critic.review(store.db, req.question, req.answer, force=True)


@app.get("/api/critic/stats")
async def critic_stats():
    return await critic.stats(store.db)


@app.get("/api/tools")
async def tool_list():
    from . import toolcall
    return {"tools": toolcall.schemas(), "supporting_providers": providers.tool_support()}


class ToolRun(BaseModel):
    text: str
    history: list[dict[str, Any]] = []
    approve: bool = False
    provider: str | None = None
    session: str = ""


@app.post("/api/tools/run")
async def tool_run(req: ToolRun):
    from . import toolcall
    if not req.text.strip():
        raise HTTPException(400, "nothing to do")
    return await toolcall.run(store.db, req.text, req.history, approve=req.approve,
                              provider=req.provider, session=req.session,
                              system=persona.build_system_prompt())


@app.get("/api/tools/runs")
async def tool_runs(limit: int = 20):
    from . import toolcall
    return {"runs": await toolcall.runs(store.db, limit)}


@app.get("/api/tools/runs/{run_id}")
async def tool_run_detail(run_id: int):
    from . import toolcall
    try:
        return await toolcall.run_detail(store.db, run_id)
    except LookupError:
        raise HTTPException(404, "no such run")


# ── vectors ───────────────────────────────────────────────────────────────
@app.get("/api/vec/status")
async def vec_status():
    from . import vectors
    return await vectors.status(store.db)


@app.post("/api/reindex")
async def reindex(limit: int = 500):
    from . import vectors
    return await vectors.reindex(store.db, limit)


# ── branches ──────────────────────────────────────────────────────────────
class BranchRequest(BaseModel):
    session: str = "main"
    history: list[dict[str, Any]] = []
    at: int | None = None
    label: str = ""
    parent: str = ""


@app.get("/api/branch/diff")
async def branch_diff(a: str, b: str):
    from . import branches
    try:
        return await branches.diff(store.db, a, b)
    except LookupError as exc:
        raise HTTPException(404, str(exc))


@app.post("/api/branch")
async def branch_fork(req: BranchRequest):
    from . import branches
    return await branches.fork(store.db, req.session, req.history, req.at, req.label, req.parent)


@app.get("/api/branch")
async def branch_list(session: str | None = None, limit: int = 30):
    from . import branches
    return {"branches": await branches.listing(store.db, session, limit)}


@app.get("/api/branch/{ident}")
async def branch_get(ident: str):
    from . import branches
    try:
        return await branches.get(store.db, ident)
    except LookupError as exc:
        raise HTTPException(404, str(exc))


@app.patch("/api/branch/{ident}")
async def branch_rename(ident: str, label: str):
    from . import branches
    return {"renamed": await branches.rename(store.db, ident, label)}


@app.delete("/api/branch/{ident}")
async def branch_delete(ident: str):
    from . import branches
    return {"deleted": await branches.delete(store.db, ident)}


# ── database: backup, restore, export ─────────────────────────────────────@app.get("/api/db/backups")
async def db_backups():
    from . import backup
    return {"backups": backup.listing(), "stats": backup.stats()}


@app.post("/api/db/backup")
async def db_backup(label: str = "manual"):
    from . import backup
    return await backup.create(store, label)


class RestoreRequest(BaseModel):
    name: str


@app.post("/api/db/restore")
async def db_restore(req: RestoreRequest):
    from . import backup
    try:
        return await backup.restore(store, req.name)
    except FileNotFoundError:
        raise HTTPException(404, "no such backup")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/db/export")
async def db_export(format: str = "json"):
    from . import backup
    try:
        body, name, mime = await backup.export(store, format)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return Response(content=body, media_type=mime,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ── crashes ───────────────────────────────────────────────────────────────
class CrashReport(BaseModel):
    kind: str = "error"
    message: str = ""
    stack: str = ""
    context: dict[str, Any] = {}
    version: str = ""


@app.post("/api/crash")
async def crash_report(req: CrashReport, request: Request):
    from . import crash
    ip = request.client.host if request.client else ""
    if not crash.rate_ok(ip):
        raise HTTPException(429, "too many crash reports")
    payload = req.model_dump()
    if not crash.looks_like_crash(payload):
        raise HTTPException(400, "nothing to report")
    out = await crash.report(store.db, payload, request.headers.get("user-agent", ""))
    await security.log(store.db, "app", "crash.report", "write",
                       {"fingerprint": out["fingerprint"], "kind": req.kind})
    return out


@app.get("/api/crash")
async def crash_list(limit: int = 20, since: float = 0):
    from . import crash
    return {"crashes": await crash.listing(store.db, limit, since), "stats": await crash.stats(store.db)}


@app.delete("/api/crash")
async def crash_clear(fingerprint: str = ""):
    from . import crash
    return {"cleared": await crash.clear(store.db, fingerprint or None)}


# ── updates ───────────────────────────────────────────────────────────────
@app.get("/api/update/check")
async def update_check(url: str = "", platform: str = "win"):
    from . import update
    return await update.check(url or None, platform)


class UpdatePull(BaseModel):
    url: str
    sha256: str
    dest: str = "var/updates"


@app.post("/api/update/download")
async def update_download(req: UpdatePull):
    from . import update
    try:
        return await update.download_verified(req.model_dump(), req.dest + "/download")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"download failed: {type(exc).__name__}")


@app.get("/api/reports")
async def reports(q: str = "", limit: int = 50):
    items = await store.list_reports(query=q, limit=limit)
    return JSONResponse(items)


@app.get("/api/reports/{report_id}")
async def report(report_id: str):
    rep = await store.load_report(report_id)
    if not rep:
        raise HTTPException(404, "no such report")
    return JSONResponse(rep)


@app.delete("/api/reports/{report_id}")
async def delete_report(report_id: str):
    return {"deleted": await store.delete_report(report_id)}


class TTSRequest(BaseModel):
    text: str
    style: str = "night"
    # Per-clause delivery from the browser (js/voice.js). Without these the
    # server voice answers a whole reply in one flat tone.
    pace: float = 1.0
    pitch: float = 0.0
    intensity: float | None = None
    breath: float = 0.0
    voice: str = ""
    emotion: str = ""
    # The clauses on either side of this one. ElevenLabs conditions a take on
    # the text around it; without them every clause starts from silence and the
    # reply sounds stitched together from separate takes.
    previous: str = ""
    next: str = ""


def _delivery(req: TTSRequest) -> tts.Delivery:
    return tts.Delivery(pace=req.pace, pitch=req.pitch,
                        intensity=req.intensity, breath=req.breath, voice=req.voice,
                        emotion=(req.emotion or "").strip().lower()[:24])


def _context(req: TTSRequest) -> tts.Context | None:
    previous, following = req.previous.strip()[:600], req.next.strip()[:600]
    return tts.Context(previous=previous, next=following) if (previous or following) else None


@app.get("/api/tts/status")
async def tts_status():
    return tts.status() | tts.metrics()


class VoicePick(BaseModel):
    provider: str
    voice: str = ""
    first: bool = False


@app.get("/api/tts/voices")
async def tts_voices():
    """Every backend, the voice it is set to, and the voices worth picking."""
    return tts.voice_choices()


@app.post("/api/tts/voice")
async def tts_voice(req: VoicePick):
    """Choose the voice one backend speaks with, and optionally hear it first.

    The choice is saved through ``keys.set_value``, so it lives in var/keys.json
    with the other credentials and is still there after a restart.
    """
    try:
        pick = tts.pick_voice(req.provider, req.voice)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    out: dict[str, Any] = {"slot": keys.set_value(pick["name"], pick["value"])}
    if req.first:
        chain = [req.provider] + [n for n in tts.status()["chain"] if n != req.provider]
        out["chain"] = keys.set_value("ELLA_TTS_CHAIN", ",".join(chain))
        out["order"] = chain
    return out


@app.get("/api/tts/stream")
async def tts_stream(text: str, style: str = "warm", pace: float = 1.0, pitch: float = 0.0,
                     intensity: float | None = None, breath: float = 0.0, voice: str = "",
                     emotion: str = ""):
    """NDJSON: one line per clause, base64 mp3, so the first words land early."""
    from fastapi.responses import StreamingResponse
    gate = await budget.allow(store.db, "tts")
    if gate["free_voice"] and not os.environ.get("ELLA_PAID_VOICE_ALWAYS"):
        return JSONResponse({"ok": False, "free_voice": True, "reason": gate["reason"]},
                            status_code=503, headers={"X-Ella-Free": "1"})

    async def lines():
        delivery = tts.Delivery(pace=pace, pitch=pitch, intensity=intensity, breath=breath,
                                voice=voice, emotion=(emotion or "").strip().lower()[:24])
        async for item in tts.synthesize_stream(text, style, delivery):
            yield json.dumps(item) + "\n"
    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store"})


@app.get("/api/stt/status")
async def stt_status():
    from . import stt
    return stt.status()


@app.post("/api/stt")
async def stt_transcribe(request: Request, language: str = "", mime: str = ""):
    """Raw audio body in, transcript out. Bytes are never written to disk here."""
    from . import stt
    gate = await budget.allow(store.db, "stt")
    if not gate["ok"]:
        raise HTTPException(402, gate["reason"])
    audio = await request.body()
    try:
        out = await stt.transcribe(audio, mime or request.headers.get("content-type", ""), language)
    except LookupError:
        raise HTTPException(503, "no speech-to-text provider configured")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"speech-to-text failed: {str(exc)[:160]}")
    if out.get("usd"):
        await ops.spend_add(store.db, out["provider"], "stt", float(out["usd"]), kind="stt")
    await security.log(store.db, "owner", "stt.transcribe", "write",
                       {"provider": out["provider"], "chars": len(out["text"]), "ms": out["ms"]})
    return out


@app.post("/api/tts")
async def tts_speak(req: TTSRequest):
    gate = await budget.allow(store.db, "tts")
    if gate["free_voice"] and not os.environ.get("ELLA_PAID_VOICE_ALWAYS"):
        # The cap is spent: answer with the free voice chain, never a bill.
        return JSONResponse({"ok": False, "free_voice": True, "provider": "local",
                             "reason": gate["reason"], "budget": gate["state"]}, status_code=503,
                            headers={"X-Ella-Free": "1"})
    try:
        audio, provider = await tts.synthesize(req.text, req.style, _delivery(req), _context(req))
    except LookupError:
        raise HTTPException(503, "no voice provider configured")
    except ValueError:
        raise HTTPException(400, "nothing to say")
    except Exception as exc:
        raise HTTPException(502, f"voice providers failed: {exc}")
    return Response(
        content=audio,
        media_type="audio/mpeg",
        headers={"X-Ella-Provider": provider, "Cache-Control": "no-store"},
    )


@app.get("/api/providers")
async def provider_catalog():
    return {"providers": providers.catalog(), **providers.status()}


class ProviderTest(BaseModel):
    id: str


@app.post("/api/providers/test")
async def provider_test(req: ProviderTest):
    answer = await providers.chat(
        [{"role": "user", "content": "Reply with the single word: ready"}],
        only=req.id, max_tokens=16, timeout=25.0,
    )
    if answer is None:
        raise HTTPException(400, f"{req.id} is not configured")
    return {"id": req.id, "ok": bool(answer.text), **answer.as_dict()}


@app.get("/api/providers/ledger")
async def provider_ledger():
    return providers.ledger()


@app.get("/api/selftest")
async def selftest_run(voice: int = 0, timeout: float = 30.0):
    """Walk key → brain → voice and report the one thing that is broken.

    ``?voice=1`` also synthesizes a real line (a few seconds, one cent at most)."""
    return await selftest.run(deep_voice=bool(voice), timeout=timeout, db=store.db)


class KeyWrite(BaseModel):
    name: str
    value: str = ""


@app.get("/api/keys")
async def key_catalog():
    return keys.catalog()


@app.post("/api/keys")
async def key_save(req: KeyWrite):
    try:
        if (req.name or "").strip() == "ELLA_LLM_PROVIDER":
            pid = (req.value or "").strip()
            ids = {p.id for p in providers.REGISTRY}
            if pid and pid not in ids:
                raise ValueError(f"{pid!r} is not a brain — pick one of: {', '.join(sorted(ids))}")
        return {"ok": True, "slot": keys.set_value(req.name, req.value), **keys.catalog()}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/keys/models")
async def key_models(name: str = ""):
    """What the saved key can call, free ones marked — so a pasted key shows
    its free models instead of only "saved"."""
    return await keymodels.models_for(name)


@app.post("/api/keys/model")
async def key_model_pick(req: KeyWrite):
    try:
        return keymodels.pick(req.name, req.value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/keys/test")
async def key_test(req: KeyWrite):
    """Try the slot's own service so the panel can say "works" only when it
    does, instead of "saved" (a typo also saves)."""
    name = (req.name or "").strip()
    if name not in keys.names():
        raise HTTPException(400, f"{name or '(blank)'} is not a key ELLA uses")
    if not keys.value(name):
        raise HTTPException(400, f"{name} is empty")
    if name in {e for p in providers.REGISTRY for e in p.key_envs()}:
        p = next(p for p in providers.REGISTRY if name in p.key_envs())
        answer = await providers.chat(
            [{"role": "user", "content": "Reply with the single word: ready"}],
            only=p.id, max_tokens=16, timeout=25.0,
        )
        return {"ok": bool(answer and answer.text), "detail": (answer.text if answer else "no answer"), "id": p.id}
    if name == "ELLA_LLM_PROVIDER":
        main = providers.main_id()
        return {"ok": bool(main), "id": main,
                "detail": f"main brain: {main}" if main else "no brain key is set — she cannot answer"}
    if name.startswith(("ELLA_ELEVEN", "ELLA_MINIMAX")) or name in tts.ELEVEN_KEY_ENVS:
        reach = {p["name"]: p["configured"] for p in tts.status()["providers"]}
        which = "minimax" if name.startswith("ELLA_MINIMAX") else "elevenlabs"
        return {"ok": bool(reach.get(which)),
                "detail": f"{which} key present — speak a line in the VOICE panel to hear it"}
    if name in ("ELLA_GEMINI_KEY", "GEMINI_API_KEY", "GOOGLE_AI_STUDIO_KEY"):
        reach = {p["name"]: p["configured"] for p in tts.status()["providers"]}
        return {"ok": bool(reach.get("gemini")),
                "detail": "gemini voice key present — press a voice chip, then a mood to hear it"}
    for c in connectors.CONNECTORS:
        if c.env == name:
            out = await connectors.test(c.id)
            return {"ok": bool(out.get("ok")), "detail": str(out.get("detail") or ""), "id": c.id}
    return {"ok": True, "detail": "saved; this slot has no test"}


@app.get("/api/connectors")
async def connector_catalog():
    return {"connectors": connectors.catalog()}


@app.post("/api/connectors/{connector_id}/test")
async def connector_test(connector_id: str):
    return await connectors.test(connector_id)


class ConnectorCall(BaseModel):
    action: str
    args: dict[str, Any] = {}


@app.post("/api/connectors/{connector_id}/call")
async def connector_call(connector_id: str, req: ConnectorCall):
    return await connectors.call(connector_id, req.action, req.args)


@app.get("/api/agents")
async def agent_catalog():
    return {"agents": agents.catalog(), "spend": agents.spend()}


class AgentRun(BaseModel):
    agent: str
    task: str
    approve: bool = False
    context: str = ""


@app.post("/api/agents/run")
async def agent_run(req: AgentRun):
    out = await agents.run(req.agent, req.task, store, approve=req.approve, context=req.context)
    if out.get("status") == "error":
        raise HTTPException(400, out.get("error", "agent error"))
    return out


class FanOut(BaseModel):
    agents: list[str]
    task: str
    approve: bool = False


@app.post("/api/agents/fan-out")
async def agent_fan_out(req: FanOut):
    return await agents.fan_out(req.agents, req.task, store, approve=req.approve)


@app.get("/api/agents/traces")
async def agent_traces(limit: int = 20):
    return {"traces": await store.list_traces(limit)}


class ChatRequest(BaseModel):
    text: str = ""
    messages: list[dict[str, Any]] = []
    history: list[dict[str, Any]] = []
    provider: str | None = None
    temperature: float = 0.6
    use_cache: bool = True
    use_recall: bool = True


def _split_request(req: ChatRequest) -> tuple[str, list[dict[str, Any]]]:
    """Accept both shapes: one prompt, or the HUD's full message list."""
    if req.text.strip():
        return req.text, req.history
    history = [m for m in req.messages if isinstance(m, dict)]
    speakable = [m for m in history if str(m.get("role")) != "system"]
    if not speakable:
        raise HTTPException(400, "no message")
    last = speakable[-1]
    return str(last.get("content") or last.get("text") or ""), speakable[:-1]


@app.post("/api/chat/stream")
async def chat_stream(req: ChatRequest):
    """Server-sent events, one token per `data:` line. Keys stay on the server.

    Goes through the same loop as /api/chat: persona, recall, cache, spend.
    """
    if not providers.configured():
        raise HTTPException(503, "no brain provider configured")
    text, history = _split_request(req)

    async def events():
        try:
            async for event in chat.stream_answer(
                store.db, text, history,
                temperature=req.temperature,
                use_cache=req.use_cache, use_recall=req.use_recall,
            ):
                if "done" in event:
                    yield "data: " + json.dumps({k: v for k, v in event.items() if k != "done"}) + "\n\n"
                else:
                    yield "data: " + json.dumps(event) + "\n\n"
        except Exception as exc:
            yield "data: " + json.dumps({"error": str(exc)[:200]}) + "\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ── ops: recall, cache, spend, health, activity ────────────────────────────

from . import docs as docs_mod  # noqa: E402  (kept next to its routes)
from . import ops  # noqa: E402
from . import push  # noqa: E402
from . import scheduler  # noqa: E402


@app.get("/api/ops/digest")
async def ops_digest(hours: int = 24):
    return await ops.digest(store.db, hours=max(1, min(hours, 720)))


@app.get("/api/ops/spend")
async def ops_spend():
    return {"today": await ops.spend_today(store.db),
            "forecast": await ops.spend_forecast(store.db),
            "series": await ops.spend_series(store.db, 14)}


@app.get("/api/ops/health")
async def ops_health():
    return {"providers": await ops.health_board(store.db)}


@app.get("/api/ops/entities")
async def ops_entities(limit: int = 20):
    return {"entities": await ops.entities_top(store.db, max(1, min(limit, 100)))}


@app.get("/api/web/search")
async def web_search_route(q: str, limit: int = 5):
    """Key-less search for the classic app: same engine the tool and research use."""
    return await websearch.search(q, max(1, min(limit, 8)))


@app.get("/api/web/read")
async def web_read_route(url: str):
    return await websearch.read(url)


@app.get("/api/ops/cache")
async def ops_cache():
    return {**await ops.cache_stats(store.db), "ttl": ops.CACHE_TTL}


class Recall(BaseModel):
    query: str
    limit: int = 5


@app.post("/api/ops/recall")
async def ops_recall(req: Recall):
    return {"hits": await ops.hybrid(store.db, req.query, max(1, min(req.limit, 20)))}


class Ingest(BaseModel):
    path: str = ""
    name: str = ""
    b64: str = ""


@app.post("/api/docs/ingest")
async def docs_ingest(req: Ingest):
    """Read a document (uploaded or on disk), chunk it and index every chunk."""
    import base64 as b64mod
    try:
        if req.b64:
            doc = docs_mod.extract_bytes(req.name or "upload.md", b64mod.b64decode(req.b64))
        elif req.path:
            doc = docs_mod.extract_path(req.path)
        else:
            raise ValueError("send a path or a base64 upload")
    except Exception as exc:
        raise HTTPException(400, str(exc)[:300])
    chunks = ops.chunk_text(doc["text"])
    for i, chunk in enumerate(chunks[:200]):
        await ops.upsert_vec(store.db, f"doc:{doc['title']}:{i}", chunk)
    await ops.entities_scan(store.db, doc["text"][:20000])
    return {"title": doc["title"], "kind": doc["kind"], "bytes": doc["bytes"],
            "chunks": len(chunks), "outline": docs_mod.outline(doc["text"]),
            "preview": doc["text"][:600]}


class Citations(BaseModel):
    urls: list[str] = []


@app.post("/api/ops/citations")
async def ops_citations(req: Citations):
    return {"results": await ops.citations_check(req.urls)}


class SecretScan(BaseModel):
    text: str


@app.post("/api/ops/secrets")
async def ops_secrets(req: SecretScan):
    hits = ops.scan_secrets(req.text)
    return {"hits": hits, "clean": ops.redact_secrets(req.text) if hits else req.text}


# ── scheduled work ────────────────────────────────────────────────────────

class NewJob(BaseModel):
    name: str
    cron: str
    agent: str = "researcher"
    task: str = ""
    approve: bool = False


@app.get("/api/jobs")
async def jobs_list():
    return {"jobs": await scheduler.list_jobs(store.db), "runs": await scheduler.recent_runs(store.db)}


@app.post("/api/jobs")
async def jobs_add(req: NewJob):
    try:
        job = await scheduler.add_job(store.db, req.name, req.cron,
                                      {"agent": req.agent, "task": req.task or req.name,
                                       "approve": req.approve})
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, **job}


@app.post("/api/jobs/{job_id}/toggle")
async def jobs_toggle(job_id: str, on: bool = True):
    return {"ok": await scheduler.set_job(store.db, job_id, on)}


@app.delete("/api/jobs/{job_id}")
async def jobs_remove(job_id: str):
    return {"ok": await scheduler.remove_job(store.db, job_id)}


class Remind(BaseModel):
    when: str
    text: str = "reminder"


@app.post("/api/remind")
async def remind(req: Remind):
    """'kal 4 baje' → a real job plus a notification queued for the phone."""
    ts = scheduler.parse_when(req.when)
    if not ts:
        raise HTTPException(400, "could not read a time in that phrase")
    import time as _t
    lt = _t.localtime(ts)
    cron = f"{lt.tm_min} {lt.tm_hour} {lt.tm_mday} {lt.tm_mon} *"
    job = await scheduler.add_job(store.db, f"remind: {req.text[:60]}", cron,
                                  {"agent": "notify", "task": req.text, "approve": False, "once": True})
    await push.notify(store.db, "ELLA reminder", req.text[:200], tag="remind")
    await push.flush(store.db)
    return {"ok": True, "at": ts, "iso": _t.strftime("%Y-%m-%d %H:%M", lt), **job}


class TriggerIn(BaseModel):
    kind: str
    pattern: str = "*"
    agent: str = "researcher"
    task: str = ""


@app.get("/api/triggers")
async def triggers_list():
    return {"triggers": await scheduler.list_triggers(store.db)}


@app.post("/api/triggers")
async def triggers_add(req: TriggerIn):
    return await scheduler.add_trigger(store.db, req.kind, req.pattern,
                                       {"agent": req.agent, "task": req.task})


class FireIn(BaseModel):
    kind: str
    value: str = ""
    payload: dict[str, Any] = {}


@app.post("/api/triggers/fire")
async def triggers_fire(req: FireIn):
    specs = await scheduler.fire(store.db, req.kind, req.value, req.payload)
    return {"matched": len(specs), "specs": specs}


# ── push ──────────────────────────────────────────────────────────────────

class Subscribe(BaseModel):
    endpoint: str
    p256dh: str = ""
    auth: str = ""


@app.get("/api/push/key")
async def push_key():
    return {"publicKey": await push.public_key(store.db)}


@app.post("/api/push/subscribe")
async def push_subscribe(req: Subscribe):
    return await push.subscribe(store.db, req.endpoint, req.p256dh, req.auth)


@app.delete("/api/push/subscribe")
async def push_unsubscribe(endpoint: str):
    return {"ok": await push.unsubscribe(store.db, endpoint)}


@app.get("/api/push/pending")
async def push_pending():
    return {"items": await push.pending(store.db)}


class AckIn(BaseModel):
    ids: list[int] = []


@app.post("/api/push/ack")
async def push_ack(req: AckIn):
    await push.ack(store.db, req.ids)
    return {"ok": True}


class NotifyIn(BaseModel):
    title: str
    body: str = ""
    tag: str = ""


@app.post("/api/push/notify")
async def push_notify(req: NotifyIn):
    ident = await push.notify(store.db, req.title, req.body, req.tag)
    return {"id": ident, **(await push.flush(store.db))}


# ── helpers: chain and resume ─────────────────────────────────────────────

class ChainIn(BaseModel):
    steps: list[dict[str, str]]
    task: str
    approve: bool = False


@app.post("/api/agents/chain")
async def agent_chain(req: ChainIn):
    return await agents.run_chain(req.steps, req.task, store, approve=req.approve)


class ResumeIn(BaseModel):
    trace: dict[str, Any]
    extra: str = ""
    approve: bool = False


@app.post("/api/agents/resume")
async def agent_resume(req: ResumeIn):
    out = await agents.resume(req.trace, store, extra=req.extra, approve=req.approve)
    if out.get("status") == "error":
        raise HTTPException(400, out.get("error", "resume error"))
    return out


# ── her hands on this computer ────────────────────────────────────────────

def _pc_refuse(request: Request) -> None:
    """PC control is a local privilege: loopback, or a paired token.

    Without this, anyone who can reach the port could type into the machine.
    ELLA_PC_TOKEN pairs a phone; anything else that is not 127.0.0.1 is refused.
    """
    token = os.environ.get("ELLA_PC_TOKEN", "").strip()
    if token and request.headers.get("x-ella-pc") == token:
        return
    host = (request.client.host if request.client else "") or ""
    if host in ("127.0.0.1", "::1", "localhost", "testclient"):
        return
    raise HTTPException(403, "PC control is only open to this machine (set ELLA_PC_TOKEN to pair another)")


class PcIntentIn(BaseModel):
    text: str = ""
    run: bool = True


class PcRunIn(BaseModel):
    action: str
    args: dict[str, Any] = {}
    confirm: bool = False


class PcApproveIn(BaseModel):
    id: str
    allow: bool = True
    remember: bool = False


class PcAllowIn(BaseModel):
    action: str
    on: bool = True


@app.get("/api/pc/status")
async def pc_status(request: Request):
    _pc_refuse(request)
    return pc.status()


@app.get("/api/adv")
async def adv_catalog():
    return {"count": len(advanced.CAPS), "groups": advanced.by_group(),
            "capabilities": advanced.catalog()}


class AdvCall(BaseModel):
    args: dict[str, Any] = {}


@app.post("/api/adv/{name}")
async def adv_run(name: str, req: AdvCall):
    if name not in advanced.CAPS:
        raise HTTPException(404, f"unknown capability: {name}")
    try:
        return advanced.run(name, req.args)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/pc/capabilities")
async def pc_capabilities(request: Request):
    _pc_refuse(request)
    return {"platform": pc.SYSTEM, "groups": pc.groups(), "actions": pc.catalog(),
            "always": pc._policy().get("always") or []}


@app.post("/api/pc/intent")
async def pc_intent(req: PcIntentIn, request: Request):
    _pc_refuse(request)
    hit = pcintent.interpret(req.text)
    if not hit:
        return {"matched": False, "text": req.text}
    if not req.run or hit["needsConfirm"]:
        pending = pc.preview(hit["action"], hit["args"])
        return {"matched": True, **hit, "pending": pending.get("id"),
                "spoken": pending.get("spoken") or hit["spoken"]}
    try:
        result = await pc.run(hit["action"], hit["args"])
    except pc.NeedsPermission as need:
        return {"matched": True, **hit, "pending": need.pending["id"], "spoken": need.pending["spoken"]}
    return {"matched": True, **hit, "result": result.as_dict(),
            "spoken": result.spoken or hit["spoken"]}


@app.post("/api/pc/run")
async def pc_run(req: PcRunIn, request: Request):
    _pc_refuse(request)
    if req.action not in pc.REGISTRY:
        raise HTTPException(404, f"unknown action {req.action}")
    try:
        result = await pc.run(req.action, req.args, approved=req.confirm)
    except pc.NeedsPermission as need:
        return {"ok": False, "needsConfirm": True, "pending": need.pending["id"],
                "spoken": need.pending["spoken"], "action": req.action}
    return {**result.as_dict(), "needsConfirm": False}


@app.post("/api/pc/approve")
async def pc_approve(req: PcApproveIn, request: Request):
    _pc_refuse(request)
    result = await pc.approve(req.id, req.allow, req.remember)
    return {**result.as_dict(), "always": pc._policy().get("always") or []}


@app.post("/api/pc/allow")
async def pc_allow(req: PcAllowIn, request: Request):
    _pc_refuse(request)
    return {"always": pc.allow_always(req.action, req.on)}


@app.get("/api/pc/audit")
async def pc_audit(request: Request, limit: int = 40):
    _pc_refuse(request)
    return {"entries": pc.audit(max(1, min(200, limit)))}


@app.get("/api/pc/timers")
async def pc_timers(request: Request):
    _pc_refuse(request)
    return {"timers": pc.timers()}


@app.get("/web")
async def web_alias():
    """The HUD used to be reachable at /web; keep the old bookmark working."""
    return RedirectResponse("/", status_code=307)


# ── the chat loop (persona, recall, cache, spend, health) ─────────────────

@app.post("/api/chat")
async def chat_turn(req: ChatRequest):
    text, history = _split_request(req)
    try:
        return await chat.answer(
            store.db, text, history,
            provider=req.provider, temperature=req.temperature,
            use_cache=req.use_cache, use_recall=req.use_recall,
        )
    except chat.ChatError as exc:
        headers = {}
        if exc.extra.get("retry_after"):
            headers["Retry-After"] = str(exc.extra["retry_after"])
        raise HTTPException(exc.status, {"error": exc.message, **exc.extra}, headers=headers)


@app.get("/api/persona")
async def persona_card():
    prompt = persona.build_system_prompt({})
    return {"name": persona.NAME if hasattr(persona, "NAME") else "ELLA",
            "prompt": prompt, "style": persona.style_for()[0], "styles": list(persona.STYLES)}


# ── server-side state: desk layout, settings, memory mirror ───────────────

class StatePut(BaseModel):
    value: Any


@app.get("/api/state")
async def state_namespaces():
    return {"namespaces": await state.namespaces(store.db)}


@app.get("/api/state/{ns}")
async def state_all(ns: str):
    try:
        return {"ns": ns, "keys": await state.all(store.db, ns)}
    except state.StateError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/state/{ns}/{key}")
async def state_get(ns: str, key: str):
    try:
        value = await state.get(store.db, ns, key)
    except state.StateError as exc:
        raise HTTPException(400, str(exc))
    if value is None:
        raise HTTPException(404, "no such key")
    return {"ns": ns, "key": key, "value": value}


@app.put("/api/state/{ns}/{key}")
async def state_put(ns: str, key: str, req: StatePut):
    try:
        return await state.put(store.db, ns, key, req.value)
    except state.StateError as exc:
        raise HTTPException(413 if "too large" in str(exc) else 400, str(exc))


@app.delete("/api/state/{ns}/{key}")
async def state_drop(ns: str, key: str):
    try:
        return {"deleted": await state.drop(store.db, ns, key)}
    except state.StateError as exc:
        raise HTTPException(400, str(exc))


# ── the static app, served by this server so /api is same-origin ──────────

APP_FILES = {"app": "index.html"}


@app.get("/app")
async def static_app():
    page = ROOT / "index.html"
    if not page.exists():
        raise HTTPException(404, "index.html missing")
    return FileResponse(page)


@app.get("/sw.js")
async def service_worker():
    worker = ROOT / "sw.js"
    if not worker.exists():
        raise HTTPException(404, "sw.js missing")
    return FileResponse(worker, media_type="application/javascript")


@app.get("/manifest.webmanifest")
async def manifest():
    return FileResponse(ROOT / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/selftest")
async def selftest_page():
    """The microphone half of the diagnosis, which only a browser can run."""
    page = ROOT / "selftest.html"
    if not page.exists():
        raise HTTPException(404, "selftest.html missing")
    return FileResponse(page, media_type="text/html")


for _sub in ("js", "css", "icons", "assets"):
    _dir = ROOT / _sub
    if _dir.exists():
        app.mount(f"/{_sub}", StaticFiles(directory=str(_dir)), name=_sub)


if WEB_DIST.exists():
    app.mount("/hud", StaticFiles(directory=str(WEB_DIST), html=True), name="hud")
    if os.environ.get("ELLA_SERVE_DIST") == "1":
        app.mount("/", StaticFiles(directory=str(WEB_DIST), html=True), name="spa")


@app.get("/")
async def root():
    page = ROOT / "index.html"
    if page.exists():
        return FileResponse(page)
    if WEB_DIST.exists():
        return RedirectResponse("/hud/")
    return JSONResponse({"ella": "hud", "build": "web/dist missing — run npm --prefix web run build"})
