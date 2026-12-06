import fs from "node:fs";
import path from "node:path";

export type KeyGroup = "brain" | "voice" | "connectors";

export type KeyDef = {
  name: string;
  label: string;
  group: KeyGroup;
  secret: boolean;
};

export type KeySlot = KeyDef & {
  set: boolean;
  source: "browser" | "env" | "";
  hint: string;
};

const ROOT = process.cwd();
const KEYS_PATH = process.env.ELLA_KEYS_FILE || path.join(ROOT, "var", "keys.json");

const KEY_DEFS: KeyDef[] = [
  // Brain
  { name: "ANTHROPIC_API_KEY", label: "Claude key", group: "brain", secret: true },
  { name: "OPENAI_API_KEY", label: "ChatGPT key", group: "brain", secret: true },
  { name: "GEMINI_API_KEY", label: "Google AI Studio (Gemini) key", group: "brain", secret: true },
  { name: "OPENROUTER_API_KEY", label: "OpenRouter key", group: "brain", secret: true },
  { name: "GROQ_API_KEY", label: "Groq key", group: "brain", secret: true },
  { name: "MISTRAL_API_KEY", label: "Mistral key", group: "brain", secret: true },
  { name: "DEEPSEEK_API_KEY", label: "DeepSeek key", group: "brain", secret: true },
  { name: "AZURE_OPENAI_KEY", label: "Azure OpenAI key", group: "brain", secret: true },
  { name: "AZURE_OPENAI_ENDPOINT", label: "Azure OpenAI endpoint", group: "brain", secret: false },
  { name: "ELLA_OLLAMA_URL", label: "Ollama URL (local brain)", group: "brain", secret: false },
  { name: "ELLA_CUSTOM_LLM_URL", label: "Custom brain URL (OpenAI-compatible)", group: "brain", secret: false },
  { name: "ELLA_CUSTOM_LLM_KEY", label: "Custom brain key", group: "brain", secret: true },
  // Voice
  { name: "ELLA_ELEVEN_KEY", label: "ElevenLabs key", group: "voice", secret: true },
  { name: "ELLA_ELEVEN_VOICE", label: "ElevenLabs voice id", group: "voice", secret: false },
  { name: "ELLA_GEMINI_VOICE", label: "Google AI Studio (Gemini) voice", group: "voice", secret: false },
  { name: "ELLA_TTS_PROVIDER", label: "Preferred voice provider (elevenlabs or gemini)", group: "voice", secret: false },
  { name: "ELLA_MINIMAX_KEY", label: "MiniMax key", group: "voice", secret: true },
  { name: "ELLA_MINIMAX_GROUP", label: "MiniMax group id", group: "voice", secret: false },
  { name: "ELLA_MINIMAX_VOICE", label: "MiniMax voice id", group: "voice", secret: false },
  { name: "CARTESIA_API_KEY", label: "Cartesia key", group: "voice", secret: true },
  { name: "DEEPGRAM_API_KEY", label: "Deepgram key", group: "voice", secret: true },
  { name: "PLAYHT_API_KEY", label: "PlayHT key", group: "voice", secret: true },
  { name: "PLAYHT_USER_ID", label: "PlayHT user id", group: "voice", secret: false },
  { name: "AZURE_SPEECH_KEY", label: "Azure Speech key", group: "voice", secret: true },
  { name: "AZURE_SPEECH_REGION", label: "Azure Speech region", group: "voice", secret: false },
  { name: "ELLA_TTS_URL", label: "Local TTS endpoint", group: "voice", secret: false },
  // Connectors
  { name: "GOOGLE_OAUTH_TOKEN", label: "Google Meet credential", group: "connectors", secret: true },
  { name: "ELLA_CONNECTOR_URL", label: "Custom credential", group: "connectors", secret: false },
];

const KNOWN_NAMES = new Set(KEY_DEFS.map((k) => k.name));
const browserKeys = new Map<string, string>();

