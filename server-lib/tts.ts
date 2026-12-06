import crypto from "node:crypto";
import { GoogleGenAI } from "@google/genai";
import { getGoogleKey } from "./providers.ts";

export type Delivery = {
  pace?: number;
  pitch?: number;
  intensity?: number | null;
  breath?: number;
  voice?: string;
  provider?: string;
  emotion?: string;
};

export type Context = {
  previous?: string;
  next?: string;
};

type Preset = {
  stability: number;
  similarity: number;
  style: number;
  speed: number;
  pitch: number;
  volume: number;
  emotion: string[];
  voice: string;
  softening: number;
  said: string;
};

const PRESETS: Record<string, Preset> = {
  night: { stability: 0.32, similarity: 0.82, style: 0.62, speed: 0.92, pitch: -2, volume: 1.0, emotion: ["whisper", "calm"], voice: "", softening: 0.62, said: "" },
  warm: { stability: 0.45, similarity: 0.80, style: 0.45, speed: 0.97, pitch: 0, volume: 1.0, emotion: ["happy"], voice: "", softening: 0.35, said: "" },
  studio: { stability: 0.60, similarity: 0.85, style: 0.25, speed: 1.00, pitch: 0, volume: 1.0, emotion: ["calm"], voice: "", softening: 0.10, said: "" },
  playful: { stability: 0.38, similarity: 0.78, style: 0.72, speed: 1.06, pitch: 2, volume: 1.0, emotion: ["happy", "surprised"], voice: "", softening: 0.22, said: "" },
};

const ALIASES: Record<string, string> = {
  dawn: "studio",
  day: "studio",
  evening: "warm",
  night: "night",
};

const SUPPORTED_TAGS = new Set([
  "laughs", "laughs harder", "starts laughing", "wheezing", "whispers", "shouts",
  "sighs", "exhales", "exhales sharply", "gasps", "clears throat", "snorts",
  "sarcastic", "curious", "excited", "happy", "sad", "angry", "crying",
  "mischievously", "softly", "rushed", "drawn out", "thoughtful", "surprised",
  "chuckles", "pause", "short pause", "long pause",
]);

const EMOTION_CUES: Record<string, string[]> = {
  seductive: ["dil se", "jaan", "pyar", "paas aao", "raat ko", "miss kiya", "babe", "darling", "love", "close to me"],
  caring: ["aram", "thak gaye", "pani pi", "so jao", "khana kha", "bhookh", "take care", "tired", "rest well", "breathe"],
  playful: ["haha", "mazaa", "mazedaar", "joke", "kya baat", "wah wah", "acha joke", "plot twist"],
  excited: ["zabardast", "shabash", "ho gaya", "finally", "great", "amazing", "perfect", "well done"],
  apologetic: ["sorry", "meri ghalti", "galti ho gayi", "maaf", "my fault", "mistake"],
  urgent: ["abhi", "turant", "jaldi", "urgent", "crash", "broken", "alert", "right now"],
  focused: ["code", "build", "test", "file", "deploy", "commit", "fix", "error", "log"],
};

const EMOTION_MAP: Record<string, { minimax: string; style: number; stability: number }> = {
  seductive: { minimax: "whisper", style: 0.15, stability: -0.1 },
  warm: { minimax: "happy", style: 0.05, stability: 0.0 },
  caring: { minimax: "calm", style: -0.05, stability: 0.06 },
  playful: { minimax: "happy", style: 0.12, stability: -0.05 },
  excited: { minimax: "happy", style: 0.15, stability: -0.08 },
  apologetic: { minimax: "sad", style: -0.05, stability: 0.05 },
  urgent: { minimax: "calm", style: 0.08, stability: -0.04 },
  focused: { minimax: "calm", style: -0.1, stability: 0.08 },
};

const GEMINI_DIRECTIONS: Record<string, string> = {
  seductive: "in a low, breathy, intimate voice, close to the microphone",
  warm: "warmly and gently, as if glad they came",
  caring: "softly and kindly, unhurried",
  playful: "playfully, with a smile you can hear",
  excited: "with bright, real energy",
  apologetic: "quietly and sincerely, a little sorry",
  urgent: "quickly and firmly, but not shouting",
  focused: "calmly and precisely, level and clear",
  happy: "warmly, with a light smile",
  sad: "softly and sadly",
  calm: "calmly and evenly",
  whisper: "in a whisper, close to the microphone",
};

