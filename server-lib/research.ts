import { chat, configured, parseJson } from "./providers.ts";
import { Store } from "./store.ts";
import { extractHtmlText, liveSearch } from "./web.ts";

export type SearchCandidate = { url: string; title: string; snippet: string };

export type ResearchJobInfo = {
  job_id: string;
  topic: string;
  status: "queued" | "searching" | "reading" | "synthesizing" | "done" | "failed" | "cancelled";
  version: number;
  started_at: number;
  elapsed_ms: number;
  blocks: number;
  sources: number;
  progress: number;
  detail: string;
};

type JobInternal = {
  id: string;
  session: string;
  topic: string;
  version: number;
  status: ResearchJobInfo["status"];
  started_at: number;
  progress: number;
  detail: string;
  sources: Array<{ n: number; title: string; url: string; domain: string }>;
  blocks: Record<string, unknown>[];
  cancelled: boolean;
};

export const htmlToText = extractHtmlText;

function shortTitle(title: string, limit = 64): string {
  const head = title.split(" · ")[0].split(" | ")[0].trim();
  return (head || title.trim()).slice(0, limit);
}

function extractiveSummary(text: string, query: string, n = 5): string[] {
  const parts = text.split(/(?<=[.!?])\s+/).map((s) => s.trim()).filter((s) => s.length >= 40);
  if (!parts.length) return [];
  const qTerms = new Set((query.toLowerCase().match(/[a-z]{4,}/g) ?? []));
  const scored = parts.slice(0, 120).map((s, idx) => {
    const low = s.toLowerCase();
    let score = 0;
    for (const q of qTerms) if (low.includes(q)) score += 2;
    score -= idx * 0.02;
    return { score, idx, s: s.length > 280 ? s.slice(0, 275) + "…" : s };
  });
  scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, n).sort((a, b) => a.idx - b.idx).map((x) => x.s);
}

export async function searchWeb(query: string, limit = 6): Promise<{ results: SearchCandidate[]; notes: string[]; facts: string[] }> {
  const { results, facts, notes } = await liveSearch(query, limit);
  return {
    results: results.map((r) => ({
      url: r.url,
      title: r.title,
      snippet: r.snippet,
    })),
    notes,
    facts,
  };
}

export class ResearchManager {
  private jobs = new Map<string, JobInternal>();
  public active = new Map<string, string>();
  private store: Store;

  constructor(store: Store) {
    this.store = store;
  }

  info(job: JobInternal): ResearchJobInfo {
    return {
      job_id: job.id,
      topic: job.topic,
      status: job.status,
      version: job.version,
      started_at: job.started_at,
      elapsed_ms: Math.round((Date.now() / 1000 - job.started_at) * 1000),
      blocks: job.blocks.length,
      sources: job.sources.length,
      progress: Number(job.progress.toFixed(3)),
      detail: job.detail,
    };
  }

  start(
    session: string,
    topic: string,
    emit: (event: Record<string, unknown>) => void,
    version = 1
  ): JobInternal {
    const job: JobInternal = {
      id: Math.random().toString(16).slice(2, 14),
      session,
      topic,
      version,
      status: "queued",
      started_at: Date.now() / 1000,
      progress: 0,
      detail: "",
      sources: [],
      blocks: [],
      cancelled: false,
    };
    this.jobs.set(job.id, job);
    this.active.set(session, job.id);
    void this.run(job, emit);
    return job;
  }

  cancel(session: string): boolean {
    const jid = this.active.get(session);
    if (!jid) return false;
    const job = this.jobs.get(jid);
    if (!job) return false;
    job.cancelled = true;
    job.status = "cancelled";
    return true;
  }

  private step(job: JobInternal, emit: (e: Record<string, unknown>) => void, status: ResearchJobInfo["status"], progress: number, detail: string) {
    job.status = status;
    job.progress = progress;
    job.detail = detail;
    emit({ type: "research.progress", job: this.info(job) });
  }

