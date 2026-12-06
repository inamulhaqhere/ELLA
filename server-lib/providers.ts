import { GoogleGenAI, ThinkingLevel } from "@google/genai";

export type ChatMessage = {
  role: "system" | "user" | "assistant";
  content: string;
};

export type ProviderDef = {
  id: string;
  label: string;
  kind: "anthropic" | "openai" | "azure" | "google";
  base_url: string;
  key_env: string;
  model_env: string;
  default_model: string;
  models: string[];
  price_in: number;
  price_out: number;
  note: string;
};

export type Reply = {
  text: string;
  provider: string;
  model: string;
  tokens_in: number;
  tokens_out: number;
  usd: number;
  ms: number;
  attempts: string[];
};

const REGISTRY: ProviderDef[] = [
  {
    id: "google",
    label: "Gemini",
    kind: "google",
    base_url: "https://generativelanguage.googleapis.com/v1beta",
    key_env: "GEMINI_API_KEY",
    model_env: "ELLA_GEMINI_MODEL",
    default_model: "gemini-4-hydrogen",
    models: ["gemini-4-hydrogen", "gemini-3.1-flash-lite"],
    price_in: 0.3,
    price_out: 2.5,
    note: "Default Google AI Studio brain; fast low-latency reasoning and HUD output.",
  },
  {
    id: "anthropic",
    label: "Claude",
    kind: "anthropic",
    base_url: "https://api.anthropic.com/v1/messages",
    key_env: "ANTHROPIC_API_KEY",
    model_env: "ELLA_CLAUDE_MODEL",
    default_model: "claude-sonnet-4-5",
    models: ["claude-sonnet-4-5", "claude-opus-4-1", "claude-haiku-4-5"],
    price_in: 3.0,
    price_out: 15.0,
    note: "Best long-form reasoning and tool use.",
  },
  {
    id: "openai",
    label: "ChatGPT",
    kind: "openai",
    base_url: "https://api.openai.com/v1",
    key_env: "OPENAI_API_KEY",
    model_env: "ELLA_OPENAI_MODEL",
    default_model: "gpt-4.1-mini",
    models: ["gpt-4.1", "gpt-4.1-mini", "gpt-4o", "o4-mini"],
    price_in: 0.4,
    price_out: 1.6,
    note: "Fastest general answer, good JSON adherence.",
  },
  {
    id: "openrouter",
    label: "OpenRouter",
    kind: "openai",
    base_url: "https://openrouter.ai/api/v1",
    key_env: "OPENROUTER_API_KEY",
    model_env: "ELLA_OPENROUTER_MODEL",
    default_model: "anthropic/claude-sonnet-4.5",
    models: ["anthropic/claude-sonnet-4.5", "openai/gpt-4.1"],
    price_in: 3.0,
    price_out: 15.0,
    note: "One key, many vendors; fails over across them.",
  },
  {
    id: "groq",
    label: "Groq",
    kind: "openai",
    base_url: "https://api.groq.com/openai/v1",
    key_env: "GROQ_API_KEY",
    model_env: "ELLA_GROQ_MODEL",
    default_model: "llama-3.3-70b-versatile",
    models: ["llama-3.3-70b-versatile"],
    price_in: 0.59,
    price_out: 0.79,
    note: "Lowest latency; good for the spoken one-liner.",
  },
  {
    id: "mistral",
    label: "Mistral",
    kind: "openai",
    base_url: "https://api.mistral.ai/v1",
    key_env: "MISTRAL_API_KEY",
    model_env: "ELLA_MISTRAL_MODEL",
    default_model: "mistral-large-latest",
    models: ["mistral-large-latest", "mistral-small-latest"],
    price_in: 2.0,
    price_out: 6.0,
    note: "",
  },
  {
    id: "deepseek",
    label: "DeepSeek",
    kind: "openai",
    base_url: "https://api.deepseek.com/v1",
    key_env: "DEEPSEEK_API_KEY",
    model_env: "ELLA_DEEPSEEK_MODEL",
    default_model: "deepseek-chat",
    models: ["deepseek-chat", "deepseek-reasoner"],
    price_in: 0.27,
    price_out: 1.1,
    note: "Cheapest reasoning tier.",
  },
  {
    id: "azure",
    label: "Azure OpenAI",
    kind: "azure",
    base_url: "",
    key_env: "AZURE_OPENAI_KEY",
    model_env: "ELLA_AZURE_DEPLOYMENT",
    default_model: "gpt-4.1-mini",
    models: ["gpt-4.1-mini"],
    price_in: 0.4,
    price_out: 1.6,
    note: "Keeps traffic inside your own cloud tenant.",
  },
  {
    id: "ollama",
    label: "Local",
    kind: "openai",
    base_url: "http://127.0.0.1:11434",
    key_env: "ELLA_OLLAMA_KEY",
    model_env: "ELLA_OLLAMA_MODEL",
    default_model: "llama3.1",
    models: ["llama3.1"],
    price_in: 0.0,
    price_out: 0.0,
    note: "Offline brain: no key, no cost, nothing leaves the machine.",
  },
  {
    id: "custom",
    label: "Custom",
    kind: "openai",
    base_url: "",
    key_env: "ELLA_CUSTOM_LLM_KEY",
    model_env: "ELLA_CUSTOM_LLM_MODEL",
    default_model: "default",
    models: ["default"],
    price_in: 0.0,
    price_out: 0.0,
    note: "Any OpenAI-compatible URL: vLLM, LM Studio, your own gateway.",
  },
];

