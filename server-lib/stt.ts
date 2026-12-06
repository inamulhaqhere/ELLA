import { GoogleGenAI } from "@google/genai";
import { getGoogleKey } from "./providers.ts";

let cachedSttKey = "";
let cachedSttAi: GoogleGenAI | null = null;

function getSttAi(): GoogleGenAI | null {
  const key = getGoogleKey();
  if (!key) return null;
  if (!cachedSttAi || cachedSttKey !== key) {
    cachedSttKey = key;
    cachedSttAi = new GoogleGenAI({
      apiKey: key,
      apiVersion: "v1beta",
      httpOptions: {
        headers: {
          "User-Agent": "aistudio-build",
        },
      },
    });
  }
  return cachedSttAi;
}

export function sttProviders() {
  const oai = (process.env.OPENAI_API_KEY || "").trim();
  return [
    ["gemini", Boolean(getGoogleKey())] as [string, boolean],
    ["openai", Boolean(oai && !oai.startsWith("sk-or-"))] as [string, boolean],
    ["groq", Boolean(process.env.GROQ_API_KEY)] as [string, boolean],
    ["deepgram", Boolean(process.env.DEEPGRAM_API_KEY)] as [string, boolean],
  ];
}

export function sttStatus() {
  const list = sttProviders();
  return {
    configured: list.some(([, ok]) => ok),
    providers: list,
    max_mb: 12,
  };
}

function cleanTranscript(raw: string): string {
  const t = raw.trim().replace(/^["'`]+|["'`]+$/g, "").trim();
  if (!t || /^(none|empty|silence|silent|no speech|inaudible|\[silence\]|\(silence\))\.?$/i.test(t)) {
    return "";
  }
  return t;
}

export async function transcribeAudio(
  audio: Buffer,
  mime = "audio/webm",
  language = ""
): Promise<{ text: string; language: string; provider: string; ms: number; usd: number }> {
  if (!audio || audio.length === 0) {
    const err = new Error("empty audio");
    (err as Error & { code?: number }).code = 400;
    throw err;
  }
  const started = performance.now();
  const tried: string[] = [];

  // 1. Gemini audio transcription (v1beta required for gemini-3.5-transcribe, fallback to gemini-3.1-flash-lite)
  const ai = getSttAi();
  if (ai) {
    const cleanMime = (mime || "audio/webm").split(";")[0].trim() || "audio/webm";
    const prompt = language
      ? `Transcribe the spoken words accurately in ${language}. If there is only silence or background noise, return EMPTY.`
      : "Transcribe the spoken words accurately (English, Urdu, Hindi, or Roman Urdu). Return ONLY the spoken words. If there is only silence or noise, return EMPTY.";

    for (const model of ["gemini-3.5-transcribe", "gemini-3.1-flash-lite"]) {
      try {
        const response = await Promise.race([
          ai.models.generateContent({
            model,
            contents: {
              parts: [
                {
                  inlineData: {
                    mimeType: cleanMime,
                    data: audio.toString("base64"),
                  },
                },
                { text: prompt },
              ],
            },
          }),
          new Promise<never>((_, reject) => setTimeout(() => reject(new Error(`${model} stt timeout`)), 10_000)),
        ]);
        const text = cleanTranscript(response.text ?? "");
        if (text) {
          return {
            text,
            language: language || "auto",
            provider: `gemini/${model}`,
            ms: Math.round(performance.now() - started),
            usd: 0,
          };
        }
        // Valid response with silence/no-speech -> return empty transcript without erroring
        return {
          text: "",
          language: language || "auto",
          provider: `gemini/${model}`,
          ms: Math.round(performance.now() - started),
          usd: 0,
        };
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        if (/empty, corrupted, or malformed/i.test(msg)) {
          return {
            text: "",
            language: language || "auto",
            provider: `gemini/${model}`,
            ms: Math.round(performance.now() - started),
            usd: 0,
          };
        }
        tried.push(`${model}: ${msg}`);
      }
    }
  }

  // 2. OpenAI Whisper
  const oaiKey = (process.env.OPENAI_API_KEY || "").trim();
  if (oaiKey && !oaiKey.startsWith("sk-or-")) {
    try {
      const fd = new FormData();
      fd.append("model", "whisper-1");
      fd.append("response_format", "json");
      if (language) fd.append("language", language);
      fd.append("file", new Blob([new Uint8Array(audio)], { type: mime || "audio/webm" }), "audio.webm");
      const res = await fetch("https://api.openai.com/v1/audio/transcriptions", {
        method: "POST",
        signal: AbortSignal.timeout(10_000),
        headers: { authorization: `Bearer ${process.env.OPENAI_API_KEY}` },
        body: fd,
      });
      if (!res.ok) throw new Error(`${res.status}`);
      const data = (await res.json()) as { text?: string; language?: string };
      const text = cleanTranscript(data.text || "");
      return {
        text,
        language: data.language || language || "auto",
        provider: "openai",
        ms: Math.round(performance.now() - started),
        usd: 0,
      };
    } catch (err) {
      tried.push(`openai: ${err instanceof Error ? err.message : String(err)}`);
    }
  }

  // 3. Groq Whisper
  if (process.env.GROQ_API_KEY) {
    try {
      const fd = new FormData();
      fd.append("model", process.env.GROQ_STT_MODEL || "whisper-large-v3");
      fd.append("response_format", "json");
      if (language) fd.append("language", language);
      fd.append("file", new Blob([new Uint8Array(audio)], { type: mime || "audio/webm" }), "audio.webm");
      const res = await fetch("https://api.groq.com/openai/v1/audio/transcriptions", {
        method: "POST",
        signal: AbortSignal.timeout(10_000),
        headers: { authorization: `Bearer ${process.env.GROQ_API_KEY}` },
        body: fd,
      });
      if (!res.ok) throw new Error(`${res.status}`);
      const data = (await res.json()) as { text?: string; language?: string };
      const text = cleanTranscript(data.text || "");
      return {
        text,
        language: data.language || language || "auto",
        provider: "groq",
        ms: Math.round(performance.now() - started),
        usd: 0,
      };
    } catch (err) {
      tried.push(`groq: ${err instanceof Error ? err.message : String(err)}`);
    }
  }

  if (tried.length === 0) {
    const err = new Error("no speech-to-text provider configured");
    (err as Error & { code?: number }).code = 503;
    throw err;
  }
  const err = new Error(`speech-to-text failed: ${tried.join(", ")}`);
  (err as Error & { code?: number }).code = 502;
  throw err;
}