function readDisk(): Record<string, string> {
  try {
    if (!fs.existsSync(KEYS_PATH)) return {};
    const parsed = JSON.parse(fs.readFileSync(KEYS_PATH, "utf-8")) as unknown;
    if (!parsed || typeof parsed !== "object") return {};
    const out: Record<string, string> = {};
    for (const [k, v] of Object.entries(parsed)) {
      if (typeof v === "string" && v.trim() && KNOWN_NAMES.has(k)) {
        out[k] = v.trim();
      }
    }
    return out;
  } catch {
    return {};
  }
}

function writeDisk(): void {
  try {
    fs.mkdirSync(path.dirname(KEYS_PATH), { recursive: true });
    const obj: Record<string, string> = {};
    for (const [k, v] of browserKeys.entries()) obj[k] = v;
    fs.writeFileSync(KEYS_PATH, JSON.stringify(obj, null, 2), { encoding: "utf-8", mode: 0o600 });
  } catch {
    // ignore read-only fs errors; in-memory map still works
  }
}

export function loadKeys(): number {
  const data = readDisk();
  let count = 0;
  for (const [name, value] of Object.entries(data)) {
    browserKeys.set(name, value);
    process.env[name] = value;
    count++;
  }
  return count;
}

export function isKnownKey(name: string): boolean {
  return KNOWN_NAMES.has(name);
}

export function keyValue(name: string): string {
  const direct = (process.env[name] ?? "").trim();
  if (direct) return direct;
  if (name === "GEMINI_API_KEY") {
    return (process.env.GOOGLE_API_KEY || process.env.ELLA_GEMINI_KEY || "").trim();
  }
  if (name === "ELLA_ELEVEN_KEY") {
    return (process.env.ELEVENLABS_API_KEY || process.env.ELEVEN_API_KEY || "").trim();
  }
  return "";
}

export function setKeyValue(name: string, raw: string | null | undefined): KeySlot {
  const cleanName = (name ?? "").trim();
  if (!KNOWN_NAMES.has(cleanName)) {
    throw new Error(`${cleanName || "(blank)"} is not a key ELLA uses`);
  }
  const text = (raw ?? "").trim();
  if ((cleanName === "ELLA_ELEVEN_VOICE" || cleanName === "ELLA_GEMINI_VOICE") && /^(sk[-_]|AIza|gsk_|xai-)/i.test(text)) {
    throw new Error("That looks like an API key — paste API keys into ELLA_ELEVEN_KEY or GEMINI_API_KEY, not the voice ID slot.");
  }
  if (text) {
    browserKeys.set(cleanName, text);
    process.env[cleanName] = text;
  } else {
    browserKeys.delete(cleanName);
    delete process.env[cleanName];
  }
  writeDisk();
  return getSlot(cleanName);
}

export function getSlot(name: string): KeySlot {
  const def = KEY_DEFS.find((k) => k.name === name);
  if (!def) throw new Error(`Unknown key ${name}`);
  const val = keyValue(name);
  const src: "browser" | "env" | "" = browserKeys.has(name) ? "browser" : val ? "env" : "";
  const hint = def.secret ? (val.length >= 4 ? `…${val.slice(-4)}` : "") : val;
  return {
    ...def,
    set: Boolean(val),
    source: src,
    hint,
  };
}

export function keyCatalog() {
  const slots = KEY_DEFS.map((d) => getSlot(d.name));
  const groups: KeyGroup[] = ["brain", "voice", "connectors"];
  const ready: Record<KeyGroup, boolean> = {
    brain: slots.some((s) => s.group === "brain" && s.set),
    voice: slots.some((s) => s.group === "voice" && s.set) || Boolean(keyValue("GEMINI_API_KEY") || keyValue("OPENAI_API_KEY")),
    connectors: slots.some((s) => s.group === "connectors" && s.set),
  };
  return { slots, groups, file: KEYS_PATH, ready };
}
