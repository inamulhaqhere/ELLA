import { chat, configured, ledger } from "./providers.ts";
import { htmlToText, searchWeb } from "./research.ts";
import { Store } from "./store.ts";

const HELPERS = [
  {
    id: "researcher",
    label: "Researcher",
    emoji: "R",
    role: "Searches the web, reads sources, and synthesizes factual notes.",
    mode: "auto",
    max_steps: 4,
    usd_cap: 0.25,
    tools: [
      { name: "search", description: "Search web topics", side_effect: false },
      { name: "fetch", description: "Read a webpage URL", side_effect: false },
      { name: "library", description: "Search saved ELLA reports", side_effect: false },
      { name: "remember", description: "Save a note to library", side_effect: true },
    ],
  },
  {
    id: "analyst",
    label: "Analyst",
    emoji: "A",
    role: "Breaks down questions, checks library history, and writes structured answers.",
    mode: "auto",
    max_steps: 4,
    usd_cap: 0.25,
    tools: [
      { name: "library", description: "Search saved ELLA reports", side_effect: false },
      { name: "remember", description: "Save a note to library", side_effect: true },
    ],
  },
];

export function agentCatalog() {
  return {
    agents: HELPERS,
    spend: ledger().usd_all,
  };
}

export async function runAgent(
  agentId: string,
  task: string,
  store: Store,
  approve = false
) {
  const agent = HELPERS.find((h) => h.id === agentId) ?? HELPERS[0];
  const t0 = performance.now();
  const trace: Array<Record<string, unknown>> = [];
  let usd = 0;
  let provider = "";
  let final = "";

  const hits = store.searchContext(task, 3);
  trace.push({
    step: 1,
    thought: "Checking ELLA library for existing context",
    tool: "library",
    args: { query: task.slice(0, 80) },
    output: hits.length ? hits.map((h) => `- ${h.topic}: ${h.summary.slice(0, 140)}`).join("\n") : "No saved reports matched.",
  });

  if (agent.id === "researcher") {
    const found = await searchWeb(task, 3);
    let snippet = found.results.map((r) => `${r.title}: ${r.snippet}`).join("\n");
    if (found.results[0]) {
      try {
        const res = await fetch(found.results[0].url, { signal: AbortSignal.timeout(6000) });
        if (res.ok) {
          const parsed = htmlToText((await res.text()).slice(0, 80_000));
          snippet += "\n" + parsed.text.slice(0, 1200);
        }
      } catch {
        // ignore fetch failure
      }
    }
    trace.push({
      step: 2,
      thought: "Searched web sources",
      tool: "search",
      args: { query: task.slice(0, 80) },
      output: snippet.slice(0, 700) || "No web results returned.",
    });
  }

  if (configured()) {
    const reply = await chat([
      { role: "system", content: `You are ELLA's ${agent.label} helper. ${agent.role} Reply clearly and concisely.` },
      {
        role: "user",
        content: `Task: ${task}\n\nObservations:\n${trace.map((t) => t.output || "").join("\n")}`,
      },
    ]);
    if (reply && reply.text) {
      provider = reply.provider;
      usd = reply.usd;
      final = reply.text;
    }
  }

  if (!final) {
    final = String(trace[trace.length - 1]?.output || "Task checked; add a brain key in KEYS for deeper synthesis.");
  }

  if (approve) {
    const rid = "note-" + Math.random().toString(16).slice(2, 10);
    store.saveReport(
      { id: rid, session_id: "agents", topic: task.slice(0, 100), status: "done", kind: "note", spoken: final.slice(0, 300), summary: final.slice(0, 800) },
      [{ id: "note-1", type: "markdown_note", span: 2, title: task.slice(0, 60), body: [final.slice(0, 600)], tone: "cyan" }],
      []
    );
    trace.push({ step: trace.length + 1, tool: "remember", args: { id: rid }, output: `Saved to library as ${rid}` });
  }

  const out = {
    id: Math.random().toString(16).slice(2, 10),
    agent: agent.id,
    task,
    status: "done",
    final,
    provider: provider || "deterministic",
    usd,
    ms: Math.round(performance.now() - t0),
    steps: trace.length,
    trace,
    pending: null,
    created_at: Date.now() / 1000,
  };
  store.appendTrace(out);
  return out;
}
