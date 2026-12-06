import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Frame, HistoryItem, ResearchJob, ViewState, BlocksPayload, Block, uid } from "./protocol";

export type Conn = "connecting" | "open" | "resuming" | "closed";

export type Notice = { id: string; text: string; level: "info" | "warn" | "error" };

type State = {
  view: ViewState;
  blocks: Block[];
  title: string;
  reportId: string | null;
  job: ResearchJob | null;
  history: HistoryItem[];
  notices: Notice[];
  speech: string;
  speechSeq: number;
  style: string;
  name: string;
  llm: boolean | null;
};

const initial: State = {
  view: { mode: "idle", report_id: null, notes_open: false, camera: false, camera_source: "default", screen: "primary", muted: false },
  blocks: [],
  title: "",
  reportId: null,
  job: null,
  history: [],
  notices: [],
  speech: "",
  speechSeq: 0,
  style: "night",
  name: "ELLA",
  llm: null,
};

const SESSION_KEY = "ella.hud.session.v1";
const SEQ_KEY = "ella.hud.seq.v1";

function wsUrl(): string {
  // Dev override: ?backend=8000 points the HUD at a backend on another port,
  // which is how the static preview and the phone reach the running server.
  const override = new URLSearchParams(location.search).get("backend");
  const proto = location.protocol === "https:" ? "wss" : "ws";
  if (override) return `${proto}://${location.hostname}:${override}/ws`;
  return `${proto}://${location.host}/ws`;
}