export const BY_ID = new Map(REGISTRY.map((p) => [p.id, p]));
const DEFAULT_CHAIN = ["google", "anthropic", "openai", "openrouter", "groq", "deepseek", "ollama"];

const turns: Array<Record<string, unknown>> = [];
const totals: Record<string, { calls: number; tokens_in: number; tokens_out: number; usd: number }> = {};

export function getGoogleKey(): string {
  for (const k of ["GEMINI_API_KEY", "GOOGLE_API_KEY", "ELLA_GEMINI_KEY"]) {
    const v = (process.env[k] ?? "").trim();
    if (v) return v;
  }
  return "";
}

let cachedAiKey = "";
let cachedAiClient: GoogleGenAI | null = null;

export function getGeminiClient(): GoogleGenAI | null {
  const key = getGoogleKey();
  if (!key) return null;
  if (!cachedAiClient || cachedAiKey !== key) {
    cachedAiKey = key;
    cachedAiClient = new GoogleGenAI({
      apiKey: key,
      httpOptions: {
        headers: {
          "User-Agent": "aistudio-build",
        },
      },
    });
  }
  return cachedAiClient;
}

function keyFor(p: ProviderDef): string {
  if (p.id === "google") return getGoogleKey();
  return (process.env[p.key_env] ?? "").trim();
}

function modelFor(p: ProviderDef): string {
  return (process.env[p.model_env] ?? "").trim() || p.default_model;
}

function isProviderConfigured(p: ProviderDef): boolean {
  if (p.id === "azure") return Boolean(keyFor(p) && (process.env.AZURE_OPENAI_ENDPOINT ?? "").trim());
  if (p.id === "ollama") return Boolean((process.env.ELLA_OLLAMA_URL ?? "").trim());
  if (p.id === "custom") return Boolean((process.env.ELLA_CUSTOM_LLM_URL || process.env.ELLA_LLM_URL || "").trim());
  const k = keyFor(p);
  if (p.id === "openai" && k.startsWith("sk-or-")) return false;
  return Boolean(k);
}

export function chain(): ProviderDef[] {
  const forced = (process.env.ELLA_LLM_PROVIDER ?? "").trim().toLowerCase();
  if (forced && BY_ID.has(forced)) {
    const p = BY_ID.get(forced)!;
    return isProviderConfigured(p) ? [p] : [];
  }
  const raw = (process.env.ELLA_LLM_CHAIN ?? "").split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
  const order = raw.length ? raw : [...DEFAULT_CHAIN];
  if ((process.env.ELLA_LLM_URL || process.env.ELLA_CUSTOM_LLM_URL) && !order.includes("custom")) {
    order.push("custom");
  }
  return order
    .map((id) => BY_ID.get(id))
    .filter((p): p is ProviderDef => Boolean(p && isProviderConfigured(p)));
}

export function configured(): boolean {
  return chain().length > 0;
}

export function catalog() {
  return REGISTRY.map((p) => ({
    id: p.id,
    label: p.label,
    kind: p.kind,
    configured: isProviderConfigured(p),
    model: modelFor(p),
    models: p.models,
    key_env: p.key_env,
    model_env: p.model_env,
    note: p.note,
    price_in: p.price_in,
    price_out: p.price_out,
  }));
}

export function ledger() {
  const usdAll = Object.values(totals).reduce((acc, t) => acc + t.usd, 0);
  return {
    totals,
    recent: turns.slice(-20),
    usd_all: Number(usdAll.toFixed(6)),
  };
}

export function status() {
  const provs = chain();
  return {
    configured: provs.length > 0,
    chain: provs.map((p) => p.id),
    primary: provs[0]?.id ?? "",
    max_tokens: Number(process.env.ELLA_LLM_MAX_TOKENS || 500) || 500,
    ...ledger(),
  };
}