const DEFAULT_CHAIN = ["elevenlabs", "gemini", "minimax", "openai", "cartesia", "deepgram", "playht", "azure", "custom"];

const cache = new Map<string, { audio: Buffer; mime: string; provider: string }>();

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

export function speakable(text: string): string {
  let s = String(text || "");
  s = s.replace(/```[\s\S]*?```/g, " ");
  s = s.replace(/`([^`]+)`/g, "$1");
  s = s.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1");
  s = s.replace(/\*\*([^*]+)\*\*/g, "$1");
  s = s.replace(/(^|\s)[*_]{1,2}([^*_]+)[*_]{1,2}(?=\s|$)/g, "$1$2");
  s = s.replace(/^#{1,6}\s+/gm, "");
  s = s.replace(/^\s*(?:[-*•]|\d+[.)])\s+/gm, "");
  s = s.replace(/https?:\/\/\S+/g, "a link");
  s = s.replace(/\b([\w-]+)\.(js|ts|tsx|jsx|py|json|md|css|html|sh|yml|yaml|sql|toml|env|lock|txt|png|jpg|svg)\b/gi, "$1 dot $2");
  s = s.replace(/([A-Za-z0-9])_+([A-Za-z0-9])/g, "$1 $2");
  s = s.replace(/\s*&\s*/g, " and ").replace(/→|->/g, " to ");
  s = s.replace(/(\d)\s*%/g, "$1 percent");
  s = s.replace(/\s+([,.;:!?…])/g, "$1");
  return s.replace(/\s{2,}/g, " ").trim();
}

export function stripTags(text: string): string {
  return (text || "").replace(/\[([^\[\]]{1,40})\]/g, " ").replace(/\s{2,}/g, " ").trim();
}

function inferEmotion(text: string): string {
  const s = (text || "").toLowerCase();
  let best = "";
  let bestScore = 0;
  for (const [name, cues] of Object.entries(EMOTION_CUES)) {
    let score = 0;
    for (const c of cues) {
      if (s.includes(c)) score += c.length > 5 ? 2 : 1;
    }
    if (score > bestScore) {
      best = name;
      bestScore = score;
    }
  }
  return bestScore >= 2 ? best : "";
}

function resolvePreset(style: string, delivery?: Delivery, text = ""): Preset {
  const key = ALIASES[(style || "").toLowerCase()] ?? (style || "").toLowerCase();
  const base = PRESETS[key] ?? PRESETS.night;
  const emo = (delivery?.emotion || "").trim().toLowerCase() || inferEmotion(text);
  if (!delivery && !emo) return base;
  const pace = clamp(Number(delivery?.pace ?? 1.0), 0.6, 1.4);
  const breath = clamp(Number(delivery?.breath ?? 0.0), 0.0, 1.0);
  const intensity = delivery?.intensity != null ? clamp(Number(delivery.intensity), 0, 1) : base.style;
  const shift = EMOTION_MAP[emo];
  const first = shift?.minimax || emo;
  const emotion = first ? [first, ...base.emotion.filter((e) => e !== first)].slice(0, 6) : [...base.emotion];
  return {
    ...base,
    said: emo,
    emotion,
    stability: clamp(base.stability - breath * 0.12 + (shift?.stability ?? 0), 0.05, 0.95),
    style: clamp(base.style * 0.6 + intensity * 0.4 + (shift?.style ?? 0), 0, 1),
    speed: clamp(base.speed * pace, 0.5, 1.5),
    pitch: clamp(base.pitch + Math.round(Number(delivery?.pitch ?? 0)), -12, 12),
    voice: (delivery?.voice || "").trim() || base.voice,
    softening: clamp(base.softening * 0.5 + (breath * 0.7 + (1 - intensity) * 0.3) * 0.5, 0, 1),
  };
}

export function getElevenKey(): string {
  return (process.env.ELLA_ELEVEN_KEY || process.env.ELEVENLABS_API_KEY || process.env.ELEVEN_API_KEY || "").trim();
}

function hasProvider(name: string): boolean {
  if (name === "elevenlabs") return Boolean(getElevenKey());
  if (name === "minimax") return Boolean(process.env.ELLA_MINIMAX_KEY && process.env.ELLA_MINIMAX_GROUP);
  if (name === "openai") {
    const k = (process.env.OPENAI_API_KEY || "").trim();
    return Boolean(k && !k.startsWith("sk-or-"));
  }
  if (name === "gemini") return Boolean(getGoogleKey());
  if (name === "cartesia") return Boolean(process.env.CARTESIA_API_KEY);
  if (name === "deepgram") return Boolean(process.env.DEEPGRAM_API_KEY);
  if (name === "playht") return Boolean(process.env.PLAYHT_API_KEY && process.env.PLAYHT_USER_ID);
  if (name === "azure") return Boolean(process.env.AZURE_SPEECH_KEY && process.env.AZURE_SPEECH_REGION);
  if (name === "custom") return Boolean(process.env.ELLA_TTS_URL);
  return false;
}

function chainNames(): string[] {
  const raw = (process.env.ELLA_TTS_CHAIN ?? "").split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
  const filtered = raw.filter((n) => DEFAULT_CHAIN.includes(n));
  return filtered.length ? filtered : DEFAULT_CHAIN;
}

export type VoiceChoice = {
  id: string;
  name: string;
  provider: "elevenlabs" | "gemini" | "openai";
  note: string;
  configured: boolean;
};

export const GEMINI_HUMAN_VOICES: Array<{ id: string; name: string; note: string }> = [
  { id: "Aoede", name: "Aoede", note: "Warm, breezy, natural female" },
  { id: "Kore", name: "Kore", note: "Firm, clear, expressive female" },
  { id: "Leda", name: "Leda", note: "Soft, gentle, youthful female" },
  { id: "Zephyr", name: "Zephyr", note: "Bright, lively, conversational" },
  { id: "Puck", name: "Puck", note: "Upbeat, playful, expressive" },
  { id: "Charon", name: "Charon", note: "Calm, deep, grounded" },
  { id: "Fenrir", name: "Fenrir", note: "Warm, steady, conversational" },
];

const GEMINI_VOICE_IDS = new Set(GEMINI_HUMAN_VOICES.map((v) => v.id));

export const ELEVEN_PRESET_VOICES: Array<{ id: string; name: string; note: string }> = [
  { id: "cgSgspJ2msm6clMCkdW9", name: "Jessica", note: "Playful, bright, conversational female" },
  { id: "EXAVITQu4vr4xnSDxMaL", name: "Sarah", note: "Mature, reassuring, warm female" },
  { id: "hpp4J3VqNfWAUOO0d1Us", name: "Bella", note: "Professional, bright, warm female" },
  { id: "XrExE9yKIg1WjnnlVkGX", name: "Matilda", note: "Warm, knowledgeable, expressive female" },
  { id: "Xb7hH8MSUJpSbSDYk0k2", name: "Alice", note: "Clear, engaging British female" },
  { id: "FGY2WhTYpPnrIDTdsKH5", name: "Laura", note: "Enthusiast, natural female" },
  { id: "SAz9YHcvj6GT2YYXdXww", name: "River", note: "Relaxed, calm, conversational" },
  { id: "JBFqnCBsd6RMkjVDRZzb", name: "George", note: "Warm British storyteller" },
  { id: "CwhRBWXzGAHq8TQ4Fs17", name: "Roger", note: "Laid-back, casual, resonant" },
];

const ELEVEN_FALLBACK_VOICE = "cgSgspJ2msm6clMCkdW9";
let cachedElevenVoices: { key: string; at: number; items: VoiceChoice[] } | null = null;

export async function listVoices(): Promise<VoiceChoice[]> {
  const elevenReady = hasProvider("elevenlabs");
  const geminiReady = hasProvider("gemini");
  const openaiReady = hasProvider("openai");

  let elevenItems: VoiceChoice[] = ELEVEN_PRESET_VOICES.map((v) => ({
    ...v,
    provider: "elevenlabs" as const,
    configured: elevenReady,
  }));

  const elevenKey = getElevenKey();
  if (elevenKey) {
    if (cachedElevenVoices && cachedElevenVoices.key === elevenKey && Date.now() - cachedElevenVoices.at < 60_000) {
      elevenItems = cachedElevenVoices.items;
    } else {
      try {
        const res = await fetch("https://api.elevenlabs.io/v1/voices", {
          headers: { "xi-api-key": elevenKey },
        });
        if (res.ok) {
          const data = (await res.json()) as {
            voices?: Array<{
              voice_id?: string;
              name?: string;
              category?: string;
              labels?: Record<string, string>;
            }>;
          };
          const live = (data.voices ?? [])
            .filter((v) => v.voice_id && v.name && v.category !== "professional")
            .slice(0, 24)
            .map((v) => {
              const shortName = String(v.name).split(" - ")[0].trim();
              const desc = String(v.name).includes(" - ")
                ? String(v.name).split(" - ").slice(1).join(" - ").trim()
                : [v.labels?.descriptive, v.labels?.accent, v.labels?.gender].filter(Boolean).join(", ");
              return {
                id: String(v.voice_id),
                name: shortName,
                provider: "elevenlabs" as const,
                note: desc || v.category || "ElevenLabs voice",
                configured: true,
              };
            });
          if (live.length) {
            elevenItems = live;
            cachedElevenVoices = { key: elevenKey, at: Date.now(), items: live };
          }
        }
      } catch {
        // fall back to curated premade catalog
      }
    }
  }

  const geminiItems: VoiceChoice[] = GEMINI_HUMAN_VOICES.map((v) => ({
    ...v,
    provider: "gemini" as const,
    configured: geminiReady,
  }));

  const openaiItems: VoiceChoice[] = openaiReady
    ? [
        { id: "nova", name: "Nova", provider: "openai", note: "Warm, natural female", configured: true },
        { id: "shimmer", name: "Shimmer", provider: "openai", note: "Clear, bright female", configured: true },
        { id: "sage", name: "Sage", provider: "openai", note: "Calm, thoughtful", configured: true },
      ]
    : [];

  return [...elevenItems, ...geminiItems, ...openaiItems];
}

export function status() {
  const meta: Record<string, { label: string; voices: string[]; note: string }> = {
    elevenlabs: { label: "ElevenLabs", voices: ELEVEN_PRESET_VOICES.map((v) => v.id), note: "Most expressive; best emotion range." },
    minimax: { label: "MiniMax", voices: ["English_Graceful_Lady", "English_Soft_Sister"], note: "Warm, breathy; cheap for long answers." },
    openai: { label: "OpenAI", voices: ["nova", "shimmer", "sage", "coral"], note: "Steerable with a plain-English instruction." },
    gemini: { label: "Gemini", voices: GEMINI_HUMAN_VOICES.map((v) => v.id), note: "Natural prosody via Gemini 3.8 Flash Lite TTS." },
    cartesia: { label: "Cartesia", voices: [], note: "Lowest latency (Sonic)." },
    deepgram: { label: "Deepgram Aura", voices: ["aura-asteria-en", "aura-luna-en"], note: "Fast conversation-tuned voice." },
    playht: { label: "PlayHT", voices: [], note: "Cloned voices." },
    azure: { label: "Azure Speech", voices: ["en-US-AvaMultilingualNeural", "en-GB-SoniaNeural"], note: "SSML emphasis and rate." },
    custom: { label: "Custom", voices: [], note: "Any OpenAI-compatible /audio/speech endpoint." },
  };
  return {
    providers: chainNames().map((name) => ({
      name,
      configured: hasProvider(name),
      ...(meta[name] ?? { label: name, voices: [], note: "" }),
    })),
    presets: Object.keys(PRESETS),
    default: "night",
    chain: chainNames(),
  };
}

export function metrics() {
  return {
    cached_lines: cache.size,
    providers: status().providers,
  };
}

let cachedTtsKey = "";
let cachedTtsAi: GoogleGenAI | null = null;

function getTtsAi(): GoogleGenAI | null {
  const key = getGoogleKey();
  if (!key) return null;
  if (!cachedTtsAi || cachedTtsKey !== key) {
    cachedTtsKey = key;
    cachedTtsAi = new GoogleGenAI({
      apiKey: key,
      apiVersion: "v1beta",
      httpOptions: {
        headers: {
          "User-Agent": "aistudio-build",
        },
      },
    });
  }
  return cachedTtsAi;
}

function isValidElevenVoiceId(v: string): boolean {
  return Boolean(v) && !/^(sk[-_]|AIza|gsk_|xai-)/i.test(v) && /^[A-Za-z0-9_-]{8,64}$/.test(v);
}

async function synthElevenLabs(text: string, p: Preset, ctx?: Context): Promise<{ audio: Buffer; mime: string }> {
  const candidate = p.voice && !GEMINI_VOICE_IDS.has(p.voice) && isValidElevenVoiceId(p.voice) ? p.voice : "";
  const envVoice = process.env.ELLA_ELEVEN_VOICE && isValidElevenVoiceId(process.env.ELLA_ELEVEN_VOICE) ? process.env.ELLA_ELEVEN_VOICE : "";
  const voice = candidate || envVoice || ELEVEN_FALLBACK_VOICE;
  const model = process.env.ELLA_ELEVEN_MODEL || "eleven_multilingual_v2";
  const isTagModel = model.toLowerCase().startsWith("eleven_v3") || model.toLowerCase().startsWith("eleven_v4");
  const buildBody = () => {
    const body: Record<string, unknown> = {
      text: isTagModel ? text : stripTags(text),
      model_id: model,
      voice_settings: {
        stability: p.stability,
        similarity_boost: p.similarity,
        style: p.style,
        speed: clamp(p.speed, 0.7, 1.2),
        use_speaker_boost: true,
      },
    };
    if (ctx && !isTagModel) {
      if (ctx.previous) body.previous_text = stripTags(ctx.previous).slice(-500);
      if (ctx.next) body.next_text = stripTags(ctx.next).slice(0, 500);
    }
    return JSON.stringify(body);
  };
  const callVoice = (voiceId: string) =>
    fetch(`https://api.elevenlabs.io/v1/text-to-speech/${encodeURIComponent(voiceId)}?output_format=mp3_44100_128`, {
      method: "POST",
      signal: AbortSignal.timeout(9500),
      headers: {
        "xi-api-key": getElevenKey(),
        "content-type": "application/json",
        accept: "audio/mpeg",
      },
      body: buildBody(),
    });
  let res = await callVoice(voice);
  if (res.status === 429) {
    await new Promise((r) => setTimeout(r, 450));
    res = await callVoice(voice);
  }
  if ((res.status === 402 || res.status === 404) && voice !== ELEVEN_FALLBACK_VOICE) {
    res = await callVoice(ELEVEN_FALLBACK_VOICE);
  }
  if (!res.ok) throw new Error(`elevenlabs ${res.status}: ${(await res.text()).slice(0, 140)}`);
  const audio = Buffer.from(await res.arrayBuffer());
  if (!audio.length) throw new Error("empty audio");
  return { audio, mime: "audio/mpeg" };
}

