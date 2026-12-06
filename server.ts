import express from "express";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { WebSocket, WebSocketServer } from "ws";
import { agentCatalog, runAgent } from "./server-lib/agents.ts";
import { callConnector, connectorCatalog, testConnector } from "./server-lib/connectors.ts";
import { isKnownKey, keyCatalog, keyValue, loadKeys, setKeyValue } from "./server-lib/keys.ts";
import { buildSystemPrompt, NAME, spokenShort, styleFor } from "./server-lib/persona.ts";
import { BY_ID, catalog as providerCatalog, chat, configured as llmConfigured, getGoogleKey, parseJson, status as providerStatus } from "./server-lib/providers.ts";
import { ResearchManager } from "./server-lib/research.ts";
import { Store } from "./server-lib/store.ts";
import { sttStatus, transcribeAudio } from "./server-lib/stt.ts";
import { listVoices, metrics as ttsMetrics, status as ttsStatus, synthesize, testElevenLabs, testGeminiTts } from "./server-lib/tts.ts";
import { buildLiveWebContext, groundedGeminiAnswer, liveSearch, needsLiveWeb, type WebMode } from "./server-lib/web.ts";
import { buildWindowsInstallerZip } from "./server-lib/installer.ts";
import { listEditableFiles, listUpgrades, proposeAndApplyUpgrade, revertUpgrade } from "./server-lib/selfUpgrade.ts";

const ROOT = process.cwd();
const WEB_DIST = path.join(ROOT, "web", "dist");
const PORT = Number(process.env.PORT) || 3000;
const HOST = "0.0.0.0";

loadKeys();
const store = new Store();
store.open();
const research = new ResearchManager(store);

type ViewState = {
  mode: "idle" | "workspace";
  report_id: string | null;
  notes_open: boolean;
  camera: boolean;
  camera_source: string;
  screen: string;
  muted: boolean;
};

const views = new Map<string, ViewState>();
const telemetryMap = new Map<string, Record<string, unknown>>();
const sessionSockets = new Map<string, Set<WebSocket>>();
const sessionTurnGen = new Map<string, number>();

function viewOf(session: string): ViewState {
  let v = views.get(session);
  if (!v) {
    v = {
      mode: "idle",
      report_id: null,
      notes_open: false,
      camera: false,
      camera_source: "default",
      screen: "primary",
      muted: false,
    };
    views.set(session, v);
  }
  return v;
}

function publishFrame(session: string, frame: Record<string, unknown>) {
  const conns = sessionSockets.get(session);
  if (!conns) return;
  const raw = JSON.stringify(frame);
  for (const ws of conns) {
    if (ws.readyState === WebSocket.OPEN) {
      ws.send(raw);
    }
  }
}

function broadcastReadyRefresh() {
  for (const [session, conns] of sessionSockets.entries()) {
    const [style] = styleFor();
    const frame = {
      v: 1,
      id: Math.random().toString(16).slice(2, 12),
      seq: null,
      ts: Date.now() / 1000,
      type: "ready",
      session,
      payload: {
        head_seq: store.headSeq(session),
        replayed: 0,
        protocol: 1,
        view: viewOf(session),
        style,
        name: NAME,
        llm: llmConfigured(),
        limits: { queue: 256, per_session: 4 },
      },
    };
    const raw = JSON.stringify(frame);
    for (const ws of conns) {
      if (ws.readyState === WebSocket.OPEN) ws.send(raw);
    }
  }
}

function emitFactory(session: string) {
  return (event: Record<string, unknown>) => {
    const { type, ...rest } = event;
    const frame = store.appendEvent(session, String(type || "notice"), rest);
    publishFrame(session, frame);
  };
}

function publishState(session: string) {
  const frame = store.appendEvent(session, "state", {
    view: viewOf(session),
    telemetry: telemetryMap.get(session) ?? {},
  });
  publishFrame(session, frame);
}

function openLibrary(session: string, query: string) {
  const hits = query ? store.listReports({ query, limit: 20 }) : store.listReports({ session, limit: 20 });
  if (!hits.length) {
    const v = viewOf(session);
    v.mode = "idle";
    publishFrame(session, store.appendEvent(session, "notice", { level: "info", text: `Nothing saved on “${query}” yet.` }));
    publishState(session);
    return;
  }
  const latest = hits[0];
  const v = viewOf(session);
  v.mode = "workspace";
  v.report_id = latest.id;
  v.notes_open = true;
  publishFrame(
    session,
    store.appendEvent(session, "hud.blocks", {
      report_id: latest.id,
      title: latest.topic,
      blocks: latest.blocks,
      spoken: latest.spoken,
    })
  );
  publishFrame(
    session,
    store.appendEvent(session, "history.list", {
      query,
      items: hits.map((h) => ({ id: h.id, topic: h.topic, updated_at: h.updated_at, status: h.status, kind: h.kind })),
    })
  );
  publishState(session);
}