function recordTurn(entry: {
  provider: string;
  model: string;
  tokens_in: number;
  tokens_out: number;
  usd: number;
  ms: number;
}) {
  turns.push({ ts: Date.now() / 1000, ...entry });
  if (turns.length > 200) turns.splice(0, turns.length - 200);
  if (!totals[entry.provider]) {
    totals[entry.provider] = { calls: 0, tokens_in: 0, tokens_out: 0, usd: 0 };
  }
  const t = totals[entry.provider];
  t.calls += 1;
  t.tokens_in += entry.tokens_in;
  t.tokens_out += entry.tokens_out;
  t.usd = Number((t.usd + entry.usd).toFixed(6));
}

function splitSystem(messages: ChatMessage[]) {
  const system = messages.filter((m) => m.role === "system").map((m) => m.content).join("\n");
  const rest = messages.filter((m) => m.role !== "system");
  return { system, rest };
}

function withTimeout<T>(promise: Promise<T>, ms: number, label: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const t = setTimeout(() => reject(new Error(`${label} timed out after ${ms}ms`)), ms);
    promise.then(
      (v) => { clearTimeout(t); resolve(v); },
      (e) => { clearTimeout(t); reject(e); }
    );
  });
}

async function callGoogle(
  p: ProviderDef,
  messages: ChatMessage[],
  model: string,
  jsonMode: boolean,
  thinking: "low" | "medium" = "low"
): Promise<{ text: string; tin: number; tout: number }> {
  const ai = getGeminiClient();
  if (!ai) throw new Error("GEMINI_API_KEY not configured");
  const { system, rest } = splitSystem(messages);
  const contents = rest.map((m) => ({
    role: m.role === "assistant" ? "model" : "user",
    parts: [{ text: m.content }],
  }));
  const config: Record<string, unknown> = {
    thinkingConfig: {
      thinkingLevel: thinking === "medium" ? ThinkingLevel.MEDIUM : ThinkingLevel.LOW,
    },
  };
  if (system) config.systemInstruction = system;
  if (jsonMode) config.responseMimeType = "application/json";

  const primaryModel = model || "gemini-4-hydrogen";
  const candidateModels = primaryModel === "gemini-4-hydrogen"
    ? ["gemini-4-hydrogen", "gemini-3.1-flash-lite"]
    : [primaryModel];

  let lastErr: unknown;
  for (let i = 0; i < candidateModels.length; i++) {
    const m = candidateModels[i];
    const msLimit = i === 0 && candidateModels.length > 1 ? 7_500 : 12_000;
    try {
      const response = await withTimeout(
        ai.models.generateContent({
          model: m,
          contents: contents.length ? contents : "Hello",
          config,
        }),
        msLimit,
        `google/${m}`
      );
      const text = (response.text ?? "").trim();
      const usage = response.usageMetadata;
      return {
        text,
        tin: usage?.promptTokenCount ?? 0,
        tout: usage?.candidatesTokenCount ?? 0,
      };
    } catch (err) {
      lastErr = err;
      const msg = err instanceof Error ? err.message : String(err);
      if (!/503|429|UNAVAILABLE|high demand|overloaded|timed out/i.test(msg)) {
        throw err;
      }
    }
  }
  throw lastErr;
}

async function callAnthropic(
  p: ProviderDef,
  messages: ChatMessage[],
  model: string,
  temperature: number,
  maxTokens: number,
  jsonMode: boolean
): Promise<{ text: string; tin: number; tout: number }> {
  const { system, rest } = splitSystem(messages);
  const sysPrompt = jsonMode ? `${system}\nReturn only a JSON object.`.trim() : system;
  const res = await fetch(p.base_url, {
    method: "POST",
    signal: AbortSignal.timeout(15_000),
    headers: {
      "x-api-key": keyFor(p),
      "anthropic-version": "2023-06-01",
      "content-type": "application/json",
    },
    body: JSON.stringify({
      model,
      max_tokens: maxTokens,
      temperature,
      ...(sysPrompt ? { system: sysPrompt } : {}),
      messages: rest.map((m) => ({ role: m.role, content: m.content })),
    }),
  });
  if (!res.ok) throw new Error(`${res.status}: ${(await res.text()).slice(0, 200)}`);
  const data = (await res.json()) as {
    content?: Array<{ type?: string; text?: string }>;
    usage?: { input_tokens?: number; output_tokens?: number };
  };
  const text = (data.content ?? [])
    .filter((c) => c.type === "text")
    .map((c) => c.text ?? "")
    .join("")
    .trim();
  return {
    text,
    tin: data.usage?.input_tokens ?? 0,
    tout: data.usage?.output_tokens ?? 0,
  };
}