export async function testElevenLabs(voice?: string): Promise<{ ok: boolean; detail: string }> {
  if (!getElevenKey()) return { ok: false, detail: "ElevenLabs key not configured" };
  try {
    const preset = voice ? { ...PRESETS.warm, voice } : PRESETS.warm;
    const out = await synthElevenLabs("Ready.", preset);
    return { ok: true, detail: `ready · ElevenLabs (${out.audio.length} bytes)` };
  } catch (err) {
    return { ok: false, detail: err instanceof Error ? err.message : String(err) };
  }
}

async function synthMiniMax(text: string, p: Preset): Promise<{ audio: Buffer; mime: string }> {
  const group = process.env.ELLA_MINIMAX_GROUP || "";
  const voice = p.voice || process.env.ELLA_MINIMAX_VOICE || "English_Graceful_Lady";
  const model = process.env.ELLA_MINIMAX_MODEL || "speech-02-hd";
  const body = {
    model,
    text: stripTags(text),
    stream: false,
    voice_setting: {
      voice_id: voice,
      speed: p.speed,
      vol: p.volume,
      pitch: p.pitch,
      emotion: p.emotion[0] || "calm",
    },
    audio_setting: { sample_rate: 32000, bitrate: 128000, format: "mp3", channel: 1 },
  };
  const res = await fetch(`https://api.minimax.io/v1/t2a_v2?GroupId=${encodeURIComponent(group)}`, {
    method: "POST",
    signal: AbortSignal.timeout(9500),
    headers: {
      Authorization: `Bearer ${process.env.ELLA_MINIMAX_KEY || ""}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`minimax ${res.status}`);
  const data = (await res.json()) as { data?: { audio?: string } };
  const hex = data.data?.audio || "";
  if (!hex) throw new Error("no minimax audio");
  return { audio: Buffer.from(hex, "hex"), mime: "audio/mpeg" };
}

async function synthOpenAI(text: string, p: Preset): Promise<{ audio: Buffer; mime: string }> {
  const model = process.env.ELLA_OPENAI_TTS_MODEL || "gpt-4o-mini-tts";
  const voice = p.voice || process.env.ELLA_OPENAI_VOICE || "nova";
  const body: Record<string, unknown> = {
    model,
    voice,
    input: stripTags(text),
    speed: p.speed,
    response_format: "mp3",
  };
  if (model.startsWith("gpt-4o")) {
    body.instructions = `Speak as a close, warm female assistant. Delivery: ${p.style > 0.55 ? "breathy, intimate" : "calm, clear"}.`;
  }
  const res = await fetch("https://api.openai.com/v1/audio/speech", {
    method: "POST",
    signal: AbortSignal.timeout(9500),
    headers: {
      authorization: `Bearer ${process.env.OPENAI_API_KEY || ""}`,
      "content-type": "application/json",
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`openai tts ${res.status}`);
  return { audio: Buffer.from(await res.arrayBuffer()), mime: "audio/mpeg" };
}

async function synthGemini(text: string, p: Preset): Promise<{ audio: Buffer; mime: string }> {
  const ttsAi = getTtsAi();
  if (!ttsAi) throw new Error("GEMINI_API_KEY not configured");
  const candidate = p.voice && GEMINI_VOICE_IDS.has(p.voice) ? p.voice : "";
  const voiceName = candidate || process.env.ELLA_GEMINI_VOICE || "Aoede";
  let styleNote = "";
  for (const name of [p.said, ...p.emotion]) {
    const dir = GEMINI_DIRECTIONS[(name || "").toLowerCase()];
    if (dir) {
      styleNote = dir;
      break;
    }
  }
  const bits: string[] = [];
  if (styleNote) bits.push(styleNote);
  if (p.speed < 0.95) bits.push("a little slower than normal");
  else if (p.speed > 1.05) bits.push("a little faster than normal");
  if (p.softening > 0.6) bits.push("breathy");

  const part: Record<string, unknown> = { text: stripTags(text) };
  if (bits.length > 0) {
    part.speechMetadata = { style: bits.join(", ") };
  }

  let lastErr: unknown;
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const response = await Promise.race([
        ttsAi.models.generateContent({
          model: "gemini-3.8-flash-lite-tts",
          contents: [{ role: "user", parts: [part] }],
          config: {
            responseModalities: ["AUDIO"],
            speechConfig: {
              voiceConfig: {
                prebuiltVoiceConfig: { voiceName },
              },
            },
          } as Record<string, unknown>,
        }),
        new Promise<never>((_, reject) => setTimeout(() => reject(new Error("gemini tts timeout")), 11_000)),
      ]);

      const base64Audio = response.candidates?.[0]?.content?.parts?.[0]?.inlineData?.data;
      if (!base64Audio) throw new Error("no audio returned from Gemini TTS");
      return { audio: Buffer.from(base64Audio, "base64"), mime: "audio/wav" };
    } catch (err) {
      lastErr = err;
      if (attempt === 0) {
        await new Promise((r) => setTimeout(r, 250));
      }
    }
  }
  throw lastErr;
}

export async function testGeminiTts(voice?: string): Promise<{ ok: boolean; detail: string }> {
  if (!getGoogleKey()) return { ok: false, detail: "Google AI Studio (GEMINI_API_KEY) not configured" };
  try {
    const preset = voice ? { ...PRESETS.warm, voice } : PRESETS.warm;
    const out = await synthGemini("Ready.", preset);
    return { ok: true, detail: `ready · Gemini TTS (${out.audio.length} bytes)` };
  } catch (err) {
    return { ok: false, detail: err instanceof Error ? err.message : String(err) };
  }
}

async function synthDeepgram(text: string, p: Preset): Promise<{ audio: Buffer; mime: string }> {
  const model = p.voice || process.env.ELLA_DEEPGRAM_VOICE || "aura-asteria-en";
  const res = await fetch(`https://api.deepgram.com/v1/speak?model=${encodeURIComponent(model)}&encoding=mp3`, {
    method: "POST",
    signal: AbortSignal.timeout(9500),
    headers: {
      authorization: `Token ${process.env.DEEPGRAM_API_KEY || ""}`,
      "content-type": "application/json",
    },
    body: JSON.stringify({ text: stripTags(text) }),
  });
  if (!res.ok) throw new Error(`deepgram ${res.status}`);
  return { audio: Buffer.from(await res.arrayBuffer()), mime: "audio/mpeg" };
}

async function synthCustom(text: string, p: Preset): Promise<{ audio: Buffer; mime: string }> {
  let url = (process.env.ELLA_TTS_URL || "").replace(/\/+$/, "");
  if (!url.endsWith("/audio/speech")) url += "/audio/speech";
  const headers: Record<string, string> = { "content-type": "application/json" };
  if (process.env.ELLA_TTS_KEY) headers.authorization = `Bearer ${process.env.ELLA_TTS_KEY}`;
  const res = await fetch(url, {
    method: "POST",
    signal: AbortSignal.timeout(9500),
    headers,
    body: JSON.stringify({
      model: process.env.ELLA_TTS_MODEL || "tts-1",
      voice: p.voice || process.env.ELLA_TTS_VOICE || "alloy",
      input: stripTags(text),
      speed: p.speed,
      response_format: "mp3",
    }),
  });
  if (!res.ok) throw new Error(`custom tts ${res.status}`);
  return { audio: Buffer.from(await res.arrayBuffer()), mime: "audio/mpeg" };
}

export async function synthesize(
  rawText: string,
  style = "night",
  delivery?: Delivery,
  context?: Context
): Promise<{ audio: Buffer; mime: string; provider: string }> {
  const text = speakable((rawText || "").trim()).slice(0, 1200);
  if (!text || !stripTags(text)) {
    const err = new Error("nothing to say");
    (err as Error & { code?: number }).code = 400;
    throw err;
  }

  const p = resolvePreset(style, delivery, text);
  const preferred = (delivery?.provider || process.env.ELLA_TTS_PROVIDER || "").trim().toLowerCase();
  const baseOrder = chainNames();
  const order = [...new Set([
    ...(preferred && DEFAULT_CHAIN.includes(preferred) ? [preferred] : []),
    "elevenlabs",
    "gemini",
    ...baseOrder,
  ])];
  let anyConfigured = false;
  const tried: string[] = [];

  for (const name of order) {
    if (!hasProvider(name)) continue;
    anyConfigured = true;
    const key = crypto
      .createHash("sha256")
      .update(`${name}|${style}|${p.voice}|${JSON.stringify(delivery ?? {})}|${context?.previous ?? ""}|${context?.next ?? ""}|${text}`)
      .digest("hex");
    const hit = cache.get(key);
    if (hit) return hit;

    try {
      let out: { audio: Buffer; mime: string };
      if (name === "elevenlabs") out = await synthElevenLabs(text, p, context);
      else if (name === "minimax") out = await synthMiniMax(text, p);
      else if (name === "openai") out = await synthOpenAI(text, p);
      else if (name === "gemini") out = await synthGemini(text, p);
      else if (name === "deepgram") out = await synthDeepgram(text, p);
      else if (name === "custom") out = await synthCustom(text, p);
      else continue;

      if (cache.size >= 60) {
        const oldest = cache.keys().next().value;
        if (oldest) cache.delete(oldest);
      }
      const result = { ...out, provider: name };
      cache.set(key, result);
      return result;
    } catch (err) {
      tried.push(`${name}: ${err instanceof Error ? err.message : String(err)}`);
    }
  }

  if (!anyConfigured) {
    const err = new Error("no voice provider configured");
    (err as Error & { code?: number }).code = 503;
    throw err;
  }
  const err = new Error(`all voice providers failed: ${tried.join("; ")}`);
  (err as Error & { code?: number }).code = 502;
  throw err;
}

export { SUPPORTED_TAGS };