function fallbackConversationalReply(text: string): string | null {
  const low = text.toLowerCase().trim();
  if (/^(hi|hello|hey|yo|ella|helo|hii+|assalam|salam|namaste)\b/.test(low)) {
    return "Hey boss, I'm right here and listening. Talk to me or say research followed by a topic.";
  }
  if (/(how are you|kaisi ho|kya haal|kaise ho|how r u|what'?s up|sup\b)/.test(low)) {
    return "All systems steady, boss. I'm online and ready whenever you want to talk or dig into something.";
  }
  if (/(can you hear me|sun rahi|awaz aa rahi|baat karo|talk to me|speak)/.test(low)) {
    return "Loud and clear, boss. I can hear you now — what's on your mind?";
  }
  if (/(who are you|tum kaun|what is your name|your name)/.test(low)) {
    return "I'm ELLA, your voice and HUD assistant. Ask me to research topics, check systems, or talk things through.";
  }
  if (/(what time|time kya|current time|date today|aaj ki date)/.test(low)) {
    const now = new Date();
    return `It's ${now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} on ${now.toLocaleDateString()}.`;
  }
  if (/(thank|shukriya|thanks)/.test(low)) {
    return "Anytime, boss.";
  }
  if (/(bye|goodbye|allah hafiz|khuda hafiz|good night|good morning)/.test(low)) {
    return "Catch you soon, boss. Just hit the mic whenever you need me.";
  }
  return null;
}

function sanitizeBlock(b: Record<string, unknown>, idx: number): Record<string, unknown> | null {
  const id = String(b.id || `b-${idx}`);
  const span = typeof b.span === "number" ? Math.max(1, Math.min(4, Math.round(b.span))) : 2;
  const type = String(b.type || "");
  if (type === "markdown_note") {
    const tone = b.tone === "crimson" || b.tone === "cyan" || b.tone === "neutral" ? b.tone : "cyan";
    const body = Array.isArray(b.body) ? b.body.map((x) => String(x)).filter(Boolean) : [];
    return { id, span, type, title: String(b.title || "NOTE"), body, tone };
  }
  if (type === "metric_kpi") {
    return {
      id, span, type,
      label: String(b.label || "METRIC"),
      value: String(b.value ?? ""),
      unit: String(b.unit || ""),
      context: String(b.context || ""),
    };
  }
  if (type === "bar_chart" && Array.isArray(b.bars)) {
    return {
      id, span, type,
      title: String(b.title || "CHART"),
      bars: b.bars.map((r: any) => ({ label: String(r?.label || ""), value: Number(r?.value || 0) })),
      x_label: String(b.x_label || ""),
      y_label: String(b.y_label || ""),
      footnote: String(b.footnote || ""),
    };
  }
  if (type === "code_payload") {
    return {
      id, span, type,
      title: String(b.title || "CODE"),
      language: String(b.language || "text"),
      code: String(b.code || ""),
      caption: String(b.caption || ""),
    };
  }
  if (type === "notes_rail") {
    return {
      id, span, type,
      title: String(b.title || "SOURCES"),
      notes: Array.isArray(b.notes) ? b.notes.map((x) => String(x)) : [],
      sources: Array.isArray(b.sources)
        ? b.sources.map((s: any, i: number) => ({
            n: Number(s?.n || i + 1),
            title: String(s?.title || s?.url || "Source"),
            url: String(s?.url || ""),
            domain: String(s?.domain || ""),
          }))
        : [],
    };
  }
  return null;
}

async function handleUserMessage(session: string, rawText: string, webMode: WebMode = "auto") {
  const emit = emitFactory(session);
  const text = rawText.trim().slice(0, 2000);
  if (!text) return;

  const turnId = (sessionTurnGen.get(session) ?? 0) + 1;
  sessionTurnGen.set(session, turnId);
  const isStale = () => sessionTurnGen.get(session) !== turnId;

  const [style] = styleFor();
  const hits = store.searchContext(text, 3);
  const recent = store.listReports({ session, limit: 5 });

  const recall = /(pull up|recall|show me|open|what do you have|everything).*(on|about)\s+(.+)/i.exec(text);
  if (recall) {
    const topic = recall[3].replace(/[ ?.!]+$/, "").trim();
    openLibrary(session, topic);
    emit({ type: "assistant.speech", text: `Pulling up everything I have on ${topic}, boss.`, style });
    return;
  }

  const upgradeIntent =
    /^(?:ella\s+)?(?:self[- ]?upgrade|upgrade yourself|upgrade your (?:own )?code|modify your code|khud ko upgrade|apne code ko upgrade|apne code mein)\b[:\s-]*(.*)$/i.exec(text) ||
    /(?:apne aap ko|khud ko|yourself)\s+upgrade\s+(?:karo|krdo|kar do|to|for)\s+(.+)$/i.exec(text);
  if (upgradeIntent) {
    const goal = (upgradeIntent[1] || text).trim();
    store.pushHistory(session, "user", text);
    emit({ type: "notice", level: "info", text: `Self-upgrade started: ${goal.slice(0, 80)}…` });
    try {
      const rec = await proposeAndApplyUpgrade(goal);
      if (isStale()) return;
      const ok = rec.status === "applied";
      const spoken = ok
        ? `Upgrade complete, boss. ${rec.summary}${rec.needs_restart ? " Restart server or refresh to load backend changes." : " Refresh the browser to use the update."}`
        : `Self-upgrade safely rolled back: ${rec.error || rec.verify_output.slice(0, 140)}`;
      store.pushHistory(session, "assistant", spoken);
      emit({ type: "assistant.speech", text: spoken, style });
      emit({
        type: "hud.blocks",
        report_id: rec.id,
        title: `SELF-UPGRADE // ${rec.status.toUpperCase()}`,
        spoken,
        blocks: [
          {
            id: "upgrade-summary",
            type: "markdown_note",
            span: 3,
            tone: ok ? "cyan" : "crimson",
            title: `${rec.id} · ${rec.status.toUpperCase()}`,
            body: [rec.summary, `Files: ${rec.files.join(", ") || "none"}`, `Verify: ${rec.verify_output}`],
          },
        ],
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      emit({ type: "notice", level: "error", text: `Self-upgrade error: ${msg}` });
      emit({ type: "assistant.speech", text: `Self-upgrade couldn't run: ${msg}`, style });
    }
    return;
  }

  store.pushHistory(session, "user", text);
  const useWeb = needsLiveWeb(text, webMode);

  if (llmConfigured()) {
    const system =
      buildSystemPrompt({
        recent_reports: recent,
        library_hits: hits,
        user_name: process.env.ELLA_USER_NAME || "",
        locale: "English or Roman Urdu/Hinglish matching the user",
      }) + `\n\nCurrent UTC date/time: ${new Date().toUTCString()}.`;

    const history = store.getHistory(session).slice(0, -1).slice(-10);

    // 1. If live web is needed and Google AI Studio (Gemini) is available, use Google Search Grounding first
    if (useWeb && getGoogleKey()) {
      const grounded = await groundedGeminiAnswer(text, system, history);
      if (isStale()) return;
      if (grounded && grounded.text) {
        const spoken = spokenShort(grounded.text);
        store.pushHistory(session, "assistant", spoken);
        emit({ type: "assistant.speech", text: spoken, style });
        const blocks: Record<string, unknown>[] = [
          {
            id: "web-answer",
            type: "markdown_note",
            span: grounded.sources.length ? 3 : 4,
            tone: "cyan",
            title: "LIVE INTERNET // VERIFIED",
            body: [grounded.text.slice(0, 800)],
          },
        ];
        if (grounded.sources.length) {
          blocks.push({
            id: "web-sources",
            type: "notes_rail",
            span: 1,
            title: "SOURCES",
            notes: grounded.queries.slice(0, 4).map((q) => `Search: ${q}`),
            sources: grounded.sources,
          });
        }
        emit({
          type: "hud.blocks",
          report_id: "web-" + Math.random().toString(16).slice(2, 10),
          title: `LIVE // ${text.slice(0, 50)}`,
          blocks,
          spoken,
        });
        return;
      }
    }

    // 2. Gather real-time internet search + live weather/FX/crypto + page excerpts when needed
    const live = useWeb ? await buildLiveWebContext(text) : null;
    if (isStale()) return;
    const liveAddon =
      live && (live.facts.length > 0 || live.results.length > 0)
        ? `\n\nLIVE INTERNET CONTEXT (verified just now — use ONLY these current numbers, dates, and facts, never guess or fall back to stale training data):\n${live.summaryText.slice(0, 9000)}`
        : "";

    const reply = await chat(
      [
        { role: "system", content: system },
        ...history,
        {
          role: "user",
          content:
            text +
            liveAddon +
            `\n\nReply as JSON {"spoken": "1-3 natural sentences", "blocks": [ ...optional HUD blocks... ]}. ` +
            `Block types: markdown_note{id,span,title,body[],tone}, metric_kpi{id,span,label,value,context}, ` +
            `bar_chart{id,span,title,bars[{label,value}]}, code_payload{id,span,title,language,code}, ` +
            `notes_rail{id,span,title,notes[],sources[]}. Leave blocks as [] for normal voice conversation.`,
        },
      ],
      { jsonMode: true }
    );

    if (isStale()) return;
    if (reply && reply.text) {
      const parsed = parseJson(reply.text);
      const spokenRaw = parsed && typeof parsed.spoken === "string" && parsed.spoken.trim()
        ? parsed.spoken
        : reply.text;
      const spoken = spokenShort(spokenRaw);
      store.pushHistory(session, "assistant", spoken);
      emit({ type: "assistant.speech", text: spoken, style });

      const cleanBlocks = (parsed && Array.isArray(parsed.blocks) ? parsed.blocks : [])
        .filter((b): b is Record<string, unknown> => Boolean(b && typeof b === "object"))
        .map((b, idx) => sanitizeBlock(b, idx))
        .filter((b): b is Record<string, unknown> => Boolean(b));

      if (live && live.sources.length > 0) {
        if (!cleanBlocks.some((b) => b.type === "markdown_note")) {
          cleanBlocks.unshift({
            id: "web-summary",
            type: "markdown_note",
            span: 3,
            tone: "cyan",
            title: "LIVE INTERNET // VERIFIED",
            body: [...live.facts.slice(0, 3), spoken].filter(Boolean),
          });
        }
        if (!cleanBlocks.some((b) => b.type === "notes_rail")) {
          cleanBlocks.push({
            id: "web-sources",
            type: "notes_rail",
            span: 1,
            title: "SOURCES",
            notes: live.facts.slice(0, 3),
            sources: live.sources,
          });
        }
      }

      if (cleanBlocks.length > 0) {
        emit({
          type: "hud.blocks",
          report_id: "chat-" + Math.random().toString(16).slice(2, 10),
          title: live ? `LIVE // ${text.slice(0, 50)}` : text.slice(0, 60),
          blocks: cleanBlocks,
          spoken,
        });
      }
      return;
    }

    const reason = reply?.attempts?.join(" · ") || "brain provider unreachable";
    emit({ type: "notice", level: "warn", text: `Brain error: ${reason}` });
    emit({ type: "assistant.speech", text: "My brain key didn't answer just now, boss. Check Systems and Keys.", style });
    return;
  }

  // No LLM key set: check live internet directly if factual/web query!
  if (useWeb) {
    const live = await buildLiveWebContext(text);
    if (isStale()) return;
    if (live.facts.length > 0 || live.results.length > 0) {
      const spoken = spokenShort(
        live.facts[0] || `${live.results[0].title}${live.results[0].snippet ? `. ${live.results[0].snippet}` : ""}`
      );
      store.pushHistory(session, "assistant", spoken);
      emit({ type: "assistant.speech", text: spoken, style });
      emit({
        type: "hud.blocks",
        report_id: "web-" + Math.random().toString(16).slice(2, 10),
        title: `LIVE // ${text.slice(0, 50)}`,
        spoken,
        blocks: [
          {
            id: "web-facts",
            type: "markdown_note",
            span: 3,
            tone: "cyan",
            title: "LIVE INTERNET RESULTS",
            body: [
              ...live.facts,
              ...live.results.slice(0, 4).map((r) => `${r.title}${r.snippet ? ` — ${r.snippet.slice(0, 160)}` : ""}`),
            ].slice(0, 6),
          },
          {
            id: "web-sources",
            type: "notes_rail",
            span: 1,
            title: "SOURCES",
            notes: [],
            sources: live.sources,
          },
        ],
      });
      return;
    }
  }

  // No LLM key set: respond conversationally & honestly
  const smallTalk = fallbackConversationalReply(text);
  if (smallTalk) {
    store.pushHistory(session, "assistant", smallTalk);
    emit({ type: "assistant.speech", text: smallTalk, style });
    return;
  }

  if (hits.length > 0) {
    const blocks = hits.map((h, i) => ({
      id: `hit-${i}`,
      type: "markdown_note",
      span: 2,
      tone: "cyan",
      title: h.topic.slice(0, 90),
      body: [(h.summary || "saved earlier this session").slice(0, 240)],
    }));
    emit({
      type: "hud.blocks",
      report_id: hits[0].id,
      title: `LIBRARY // ${text.slice(0, 40)}`,
      spoken: "",
      blocks,
    });
    const spoken = `Found ${hits.length} saved report${hits.length !== 1 ? "s" : ""}. On the board.`;
    emit({ type: "assistant.speech", text: spoken, style });
    return;
  }

  emit({
    type: "notice",
    level: "info",
    text: "No brain key set yet — open SYSTEMS › KEYS to add Gemini/OpenAI/Claude, or say 'research <topic>'.",
  });
  emit({
    type: "assistant.speech",
    text: "I hear you, boss, but my full brain isn't connected yet. Open Systems Keys for a Gemini or OpenAI key, or say research followed by a topic.",
    style,
  });
}

async function handleWsFrame(session: string, ws: WebSocket, raw: Record<string, unknown>) {
  const kind = String(raw.type || "");
  const payload = (raw.payload && typeof raw.payload === "object" ? raw.payload : {}) as Record<string, unknown>;
  const emit = emitFactory(session);

  if (kind === "ping") {
    ws.send(JSON.stringify({ v: 1, id: Math.random().toString(16).slice(2, 12), seq: null, ts: Date.now() / 1000, type: "pong", session, payload: { t: Date.now() / 1000 } }));
    return;
  }
  if (kind === "pong") return;

  if (kind === "user_message") {
    const wm = payload.webMode === "always" || payload.webMode === "off" ? payload.webMode : "auto";
    void handleUserMessage(session, String(payload.text || ""), wm).catch((err) => {
      publishFrame(
        session,
        store.appendEvent(session, "error", {
          code: "handler",
          message: err instanceof Error ? err.message.slice(0, 300) : String(err),
        })
      );
    });
    return;
  }

  if (kind === "research.start") {
    const topic = String(payload.topic || "").trim().slice(0, 300);
    if (!topic) {
      publishFrame(session, store.appendEvent(session, "error", { code: "bad_topic", message: "Empty topic" }));
      return;
    }
    if (research.active.get(session)) research.cancel(session);
    const job = research.start(session, topic, emit, Number(payload.version || 1));
    const v = viewOf(session);
    v.mode = "workspace";
    v.report_id = null;
    publishState(session);
    publishFrame(session, store.appendEvent(session, "research.started", { job: research.info(job) }));
    emit({ type: "assistant.speech", style: styleFor()[0], text: `On it — digging into ${topic.slice(0, 70)}.` });
    return;
  }

  if (kind === "research.cancel") {
    const cancelled = research.cancel(session);
    publishFrame(session, store.appendEvent(session, "notice", { level: "info", text: cancelled ? "Research cancelled." : "Nothing running." }));
    return;
  }

  if (kind === "view") {
    const v = viewOf(session);
    for (const k of ["mode", "notes_open", "camera", "camera_source", "screen", "muted"] as const) {
      if (k in payload) {
        (v as Record<string, unknown>)[k] = payload[k];
      }
    }
    if ("report_id" in payload) {
      v.report_id = payload.report_id ? String(payload.report_id) : null;
    }
    publishState(session);
    return;
  }

  if (kind === "history.list") {
    const query = String(payload.query || "");
    const items = store.listReports({ query, limit: Number(payload.limit || 50) });
    publishFrame(
      session,
      store.appendEvent(session, "history.list", {
        query,
        items: items.map((h) => ({ id: h.id, topic: h.topic, updated_at: h.updated_at, status: h.status, kind: h.kind })),
      })
    );
    return;
  }

  if (kind === "history.open") {
    const rep = store.loadReport(String(payload.id || ""));
    if (!rep) {
      publishFrame(session, store.appendEvent(session, "error", { code: "not_found", message: "No such report" }));
      return;
    }
    const v = viewOf(session);
    v.mode = "workspace";
    v.report_id = rep.id;
    v.notes_open = true;
    publishFrame(
      session,
      store.appendEvent(session, "hud.blocks", {
        report_id: rep.id,
        title: rep.topic,
        blocks: rep.blocks,
        spoken: rep.spoken,
      })
    );
    publishState(session);
    emit({ type: "assistant.speech", style: styleFor()[0], text: `${rep.topic}, boss.` });
    return;
  }

  if (kind === "history.delete") {
    const id = String(payload.id || "");
    const ok = store.deleteReport(id);
    publishFrame(session, store.appendEvent(session, "notice", { level: "info", text: ok ? "Report discarded." : "Already gone." }));
    const v = viewOf(session);
    if (v.report_id === id) {
      v.mode = "idle";
      v.report_id = null;
    }
    publishState(session);
    return;
  }

  if (kind === "telemetry") {
    telemetryMap.set(session, {
      level_db: payload.level_db,
      peak_db: payload.peak_db,
      muted: Boolean(payload.muted),
      ts: Date.now() / 1000,
    });
    return;
  }

  if (kind === "cancel") {
    publishFrame(session, store.appendEvent(session, "notice", { level: "info", text: "Stopped." }));
  }
}

async function startServer() {
  const app = express();
  app.use(express.json({ limit: "4mb" }));

  // ── Health & Status ──
  app.get("/healthz", (_req, res) => {
    res.json({
      ok: true,
      protocol: 1,
      llm: llmConfigured(),
      tts: ttsStatus().providers.some((p) => p.configured),
      stt: sttStatus().configured,
    });
  });

  app.get("/api/stats", (_req, res) => {
    res.json({ sessions: sessionSockets.size });
  });

  app.get("/api/persona", (_req, res) => {
    const [style] = styleFor();
    res.json({ name: NAME, style, styles: ["dawn", "day", "evening", "night"] });
  });

  // ── Providers & Keys ──
  app.get("/api/providers", (_req, res) => {
    res.json({ providers: providerCatalog(), ...providerStatus() });
  });

  app.post("/api/providers/test", async (req, res) => {
    const id = String(req.body?.id || "").trim();
    const answer = await chat([{ role: "user", content: "Reply with the single word: ready" }], { only: id, maxTokens: 16 });
    if (!answer) {
      res.status(400).json({ detail: `${id} is not configured` });
      return;
    }
    if (!answer.text) {
      res.status(502).json({ detail: answer.attempts.join("; ") || "no answer" });
      return;
    }
    res.json({ id, ok: true, ...answer });
  });

  app.get("/api/providers/ledger", (_req, res) => {
    res.json(providerStatus());
  });

  app.get("/api/keys", (_req, res) => {
    res.json(keyCatalog());
  });

  app.post("/api/keys", (req, res) => {
    try {
      const slot = setKeyValue(String(req.body?.name || ""), req.body?.value);
      broadcastReadyRefresh();
      res.json({ ok: true, slot, ...keyCatalog() });
    } catch (err) {
      res.status(400).json({ detail: err instanceof Error ? err.message : String(err) });
    }
  });

  app.post("/api/keys/test", async (req, res) => {
    const name = String(req.body?.name || "").trim();
    if (!isKnownKey(name)) {
      res.status(400).json({ detail: `${name || "(blank)"} is not a key ELLA uses` });
      return;
    }
    if (!keyValue(name)) {
      res.status(400).json({ detail: `${name} is empty` });
      return;
    }
    const prov = [...BY_ID.values()].find((p) => p.key_env === name);
    if (prov) {
      const answer = await chat([{ role: "user", content: "Reply with the single word: ready" }], { only: prov.id, maxTokens: 16 });
      res.json({
        ok: Boolean(answer && answer.text),
        detail: answer?.text || answer?.attempts?.join("; ") || "no answer",
        id: prov.id,
      });
      return;
    }
    if (name === "ELLA_ELEVEN_KEY" || name === "ELLA_ELEVEN_VOICE") {
      res.json(await testElevenLabs(keyValue("ELLA_ELEVEN_VOICE") || undefined));
      return;
    }
    if (name === "ELLA_GEMINI_VOICE") {
      res.json(await testGeminiTts(keyValue("ELLA_GEMINI_VOICE") || undefined));
      return;
    }
    if (name.startsWith("ELLA_MINIMAX")) {
      res.json({ ok: true, detail: "voice key present — pick a voice in TOPBAR › VOICE to test" });
      return;
    }
    const connMatch = connectorCatalog().find((c) => c.env === name);
    if (connMatch) {
      res.json(await testConnector(connMatch.id));
      return;
    }
    res.json({ ok: true, detail: "saved" });
  });

  // ── Connectors & Agents ──
  app.get("/api/connectors", (_req, res) => {
    res.json({ connectors: connectorCatalog() });
  });

  app.post("/api/connectors/:id/test", async (req, res) => {
    res.json(await testConnector(req.params.id));
  });

  app.post("/api/connectors/:id/call", async (req, res) => {
    res.json(await callConnector(req.params.id, String(req.body?.action || ""), req.body?.args ?? {}));
  });

  app.get("/api/agents", (_req, res) => {
    res.json(agentCatalog());
  });

  app.post("/api/agents/run", async (req, res) => {
    const out = await runAgent(String(req.body?.agent || "researcher"), String(req.body?.task || ""), store, Boolean(req.body?.approve));
    res.json(out);
  });

  app.get("/api/agents/traces", (req, res) => {
    res.json({ traces: store.listTraces(Number(req.query.limit || 20)) });
  });

  // ── TTS & STT ──
  app.get("/api/tts/status", (_req, res) => {
    res.json({ ...ttsStatus(), ...ttsMetrics() });
  });

  app.get("/api/tts/voices", async (_req, res) => {
    res.json({ voices: await listVoices() });
  });

  app.post("/api/tts", async (req, res) => {
    try {
      const out = await synthesize(
        String(req.body?.text || ""),
        String(req.body?.style || "night"),
        {
          pace: req.body?.pace,
          pitch: req.body?.pitch,
          intensity: req.body?.intensity,
          breath: req.body?.breath,
          voice: req.body?.voice,
          provider: req.body?.provider,
          emotion: req.body?.emotion,
        },
        req.body?.previous || req.body?.next
          ? { previous: String(req.body?.previous || ""), next: String(req.body?.next || "") }
          : undefined
      );
      res.setHeader("Content-Type", out.mime);
      res.setHeader("X-Ella-Provider", out.provider);
      res.setHeader("Cache-Control", "no-store");
      res.send(out.audio);
    } catch (err) {
      const code = (err as Error & { code?: number }).code || 502;
      res.status(code).json({ ok: false, detail: err instanceof Error ? err.message : String(err) });
    }
  });

  app.get("/api/stt/status", (_req, res) => {
    res.json(sttStatus());
  });

  app.post("/api/stt", express.raw({ type: "*/*", limit: "15mb" }), async (req, res) => {
    try {
      const audio = Buffer.isBuffer(req.body) ? req.body : Buffer.alloc(0);
      const mime = String(req.query.mime || req.headers["content-type"] || "audio/webm");
      const language = String(req.query.language || "");
      const out = await transcribeAudio(audio, mime, language);
      res.json(out);
    } catch (err) {
      const code = (err as Error & { code?: number }).code || 502;
      res.status(code).json({ detail: err instanceof Error ? err.message : String(err) });
    }
  });

  app.get("/api/installer/windows", (_req, res) => {
    try {
      const zip = buildWindowsInstallerZip(ROOT);
      res.setHeader("Content-Type", "application/zip");
      res.setHeader("Content-Disposition", 'attachment; filename="ELLA-Windows-Installer.zip"');
      res.setHeader("Content-Length", String(zip.length));
      res.setHeader("Cache-Control", "no-store");
      res.send(zip);
    } catch (err) {
      res.status(500).json({ detail: err instanceof Error ? err.message : String(err) });
    }
  });

  app.get("/api/search", async (req, res) => {
    const q = String(req.query.q || "").trim();
    if (!q) {
      res.status(400).json({ detail: "missing q" });
      return;
    }
    const out = await liveSearch(q, Number(req.query.limit || 8));
    res.json({ query: q, ...out });
  });

  app.get("/api/upgrade/files", (_req, res) => {
    res.json({ files: listEditableFiles() });
  });

  app.get("/api/upgrade/history", (_req, res) => {
    res.json({ upgrades: listUpgrades() });
  });

  app.post("/api/upgrade/run", async (req, res) => {
    const goal = String(req.body?.goal || "").trim();
    const dryRun = Boolean(req.body?.dryRun);
    if (!goal) {
      res.status(400).json({ detail: "missing upgrade goal" });
      return;
    }
    try {
      const rec = await proposeAndApplyUpgrade(goal, { dryRun });
      res.status(rec.status === "failed" ? 422 : 200).json({ ok: rec.status !== "failed", upgrade: rec });
    } catch (err) {
      res.status(500).json({ ok: false, detail: err instanceof Error ? err.message : String(err) });
    }
  });

  app.post("/api/upgrade/revert", async (req, res) => {
    const id = String(req.body?.id || "").trim();
    if (!id) {
      res.status(400).json({ detail: "missing upgrade id" });
      return;
    }
    try {
      const out = await revertUpgrade(id);
      res.status(out.ok ? 200 : 404).json(out);
    } catch (err) {
      res.status(500).json({ ok: false, detail: err instanceof Error ? err.message : String(err) });
    }
  });

  // ── Reports & Chat REST ──
  app.get("/api/reports", (req, res) => {
    res.json(store.listReports({ query: String(req.query.q || ""), limit: Number(req.query.limit || 50) }));
  });

  app.get("/api/reports/:id", (req, res) => {
    const rep = store.loadReport(req.params.id);
    if (!rep) {
      res.status(404).json({ detail: "no such report" });
      return;
    }
    res.json(rep);
  });

  app.delete("/api/reports/:id", (req, res) => {
    res.json({ deleted: store.deleteReport(req.params.id) });
  });

  app.post("/api/chat", async (req, res) => {
    const text = String(req.body?.text || "").trim();
    if (!text) {
      res.status(400).json({ error: "nothing to say" });
      return;
    }
    const wm: WebMode = req.body?.webMode === "always" || req.body?.webMode === "off" ? req.body.webMode : "auto";
    const useWeb = needsLiveWeb(text, wm);

    if (!llmConfigured()) {
      if (useWeb) {
        const live = await buildLiveWebContext(text);
        if (live.facts.length || live.results.length) {
          const spoken = spokenShort(live.facts[0] || `${live.results[0].title}${live.results[0].snippet ? `. ${live.results[0].snippet}` : ""}`);
          res.json({ text: spoken, provider: "web", model: "live-search", usd: 0 });
          return;
        }
      }
      const fallback = fallbackConversationalReply(text);
      if (fallback) {
        res.json({ text: fallback, provider: "local", model: "fallback", usd: 0 });
        return;
      }
      res.status(503).json({ error: "no brain provider configured" });
      return;
    }
    const system = buildSystemPrompt({}) + `\n\nCurrent UTC date/time: ${new Date().toUTCString()}.`;
    if (useWeb && getGoogleKey()) {
      const grounded = await groundedGeminiAnswer(text, system, []);
      if (grounded?.text) {
        res.json({ text: spokenShort(grounded.text), provider: "google", model: "gemini-4-hydrogen", usd: 0 });
        return;
      }
    }
    const live = useWeb ? await buildLiveWebContext(text) : null;
    const liveAddon = live && (live.facts.length || live.results.length)
      ? `\n\nLIVE INTERNET CONTEXT:\n${live.summaryText.slice(0, 6000)}`
      : "";
    const reply = await chat(
      [
        { role: "system", content: system },
        {
          role: "user",
          content: `${text}${liveAddon}\n\nReply as JSON {"spoken": "1-3 natural spoken sentences matching the user's language"}.`,
        },
      ],
      { jsonMode: true }
    );
    if (!reply || !reply.text) {
      res.status(502).json({ error: reply?.attempts.join("; ") || "provider failed" });
      return;
    }
    const parsed = parseJson(reply.text);
    const spokenRaw = parsed && typeof parsed.spoken === "string" && parsed.spoken.trim() ? parsed.spoken : reply.text;
    res.json({ ...reply, text: spokenShort(spokenRaw) });
  });

  app.get("/api/selftest", (_req, res) => {
    res.json({
      ok: true,
      llm: llmConfigured(),
      tts: ttsStatus().providers.filter((p) => p.configured).map((p) => p.name),
      stt: sttStatus().providers.filter(([, ok]) => ok).map(([n]) => n),
    });
  });

  // ── Frontend (Vite dev middleware or built web/dist) ──
  const isProd = process.env.NODE_ENV === "production";
  if (!isProd) {
    const { createServer: createViteServer } = await import("vite");
    const vite = await createViteServer({
      configFile: path.join(ROOT, "web", "vite.config.ts"),
      server: { middlewareMode: true, hmr: false },
      appType: "spa",
    });
    app.use(vite.middlewares);
  } else if (fs.existsSync(WEB_DIST)) {
    app.use(express.static(WEB_DIST));
    app.get("/{*splat}", (_req, res) => {
      res.sendFile(path.join(WEB_DIST, "index.html"));
    });
  }

  const server = http.createServer(app);

  // ── WebSocket /ws ──
  const wss = new WebSocketServer({ server, path: "/ws" });
  wss.on("connection", (ws) => {
    let session = "";
    let authenticated = false;

    const cleanup = () => {
      if (session) {
        const set = sessionSockets.get(session);
        if (set) {
          set.delete(ws);
          if (set.size === 0) sessionSockets.delete(session);
        }
      }
    };

    const heartbeat = setInterval(() => {
      if (ws.readyState === WebSocket.OPEN && authenticated) {
        ws.send(JSON.stringify({ v: 1, id: Math.random().toString(16).slice(2, 12), seq: null, ts: Date.now() / 1000, type: "ping", session, payload: {} }));
      }
    }, 20_000);

    ws.on("message", async (buf) => {
      let msg: Record<string, unknown>;
      try {
        msg = JSON.parse(buf.toString()) as Record<string, unknown>;
      } catch {
        return;
      }

      if (!authenticated) {
        if (msg.v !== 1 || msg.type !== "hello") {
          ws.send(JSON.stringify({ v: 1, id: "err", type: "error", session: "", payload: { code: "bad_hello", message: "expected protocol v1 hello" } }));
          ws.close(1008);
          return;
        }
        const hp = (msg.payload && typeof msg.payload === "object" ? msg.payload : {}) as Record<string, unknown>;
        session = String(hp.session || Math.random().toString(16).slice(2, 14));
        const lastSeq = Number(hp.last_seq || 0);
        authenticated = true;
        store.ensureSession(session);
        if (!sessionSockets.has(session)) sessionSockets.set(session, new Set());
        sessionSockets.get(session)!.add(ws);

        const [style] = styleFor();
        const missed = lastSeq ? store.eventsAfter(session, lastSeq, 1000) : [];
        ws.send(
          JSON.stringify({
            v: 1,
            id: Math.random().toString(16).slice(2, 12),
            seq: null,
            ts: Date.now() / 1000,
            type: "ready",
            session,
            payload: {
              head_seq: store.headSeq(session),
              replayed: missed.length,
              protocol: 1,
              view: viewOf(session),
              style,
              name: NAME,
              llm: llmConfigured(),
              limits: { queue: 256, per_session: 4 },
            },
          })
        );
        for (const f of missed) {
          ws.send(JSON.stringify(f));
        }
        publishState(session);
        return;
      }

      const cid = String(msg.id || "");
      if (cid && store.seenClientId(session, cid)) return;
      try {
        await handleWsFrame(session, ws, msg);
      } catch (err) {
        publishFrame(
          session,
          store.appendEvent(session, "error", {
            code: "handler",
            message: err instanceof Error ? err.message.slice(0, 300) : String(err),
          })
        );
      }
    });

    ws.on("close", () => {
      clearInterval(heartbeat);
      cleanup();
    });
    ws.on("error", () => {
      clearInterval(heartbeat);
      cleanup();
    });
  });

  server.listen(PORT, HOST, () => {
    console.log(`[ella] listening on http://${HOST}:${PORT}`);
  });
}

void startServer();