async function callOpenAI(
  p: ProviderDef,
  messages: ChatMessage[],
  model: string,
  temperature: number,
  maxTokens: number,
  jsonMode: boolean
): Promise<{ text: string; tin: number; tout: number }> {
  let url = "";
  const headers: Record<string, string> = { "content-type": "application/json" };
  if (p.kind === "azure") {
    const endpoint = (process.env.AZURE_OPENAI_ENDPOINT ?? "").replace(/\/+$/, "");
    url = `${endpoint}/openai/deployments/${model}/chat/completions?api-version=2024-08-01-preview`;
    headers["api-key"] = keyFor(p);
  } else {
    const rawBase =
      p.id === "custom"
        ? process.env.ELLA_LLM_URL || process.env.ELLA_CUSTOM_LLM_URL || p.base_url
        : p.id === "ollama"
        ? process.env.ELLA_OLLAMA_URL || p.base_url
        : p.base_url;
    const base = rawBase.replace(/\/+$/, "");
    url = base.endsWith("/chat/completions") ? base : `${base}/chat/completions`;
    if (keyFor(p)) headers.authorization = `Bearer ${keyFor(p)}`;
    if (p.id === "openrouter") headers["X-Title"] = "ELLA";
  }
  const body: Record<string, unknown> = {
    model,
    messages,
    temperature,
    max_tokens: maxTokens,
    stream: false,
  };
  if (jsonMode) body.response_format = { type: "json_object" };

  const res = await fetch(url, {
    method: "POST",
    signal: AbortSignal.timeout(15_000),
    headers,
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`${res.status}: ${(await res.text()).slice(0, 200)}`);
  const data = (await res.json()) as {
    choices?: Array<{ message?: { content?: string } }>;
    usage?: { prompt_tokens?: number; completion_tokens?: number };
  };
  const text = (data.choices?.[0]?.message?.content ?? "").trim();
  return {
    text,
    tin: data.usage?.prompt_tokens ?? 0,
    tout: data.usage?.completion_tokens ?? 0,
  };
}

export async function chat(
  messages: ChatMessage[],
  opts: {
    temperature?: number;
    maxTokens?: number;
    jsonMode?: boolean;
    thinking?: "low" | "medium";
    only?: string | null;
  } = {}
): Promise<Reply | null> {
  const provs = opts.only && BY_ID.has(opts.only)
    ? isProviderConfigured(BY_ID.get(opts.only)!) ? [BY_ID.get(opts.only)!] : []
    : chain();
  if (provs.length === 0) return null;

  const maxTokens = Math.min(opts.maxTokens || Number(process.env.ELLA_LLM_MAX_TOKENS || 500), 4000);
  const temperature = opts.temperature ?? 0.6;
  const jsonMode = Boolean(opts.jsonMode);
  const thinking = opts.thinking ?? "low";
  const attempts: string[] = [];

  for (const p of provs) {
    const model = (process.env.ELLA_LLM_MODEL ?? "").trim() || modelFor(p);
    const t0 = performance.now();
    try {
      let out: { text: string; tin: number; tout: number };
      if (p.kind === "google") {
        out = await callGoogle(p, messages, model, jsonMode, thinking);
      } else if (p.kind === "anthropic") {
        out = await callAnthropic(p, messages, model, temperature, maxTokens, jsonMode);
      } else {
        out = await callOpenAI(p, messages, model, temperature, maxTokens, jsonMode);
      }
      if (!out.text) {
        attempts.push(`${p.id}: empty reply`);
        continue;
      }
      const ms = Math.round(performance.now() - t0);
      const usd = (out.tin / 1_000_000) * p.price_in + (out.tout / 1_000_000) * p.price_out;
      recordTurn({ provider: p.id, model, tokens_in: out.tin, tokens_out: out.tout, usd, ms });
      return {
        text: out.text,
        provider: p.id,
        model,
        tokens_in: out.tin,
        tokens_out: out.tout,
        usd,
        ms,
        attempts,
      };
    } catch (err) {
      attempts.push(`${p.id}: ${err instanceof Error ? err.message.slice(0, 140) : String(err)}`);
    }
  }
  return {
    text: "",
    provider: "",
    model: "",
    tokens_in: 0,
    tokens_out: 0,
    usd: 0,
    ms: 0,
    attempts,
  };
}

export function parseJson(text: string | null | undefined): Record<string, unknown> | null {
  if (!text) return null;
  let t = text.trim();
  if (t.startsWith("```")) {
    const parts = t.split("```");
    t = parts[1] ?? t;
    t = t.replace(/^json\s*/i, "");
  }
  const start = t.indexOf("{");
  const end = t.lastIndexOf("}");
  if (start < 0 || end <= start) return null;
  try {
    return JSON.parse(t.slice(start, end + 1)) as Record<string, unknown>;
  } catch {
    return null;
  }
}
