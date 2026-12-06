import fs from "node:fs";
import path from "node:path";

export type ReportRecord = {
  id: string;
  session_id: string;
  topic: string;
  status: string;
  kind: string;
  spoken: string;
  summary: string;
  blocks: Record<string, unknown>[];
  sources: Record<string, unknown>[];
  created_at: number;
  updated_at: number;
};

export type StoredEvent = {
  v: number;
  id: string;
  seq: number;
  ts: number;
  type: string;
  session: string;
  payload: Record<string, unknown>;
};

export type TraceRecord = {
  id: string;
  agent: string;
  task: string;
  status: string;
  final: string;
  provider: string;
  usd: number;
  ms: number;
  steps: number;
  trace: Record<string, unknown>[];
  created_at: number;
};

type PersistedState = {
  reports: ReportRecord[];
  traces: TraceRecord[];
};

const ROOT = process.cwd();
const STORE_FILE = path.join(ROOT, "var", "ella-store.json");

export class Store {
  private eventsBySession = new Map<string, StoredEvent[]>();
  private seqBySession = new Map<string, number>();
  private seenClientIds = new Map<string, Set<string>>();
  private reports = new Map<string, ReportRecord>();
  private traces: TraceRecord[] = [];
  private chatHistory = new Map<string, Array<{ role: "user" | "assistant"; content: string }>>();
  private cache = new Map<string, { answer: string; provider: string; ts: number }>();

  open(): void {
    try {
      if (fs.existsSync(STORE_FILE)) {
        const raw = JSON.parse(fs.readFileSync(STORE_FILE, "utf-8")) as Partial<PersistedState>;
        for (const r of raw.reports ?? []) {
          if (r && r.id) this.reports.set(r.id, r);
        }
        this.traces = Array.isArray(raw.traces) ? raw.traces.slice(-100) : [];
      }
    } catch {
      // start fresh if disk state is absent or unreadable
    }
  }

  private persist(): void {
    try {
      fs.mkdirSync(path.dirname(STORE_FILE), { recursive: true });
      const data: PersistedState = {
        reports: [...this.reports.values()].slice(-200),
        traces: this.traces.slice(-100),
      };
      fs.writeFileSync(STORE_FILE, JSON.stringify(data, null, 2), "utf-8");
    } catch {
      // ephemeral filesystem fallback
    }
  }

  ensureSession(session: string): void {
    if (!this.eventsBySession.has(session)) this.eventsBySession.set(session, []);
    if (!this.seqBySession.has(session)) this.seqBySession.set(session, 0);
    if (!this.seenClientIds.has(session)) this.seenClientIds.set(session, new Set());
    if (!this.chatHistory.has(session)) this.chatHistory.set(session, []);
  }

  headSeq(session: string): number {
    return this.seqBySession.get(session) ?? 0;
  }

  seenClientId(session: string, id: string): boolean {
    if (!id) return false;
    let set = this.seenClientIds.get(session);
    if (!set) {
      set = new Set();
      this.seenClientIds.set(session, set);
    }
    if (set.has(id)) return true;
    set.add(id);
    if (set.size > 2000) {
      const keep = [...set].slice(-1000);
      this.seenClientIds.set(session, new Set(keep));
    }
    return false;
  }

  appendEvent(session: string, type: string, payload: Record<string, unknown>): StoredEvent {
    this.ensureSession(session);
    const seq = (this.seqBySession.get(session) ?? 0) + 1;
    this.seqBySession.set(session, seq);
    const frame: StoredEvent = {
      v: 1,
      id: Math.random().toString(16).slice(2, 14),
      seq,
      ts: Date.now() / 1000,
      type,
      session,
      payload,
    };
    const list = this.eventsBySession.get(session)!;
    list.push(frame);
    if (list.length > 500) list.splice(0, list.length - 500);
    return frame;
  }

  eventsAfter(session: string, lastSeq: number, limit = 1000): StoredEvent[] {
    const list = this.eventsBySession.get(session) ?? [];
    return list.filter((e) => e.seq > lastSeq).slice(0, limit);
  }

  getHistory(session: string): Array<{ role: "user" | "assistant"; content: string }> {
    return (this.chatHistory.get(session) ?? []).slice(-12);
  }

  pushHistory(session: string, role: "user" | "assistant", content: string): void {
    this.ensureSession(session);
    const list = this.chatHistory.get(session)!;
    list.push({ role, content });
    if (list.length > 24) list.splice(0, list.length - 24);
  }

  saveReport(
    meta: {
      id: string;
      session_id: string;
      topic: string;
      status?: string;
      kind?: string;
      spoken?: string;
      summary?: string;
      created_at?: number;
    },
    blocks: Record<string, unknown>[],
    sources: Record<string, unknown>[]
  ): ReportRecord {
    const now = Date.now() / 1000;
    const rec: ReportRecord = {
      id: meta.id,
      session_id: meta.session_id,
      topic: meta.topic,
      status: meta.status ?? "done",
      kind: meta.kind ?? "research",
      spoken: meta.spoken ?? "",
      summary: meta.summary ?? "",
      blocks,
      sources,
      created_at: meta.created_at ?? now,
      updated_at: now,
    };
    this.reports.set(rec.id, rec);
    this.persist();
    return rec;
  }

  loadReport(id: string): ReportRecord | null {
    return this.reports.get(id) ?? null;
  }

  deleteReport(id: string): boolean {
    const ok = this.reports.delete(id);
    if (ok) this.persist();
    return ok;
  }

  listReports(opts: { session?: string; query?: string; limit?: number } = {}): ReportRecord[] {
    const q = (opts.query ?? "").trim().toLowerCase();
    const limit = opts.limit ?? 50;
    let items = [...this.reports.values()];
    if (opts.session) {
      const sessItems = items.filter((r) => r.session_id === opts.session);
      if (sessItems.length > 0) items = sessItems;
    }
    if (q) {
      items = items.filter(
        (r) =>
          r.topic.toLowerCase().includes(q) ||
          r.summary.toLowerCase().includes(q) ||
          r.spoken.toLowerCase().includes(q)
      );
    }
    return items.sort((a, b) => b.updated_at - a.updated_at).slice(0, limit);
  }

  searchContext(query: string, limit = 3): ReportRecord[] {
    return this.listReports({ query, limit });
  }

  appendTrace(trace: TraceRecord): void {
    this.traces.push(trace);
    if (this.traces.length > 100) this.traces.splice(0, this.traces.length - 100);
    this.persist();
  }

  listTraces(limit = 20): TraceRecord[] {
    return this.traces.slice(-limit).reverse();
  }

  getCache(key: string): { answer: string; provider: string } | null {
    const hit = this.cache.get(key);
    if (!hit) return null;
    if (Date.now() - hit.ts > 1000 * 60 * 30) {
      this.cache.delete(key);
      return null;
    }
    return { answer: hit.answer, provider: hit.provider };
  }

  setCache(key: string, answer: string, provider: string): void {
    if (this.cache.size > 200) {
      const first = this.cache.keys().next().value;
      if (first) this.cache.delete(first);
    }
    this.cache.set(key, { answer, provider, ts: Date.now() });
  }
}