export function useElla() {
  const [state, setState] = useState<State>(initial);
  const [conn, setConn] = useState<Conn>("connecting");
  const [session] = useState(() => localStorage.getItem(SESSION_KEY) || uid(8));
  const ws = useRef<WebSocket | null>(null);
  const lastSeq = useRef<number>(Number(localStorage.getItem(SEQ_KEY) || 0));
  const seen = useRef<Set<string>>(new Set());
  const retry = useRef(0);
  const closedByUs = useRef(false);
  const pending = useRef<string[]>([]);
  const lastQueuedNote = useRef(0);
  const listeners = useRef<((s: State) => void)[]>([]);
  const stateRef = useRef<State>(initial);

  useEffect(() => { localStorage.setItem(SESSION_KEY, session); }, [session]);
  useEffect(() => { listeners.current.forEach((l) => l(state)); stateRef.current = state; }, [state]);

  const update = useCallback((fn: (s: State) => State) => setState((s) => fn(s)), []);

  const note = useCallback((text: string, level: Notice["level"] = "info") => {
    const id = uid(6);
    update((s) => ({ ...s, notices: [...s.notices.slice(-3), { id, text, level }] }));
    window.setTimeout(() => update((s) => ({ ...s, notices: s.notices.filter((n) => n.id !== id) })), 8000);
  }, [update]);

  const handle = useCallback((raw: Record<string, unknown>) => {
    const parsed = Frame.safeParse(raw);
    if (!parsed.success) return;
    const f = parsed.data;
    if (f.seq != null) {
      if (f.seq <= lastSeq.current) return; // already applied
      lastSeq.current = f.seq;
      localStorage.setItem(SEQ_KEY, String(f.seq));
    }
    if (f.id) {
      if (seen.current.has(f.id)) return;
      seen.current.add(f.id);
      if (seen.current.size > 4000) seen.current = new Set([...seen.current].slice(-2000));
    }
    const p = f.payload as Record<string, any>;
    switch (f.type) {
      case "ready": {
        const serverHead = Number(p.head_seq ?? 0);
        if (serverHead < lastSeq.current) {
          lastSeq.current = serverHead;
          localStorage.setItem(SEQ_KEY, String(serverHead));
          seen.current.clear();
        }
        update((s) => ({
          ...s,
          name: p.name ?? s.name,
          style: p.style ?? s.style,
          llm: !!p.llm,
          view: ViewState.parse(p.view ?? s.view),
        }));
        setConn("open");
        retry.current = 0;
        break;
      }
      case "state":
        update((s) => ({ ...s, view: ViewState.parse(p.view ?? s.view) }));
        break;
      case "hud.blocks": {
        const bp = BlocksPayload.safeParse(p);
        if (!bp.success) { note("A block payload failed validation and was dropped.", "error"); break; }
        update((s) => ({
          ...s,
          blocks: bp.data.blocks,
          title: bp.data.title,
          reportId: bp.data.report_id,
          view: { ...s.view, mode: "workspace", report_id: bp.data.report_id },
        }));
        break;
      }
      case "research.progress":
      case "research.started": {
        const r = ResearchJob.safeParse(p.job);
        if (r.success) update((s) => ({ ...s, job: r.data, view: { ...s.view, mode: "workspace" } }));
        break;
      }
      case "research.done": {
        const r = ResearchJob.safeParse(p.job);
        const bp = BlocksPayload.safeParse(p.report);
        update((s) => ({
          ...s,
          job: r.success ? r.data : s.job,
          blocks: bp.success ? bp.data.blocks : s.blocks,
          title: bp.success ? bp.data.title : s.title,
          reportId: bp.success ? bp.data.report_id : s.reportId,
          view: { ...s.view, mode: "workspace", notes_open: true, report_id: bp.success ? bp.data.report_id : s.view.report_id },
        }));
        break;
      }
      case "assistant.speech":
        update((s) => ({
          ...s,
          speech: String(p.text ?? ""),
          speechSeq: s.speechSeq + 1,
          style: String(p.style ?? s.style),
        }));
        break;
      case "history.list": {
        const items = Array.isArray(p.items) ? p.items : [];
        update((s) => ({ ...s, history: items.map((i: any) => HistoryItem.parse(i)) }));
        break;
      }
      case "notice":
        note(String(p.text ?? ""), (p.level as Notice["level"]) ?? "info");
        break;
      case "error":
        note(`${p.code ?? "error"}: ${p.message ?? ""}`, "error");
        break;
      case "ping":
        send({ type: "pong", payload: {} });
        break;
      case "tool.result":
        note(`TOOL ${p.status ?? "ERR"} · ${p.ms} ms`, p.ok ? "info" : "warn");
        break;
    }
  }, [note, update]); // send is stable; referenced lazily

  const send = useCallback((f: { type: string; payload?: Record<string, unknown>; id?: string }) => {
    const msg = JSON.stringify({ v: 1, id: f.id ?? uid(8), type: f.type, payload: f.payload ?? {} });
    const sock = ws.current;
    if (sock?.readyState === WebSocket.OPEN) {
      sock.send(msg);
      return;
    }
    pending.current.push(msg);
    /* A message typed while the socket is down used to vanish without a word —
       which reads exactly like "she ignored me". Say it, once. */
    if (f.type === "user_message" && Date.now() - lastQueuedNote.current > 6000) {
      lastQueuedNote.current = Date.now();
      note("not connected to the server — your message is queued and goes the moment it reconnects", "warn");
    }
  }, [note]);

  const connect = useCallback(() => {
    if (closedByUs.current) return;
    setConn((c) => (c === "closed" ? "resuming" : c));
    const sock = new WebSocket(wsUrl());
    ws.current = sock;
    sock.onopen = () => {
      sock.send(JSON.stringify({
        v: 1, id: uid(6).replace(/-/g, ""), type: "hello",
        payload: { session, last_seq: lastSeq.current },
      }));
      const q = pending.current.splice(0);
      q.forEach((m) => sock.send(m));
    };
    sock.onmessage = (ev) => {
      try { handle(JSON.parse(ev.data)); } catch { /* malformed frame is ignored, never thrown */ }
    };
    sock.onclose = () => {
      if (closedByUs.current) return;
      setConn("closed");
      const n = Math.min(retry.current++, 6);
      const delay = Math.min(8000, 400 * 2 ** n) * (0.7 + Math.random() * 0.6);
      window.setTimeout(connect, delay);
    };
    sock.onerror = () => sock.close();
  }, [handle, session]);

  const refreshHealth = useCallback(async () => {
    try {
      const r = await fetch("/healthz", { cache: "no-store" });
      if (!r.ok) return;
      const h = (await r.json()) as { llm?: boolean };
      if (typeof h.llm === "boolean") {
        update((s) => ({ ...s, llm: h.llm! }));
      }
    } catch {
      /* keep current state on transient poll error */
    }
  }, [update]);

  useEffect(() => {
    closedByUs.current = false;
    void refreshHealth();
    connect();
    const beat = window.setInterval(() => {
      if (ws.current?.readyState === WebSocket.OPEN) send({ type: "ping" });
    }, 20000);
    return () => { closedByUs.current = true; window.clearInterval(beat); ws.current?.close(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const pendingTurnRef = useRef<{ timer: number; settled: boolean } | null>(null);

  const settlePendingTurn = useCallback(() => {
    if (pendingTurnRef.current) {
      window.clearTimeout(pendingTurnRef.current.timer);
      pendingTurnRef.current.settled = true;
      pendingTurnRef.current = null;
    }
  }, []);

  useEffect(() => {
    settlePendingTurn();
  }, [state.speechSeq, settlePendingTurn]);

  const askHttpFallback = useCallback(async (text: string, webMode: "auto" | "always" | "off") => {
    try {
      const r = await fetch("/api/chat", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ text, webMode }),
      });
      const j = (await r.json().catch(() => ({}))) as { text?: string; error?: string; provider?: string };
      if (!r.ok || !j.text) {
        note(j.error || `chat failed (${r.status})`, "error");
        return;
      }
      update((s) => ({
        ...s,
        llm: j.provider && j.provider !== "local" ? true : s.llm,
        speech: j.text!,
        speechSeq: s.speechSeq + 1,
      }));
    } catch {
      note("could not reach the brain server — check your connection and try again", "error");
    }
  }, [note, update]);

  const api = useMemo(() => ({
    ask: (text: string, webMode: "auto" | "always" | "off" = "auto") => {
      const trimmed = text.trim();
      if (!trimmed) return;
      settlePendingTurn();
      if (ws.current?.readyState === WebSocket.OPEN) {
        send({ type: "user_message", payload: { text: trimmed, webMode } });
        const token = {
          settled: false,
          timer: window.setTimeout(() => {
            if (!token.settled) {
              token.settled = true;
              pendingTurnRef.current = null;
              void askHttpFallback(trimmed, webMode);
            }
          }, 13_000),
        };
        pendingTurnRef.current = token;
      } else {
        void askHttpFallback(trimmed, webMode);
      }
    },
    refreshHealth,
    research: (topic: string, version = 1) => send({ type: "research.start", payload: { topic, version } }),
    cancelResearch: () => send({ type: "research.cancel", payload: {} }),
    setView: (patch: Partial<ViewState>) => send({ type: "view", payload: patch }),
    clearView: () => { send({ type: "view", payload: { mode: "idle", notes_open: false, report_id: null } }); update((s) => ({ ...s, blocks: [], title: "", reportId: null, job: null })); },
    history: (query = "") => send({ type: "history.list", payload: { query } }),
    openReport: (id: string) => send({ type: "history.open", payload: { id } }),
    deleteReport: (id: string) => send({ type: "history.delete", payload: { id } }),
    runTool: (req: Record<string, unknown>) => send({ type: "tool.execute", payload: req }),
    preflight: (req: Record<string, unknown>) => send({ type: "tool.preflight", payload: req }),
    telemetry: (levelDb: number, peakDb: number, muted: boolean) =>
      send({ type: "telemetry", payload: { level_db: levelDb, peak_db: peakDb, muted } }),
    test: () => {
      send({ type: "research.start", payload: { topic: "self test " + Date.now() } });
    },
  }), [askHttpFallback, refreshHealth, send, settlePendingTurn, update]);

  return { state, conn, api, note };
}