  private async run(job: JobInternal, emit: (e: Record<string, unknown>) => void) {
    try {
      this.step(job, emit, "searching", 0.08, "querying live web");
      const { results, notes, facts } = await searchWeb(job.topic, 8);
      if (job.cancelled) return;

      this.step(job, emit, "reading", 0.25, `${results.length} candidates`);
      const pages: Array<{ n: number; url: string; title: string; text: string; og: string; domain: string }> = [];

      await Promise.all(
        results.map(async (item, i) => {
          try {
            if (item.url.includes("news.google.com/rss/articles/")) {
              if (item.snippet || item.title) {
                const u = new URL(item.url);
                pages.push({
                  n: i + 1,
                  url: item.url,
                  title: item.title,
                  text: `${item.title}. ${item.snippet}`.trim(),
                  og: "",
                  domain: u.hostname,
                });
              }
              return;
            }
            const res = await fetch(item.url, {
              signal: AbortSignal.timeout(9000),
              headers: { "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36" },
            });
            if (!res.ok) {
              if (item.snippet.length >= 60) {
                const u = new URL(item.url);
                pages.push({ n: i + 1, url: item.url, title: item.title || u.hostname, text: `${item.title}. ${item.snippet}`, og: "", domain: u.hostname });
              }
              return;
            }
            const ctype = res.headers.get("content-type") || "";
            if (!ctype.includes("html") && !ctype.includes("text")) return;
            const html = (await res.text()).slice(0, 300_000);
            const { title, text, og } = htmlToText(html);
            const mergedText = text.length >= 180 ? text : (item.snippet.length >= 40 ? `${item.title}. ${item.snippet}` : "");
            if (!mergedText) return;
            const u = new URL(res.url || item.url);
            pages.push({
              n: i + 1,
              url: res.url || item.url,
              title: title || item.title || u.hostname,
              text: mergedText,
              og: og ? new URL(og, u).toString() : "",
              domain: u.hostname,
            });
          } catch {
            if (item.snippet.length >= 60) {
              try {
                const u = new URL(item.url);
                pages.push({ n: i + 1, url: item.url, title: item.title || u.hostname, text: `${item.title}. ${item.snippet}`, og: "", domain: u.hostname });
              } catch { /* noop */ }
            }
          }
        })
      );
      if (job.cancelled) return;

      pages.sort((a, b) => a.n - b.n);
      job.sources = pages.map((p) => ({
        n: p.n,
        title: shortTitle(p.title),
        url: p.url,
        domain: p.domain,
      }));

      this.step(job, emit, "synthesizing", 0.65, `read ${pages.length} sources`);
      const stitch = [
        ...facts,
        ...pages.slice(0, 5).map((p) => `[${p.n}] ${p.title}: ${p.text.slice(0, 4500)}`),
      ].join("\n\n");
      let bullets = facts.length || pages.length ? [...facts, ...extractiveSummary(stitch, job.topic, 5)].slice(0, 5) : [];
      let spoken = facts[0]
        ? facts[0]
        : pages.length
        ? `Done, boss. Read ${pages.length} live sources on ${job.topic.slice(0, 60)}. Highlights are on the board.`
        : "Could not read any pages on that — the network refused every source.";

      if (configured() && (pages.length > 0 || facts.length > 0)) {
        const reply = await chat(
          [
            { role: "system", content: "You are a precise live-internet research summariser. Never invent numbers, dates, or claims not in the sources." },
            {
              role: "user",
              content:
                `Summarise these live fetched results about "${job.topic}" into 3-5 crisp factual bullets (today is ${new Date().toUTCString()}). Only use facts present below. ` +
                `Return JSON {"bullets":["..."],"spoken":"1-2 natural spoken sentences"}.\n\n` +
                stitch.slice(0, 10000),
            },
          ],
          { jsonMode: true }
        );
        const parsed = parseJson(reply?.text);
        if (parsed && Array.isArray(parsed.bullets) && parsed.bullets.length > 0) {
          bullets = parsed.bullets.slice(0, 5).map((b) => String(b).slice(0, 280));
        }
        if (parsed && typeof parsed.spoken === "string" && parsed.spoken.trim()) {
          spoken = parsed.spoken.trim().slice(0, 320);
        }
      }

      const blocks: Record<string, unknown>[] = [];
      if (bullets.length > 0) {
        blocks.push({
          id: "note-synthesis",
          type: "markdown_note",
          span: 2,
          tone: "cyan",
          title: "SYNTHESIS",
          body: bullets,
        });
      } else {
        blocks.push({
          id: "note-empty",
          type: "markdown_note",
          span: 2,
          tone: "crimson",
          title: "NO SOURCES READ",
          body: [
            `Research stopped: ${notes.join("; ") || "no readable pages"}.`,
            "Nothing is reported here that was not fetched.",
          ],
        });
      }

      const totalWords = pages.reduce((acc, p) => acc + p.text.split(/\s+/).length, 0);
      blocks.push({ id: "kpi-sources", type: "metric_kpi", span: 1, label: "SOURCES READ", value: String(pages.length), context: job.topic.slice(0, 80) });
      blocks.push({ id: "kpi-words", type: "metric_kpi", span: 1, label: "WORDS SCANNED", value: totalWords.toLocaleString(), context: "extracted text" });

      if (pages.length > 0) {
        blocks.push({
          id: "chart-volume",
          type: "bar_chart",
          span: 2,
          title: "TEXT VOLUME BY SOURCE",
          bars: pages.slice(0, 8).map((p) => ({ label: p.domain.slice(0, 18), value: p.text.split(/\s+/).length })),
          x_label: "source",
          y_label: "words",
          footnote: "Words of body text extracted per source.",
        });
      }

      for (const p of pages.slice(0, 3)) {
        if (p.og) {
          blocks.push({
            id: `media-${p.n}`,
            type: "media_embed",
            span: 1,
            title: shortTitle(p.title),
            url: p.og,
            kind: "image",
            alt: p.title.slice(0, 100),
            credit: p.domain,
          });
        }
      }

      const railNotes = pages.map((p) => {
        const s = extractiveSummary(p.text, job.topic, 1)[0] ?? "";
        return `[${p.n}] ${shortTitle(p.title)} — ${s.slice(0, 160)}`;
      });
      blocks.push({
        id: "rail",
        type: "notes_rail",
        span: 1,
        title: "NOTES",
        notes: [...railNotes, ...notes],
        sources: job.sources,
      });

      job.blocks = blocks;
      const summary = bullets.join(" ").slice(0, 600);
      const reportId = "r" + Math.random().toString(16).slice(2, 12);
      this.store.saveReport(
        {
          id: reportId,
          session_id: job.session,
          topic: job.topic,
          status: "done",
          spoken,
          summary,
          created_at: job.started_at,
        },
        blocks,
        job.sources
      );

      job.status = "done";
      job.progress = 1;
      job.detail = "saved to library";
      emit({
        type: "research.done",
        job: this.info(job),
        report: {
          report_id: reportId,
          title: job.topic,
          blocks,
          spoken,
        },
      });
      emit({ type: "assistant.speech", text: spoken });
    } catch (err) {
      job.status = "failed";
      job.detail = err instanceof Error ? err.message : String(err);
      emit({ type: "research.progress", job: this.info(job) });
    } finally {
      if (this.active.get(job.session) === job.id) {
        this.active.delete(job.session);
      }
    }
  }
}
