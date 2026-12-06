import { chat, getGoogleKey } from "./providers.ts";

type ConnectorDef = {
  id: string;
  label: string;
  kind: string;
  env: string;
  actions: string[];
  writes: string[];
  docs: string;
};

const CONNECTORS: ConnectorDef[] = [
  {
    id: "claude",
    label: "Claude",
    kind: "anthropic",
    env: "ANTHROPIC_API_KEY",
    actions: ["models", "chat"],
    writes: [],
    docs: "https://docs.anthropic.com/en/api",
  },
  {
    id: "chatgpt",
    label: "ChatGPT",
    kind: "openai",
    env: "OPENAI_API_KEY",
    actions: ["models", "chat"],
    writes: [],
    docs: "https://platform.openai.com/docs/api-reference",
  },
  {
    id: "gemini",
    label: "Gemini",
    kind: "google",
    env: "GEMINI_API_KEY",
    actions: ["models", "chat"],
    writes: [],
    docs: "https://ai.google.dev/api",
  },
  {
    id: "meet",
    label: "Google Meet",
    kind: "google-oauth",
    env: "GOOGLE_OAUTH_TOKEN",
    actions: ["create_meet"],
    writes: ["create_meet"],
    docs: "https://developers.google.com/calendar/api/v3/reference/events/insert",
  },
  {
    id: "custom",
    label: "Custom",
    kind: "webhook",
    env: "ELLA_CONNECTOR_URL",
    actions: ["post"],
    writes: ["post"],
    docs: "Any endpoint that accepts a JSON POST.",
  },
];

const state = new Map<string, { ok: boolean; detail: string; ms: number; ts: number }>();

function tokenFor(c: ConnectorDef): string {
  if (c.id === "gemini") return getGoogleKey();
  return (process.env[c.env] ?? "").trim();
}

export function connectorCatalog() {
  return CONNECTORS.map((c) => ({
    ...c,
    configured: Boolean(tokenFor(c)),
    last: state.get(c.id) ?? null,
  }));
}

export async function testConnector(id: string) {
  const c = CONNECTORS.find((x) => x.id === id);
  if (!c) return { ok: false, detail: `unknown connector '${id}'`, ms: 0 };
  const tok = tokenFor(c);
  if (!tok) {
    const rec = { ok: false, detail: `${c.env} is not set`, ms: 0, ts: Date.now() / 1000 };
    state.set(id, rec);
    return rec;
  }
  const t0 = performance.now();
  try {
    let detail = "connected";
    if (c.kind === "anthropic") {
      const r = await fetch("https://api.anthropic.com/v1/models", {
        headers: { "x-api-key": tok, "anthropic-version": "2023-06-01" },
      });
      if (!r.ok) throw new Error(`${r.status}`);
      const j = (await r.json()) as { data?: unknown[] };
      detail = `${(j.data ?? []).length} models visible`;
    } else if (c.kind === "openai") {
      const r = await fetch("https://api.openai.com/v1/models", {
        headers: { authorization: `Bearer ${tok}` },
      });
      if (!r.ok) throw new Error(`${r.status}`);
      const j = (await r.json()) as { data?: unknown[] };
      detail = `${(j.data ?? []).length} models visible`;
    } else if (c.kind === "google") {
      const reply = await chat([{ role: "user", content: "Reply with: ready" }], { only: "google" });
      if (!reply || !reply.text) throw new Error(reply?.attempts.join("; ") || "no reply");
      detail = `Gemini live (${reply.model})`;
    } else if (c.kind === "google-oauth") {
      const r = await fetch("https://www.googleapis.com/calendar/v3/users/me/calendarList/primary", {
        headers: { authorization: `Bearer ${tok}` },
      });
      if (!r.ok) throw new Error(`${r.status}`);
      const j = (await r.json()) as { id?: string };
      detail = `calendar reachable as ${j.id || "primary"}`;
    } else if (c.kind === "webhook") {
      detail = `webhook URL configured (${tok})`;
    }
    const rec = { ok: true, detail, ms: Math.round(performance.now() - t0), ts: Date.now() / 1000 };
    state.set(id, rec);
    return rec;
  } catch (err) {
    const rec = {
      ok: false,
      detail: err instanceof Error ? err.message : String(err),
      ms: Math.round(performance.now() - t0),
      ts: Date.now() / 1000,
    };
    state.set(id, rec);
    return rec;
  }
}

export async function callConnector(id: string, action: string, args: Record<string, unknown> = {}) {
  const c = CONNECTORS.find((x) => x.id === id);
  if (!c) return { ok: false, detail: `unknown connector '${id}'` };
  const tok = tokenFor(c);
  if (!tok) return { ok: false, detail: `${c.env} is not set` };

  if (action === "create_meet") {
    const start = String(args.start || "").trim();
    if (!start) return { ok: false, detail: "create_meet needs start (ISO 8601, e.g. 2026-12-05T10:00:00Z)" };
    const begin = new Date(start);
    if (Number.isNaN(begin.getTime())) return { ok: false, detail: "start is not valid ISO 8601" };
    const end = new Date(begin.getTime() + (Number(args.minutes || 30) || 30) * 60_000);
    const res = await fetch("https://www.googleapis.com/calendar/v3/calendars/primary/events?conferenceDataVersion=1", {
      method: "POST",
      headers: {
        authorization: `Bearer ${tok}`,
        "content-type": "application/json",
      },
      body: JSON.stringify({
        summary: String(args.title || "ELLA meeting").slice(0, 120),
        start: { dateTime: begin.toISOString() },
        end: { dateTime: end.toISOString() },
        conferenceData: {
          createRequest: {
            requestId: `ella-${Date.now()}`,
            conferenceSolutionKey: { type: "hangoutsMeet" },
          },
        },
      }),
    });
    if (!res.ok) return { ok: false, detail: `Calendar API ${res.status}` };
    const data = (await res.json()) as { hangoutLink?: string; id?: string };
    return { ok: true, link: data.hangoutLink || "", id: data.id || "" };
  }

  if (action === "post") {
    const res = await fetch(tok, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ source: "ella", ...args }),
    });
    return { ok: res.ok, status: res.status, body: (await res.text()).slice(0, 500) };
  }

  return { ok: false, detail: `unsupported action '${action}'` };
}
