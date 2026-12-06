import { z } from "zod";

export const PROTOCOL = 1;

export const Frame = z.object({
  v: z.number(),
  id: z.string(),
  seq: z.number().nullable().optional(),
  ts: z.number().optional(),
  type: z.string(),
  session: z.string().optional(),
  payload: z.record(z.string(), z.any()).default({}),
});
export type Frame = z.infer<typeof Frame>;

const base = { id: z.string(), span: z.number().min(1).max(4).default(1) };

export const MarkdownNote = z.object({
  ...base,
  type: z.literal("markdown_note"),
  title: z.string(),
  body: z.array(z.string()).default([]),
  tone: z.enum(["neutral", "crimson", "cyan"]).default("neutral"),
});
export const MetricKpi = z.object({
  ...base,
  type: z.literal("metric_kpi"),
  label: z.string(),
  value: z.string(),
  unit: z.string().default(""),
  context: z.string().default(""),
});
export const BarChart = z.object({
  ...base,
  type: z.literal("bar_chart"),
  title: z.string(),
  bars: z.array(z.object({ label: z.string(), value: z.number() })),
  x_label: z.string().default(""),
  y_label: z.string().default(""),
  footnote: z.string().default(""),
});
export const CodePayload = z.object({
  ...base,
  type: z.literal("code_payload"),
  title: z.string(),
  language: z.string().default("bash"),
  code: z.string(),
  caption: z.string().default(""),
});
export const MediaEmbed = z.object({
  ...base,
  type: z.literal("media_embed"),
  title: z.string(),
  url: z.string(),
  kind: z.enum(["image", "video", "frame", "link"]).default("image"),
  credit: z.string().default(""),
  alt: z.string().default(""),
});
export const NotesRail = z.object({
  ...base,
  type: z.literal("notes_rail"),
  title: z.string().default("NOTES"),
  notes: z.array(z.string()).default([]),
  sources: z.array(z.object({ n: z.number(), title: z.string(), url: z.string(), domain: z.string().default("") })).default([]),
});

export const Block = z.discriminatedUnion("type", [
  MarkdownNote, MetricKpi, BarChart, CodePayload, MediaEmbed, NotesRail,
]);
export type Block = z.infer<typeof Block>;

export const BlocksPayload = z.object({
  report_id: z.string(),
  title: z.string(),
  blocks: z.array(Block),
  spoken: z.string().default(""),
});

export const ResearchJob = z.object({
  job_id: z.string(),
  topic: z.string(),
  status: z.enum(["queued", "searching", "reading", "synthesizing", "done", "failed", "cancelled"]),
  version: z.number().default(1),
  started_at: z.number(),
  elapsed_ms: z.number().default(0),
  blocks: z.number().default(0),
  sources: z.number().default(0),
  progress: z.number().default(0),
  detail: z.string().default(""),
});
export type ResearchJob = z.infer<typeof ResearchJob>;

export const ViewState = z.object({
  mode: z.enum(["idle", "workspace"]),
  report_id: z.string().nullable().default(null),
  notes_open: z.boolean().default(false),
  camera: z.boolean().default(false),
  camera_source: z.string().default("default"),
  screen: z.string().default("primary"),
  muted: z.boolean().default(false),
});
export type ViewState = z.infer<typeof ViewState>;

export const HistoryItem = z.object({
  id: z.string(),
  topic: z.string(),
  updated_at: z.number(),
  status: z.string().default("done"),
  kind: z.string().default("research"),
});
export type HistoryItem = z.infer<typeof HistoryItem>;

export const connectionLabel = (s: string) =>
  ({ connecting: "LINK …", open: "LINK OK", resuming: "RESUME", closed: "LINK LOST" } as Record<string, string>)[s] ?? s;

export type MarkdownNoteT = z.infer<typeof MarkdownNote>;
export type MetricKpiT = z.infer<typeof MetricKpi>;
export type BarChartT = z.infer<typeof BarChart>;
export type CodePayloadT = z.infer<typeof CodePayload>;
export type MediaEmbedT = z.infer<typeof MediaEmbed>;
export type NotesRailT = z.infer<typeof NotesRail>;

/** Ids must work in an insecure context too (plain-http LAN / preview host),
    where crypto.randomUUID is undefined. */
export function uid(bytes = 8): string {
  const c = globalThis.crypto;
  if (c && "getRandomValues" in c) {
    const b = new Uint8Array(bytes);
    c.getRandomValues(b);
    return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  }
  return Math.random().toString(16).slice(2).padEnd(bytes * 2, "0").slice(0, bytes * 2);
}
