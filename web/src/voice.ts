import { useCallback, useEffect, useRef, useState } from "react";

/* Microphone level, push-to-talk transcript and speech output.
   Level is real: RMS of the analyser buffer mapped to dBFS. */

export type Audio = {
  levelDb: number;
  peakDb: number;
  muted: boolean;
  listening: boolean;
  transcribing: boolean;
  transcript: string;
  supported: boolean;
  error: string;
  start: () => Promise<void>;
  stop: () => void;
  toggle: () => Promise<void>;
  toggleMute: () => void;
};

const toDb = (v: number) => 20 * Math.log10(Math.max(v, 1e-6));

/* ── Speaking state & echo-gating shared between audio input & output ── */
let speakingActive = false;
let speakingStartedAt = 0;
let speakingEndedAt = 0;
let activeSpokenNormalized = "";
const speakingListeners = new Set<(speaking: boolean) => void>();

function setSpeakingState(on: boolean, text = "") {
  speakingActive = on;
  if (on) {
    speakingStartedAt = Date.now();
    activeSpokenNormalized = text
      .toLowerCase()
      .replace(/[^\p{L}\p{N}\s]/gu, " ")
      .replace(/\s+/g, " ")
      .trim();
  } else {
    speakingEndedAt = Date.now();
  }
  speakingListeners.forEach((fn) => fn(on));
}

export function isSpeakingNow(): boolean {
  return speakingActive;
}

export function subscribeSpeaking(fn: (speaking: boolean) => void): () => void {
  speakingListeners.add(fn);
  fn(speakingActive);
  return () => speakingListeners.delete(fn);
}

function normalizePhrase(s: string): string {
  return s
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export function isSelfEcho(heard: string): boolean {
  const clean = normalizePhrase(heard);
  if (!clean) return true;
  const now = Date.now();
  const nearSpeech = speakingActive || now - speakingEndedAt < 650;
  if (!nearSpeech || !activeSpokenNormalized) return false;

  const words = clean.split(" ").filter(Boolean);
  if (speakingActive && now - speakingStartedAt < 450 && words.length <= 1 && clean.length < 8) {
    return true;
  }

  if (activeSpokenNormalized.includes(clean)) return true;

  const spokenWords = new Set(activeSpokenNormalized.split(" ").filter((w) => w.length >= 2));
  const meaningful = words.filter((w) => w.length >= 2);
  if (!meaningful.length) return true;
  let overlap = 0;
  for (const w of meaningful) {
    if (spokenWords.has(w)) overlap++;
  }
  return overlap / meaningful.length >= 0.65;
}

export function useAudio(
  onLevel?: (db: number, peak: number) => void,
  onUtterance?: (text: string) => void
): Audio {
  const [levelDb, setLevelDb] = useState(-60);
  const [peakDb, setPeakDb] = useState(-60);
  const [muted, setMuted] = useState(false);
  const [listening, setListening] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [transcript, setTranscript] = useState("");
  const [error, setError] = useState("");
  const ctx = useRef<AudioContext | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const raf = useRef(0);
  const recog = useRef<any>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const recChunks = useRef<Blob[]>([]);
  const hadVoiceRef = useRef(false);
  const voiceStartAt = useRef(0);
  const lastVoiceAt = useRef(0);
  const noiseFloorRef = useRef(-54);
  const sttBusy = useRef(false);
  const queuedBlobRef = useRef<Blob | null>(null);
  const activeRef = useRef(false);
  const muteRef = useRef(false);
  const srProvenRef = useRef(false);
  const lastSrResultAt = useRef(0);
  const interimRef = useRef("");
  const flushedInterimRef = useRef("");
  const lastSentText = useRef("");
  const lastSentAt = useRef(0);
  const flushTimer = useRef<number>(0);
  const restartTimer = useRef<number>(0);
  const srErrors = useRef(0);
  const onLevelRef = useRef(onLevel);
  const onUtteranceRef = useRef(onUtterance);
  onLevelRef.current = onLevel;
  onUtteranceRef.current = onUtterance;

  const supported = typeof navigator !== "undefined" && !!navigator.mediaDevices?.getUserMedia;

  const sendUtterance = useCallback((raw: string) => {
    const clean = raw.replace(/\s+/g, " ").trim();
    if (!clean) return;
    if (isSelfEcho(clean)) {
      interimRef.current = "";
      setTranscript("");
      return;
    }
    const norm = normalizePhrase(clean);
    const now = Date.now();
    if (norm && norm === lastSentText.current && now - lastSentAt.current < 2600) {
      interimRef.current = "";
      setTranscript("");
      return;
    }
    lastSentText.current = norm;
    lastSentAt.current = now;
    interimRef.current = "";
    setTranscript("");
    onUtteranceRef.current?.(clean);
  }, []);

  const uploadStt = useCallback(async (blob: Blob) => {
    if (blob.size < 2400) return;
    if (sttBusy.current) {
      queuedBlobRef.current = blob;
      return;
    }
    sttBusy.current = true;
    setTranscribing(true);
    try {
      const mime = blob.type || "audio/webm";
      const url = `/api/stt?mime=${encodeURIComponent(mime)}`;
      let res: Response | null = null;
      let lastErr: unknown = null;
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          res = await fetch(url, {
            method: "POST",
            headers: { "Content-Type": mime },
            body: blob,
          });
          lastErr = null;
          break;
        } catch (err) {
          lastErr = err;
          if (attempt === 0) {
            await new Promise((r) => setTimeout(r, 400));
          }
        }
      }
      if (!res) {
        const reason = lastErr instanceof Error && lastErr.message ? lastErr.message : "network error";
        setError(`could not reach speech-to-text (${reason})`);
        return;
      }
      if (!res.ok) {
        const j = await res.json().catch(() => ({}));
        setError(j.detail || "speech recognition unavailable — add Gemini key in SYSTEMS › KEYS");
        return;
      }
      const data = (await res.json()) as { text?: string };
      setError("");
      if (data.text?.trim()) {
        sendUtterance(data.text);
      }
    } finally {
      sttBusy.current = false;
      setTranscribing(false);
      const nextBlob = queuedBlobRef.current;
      queuedBlobRef.current = null;
      if (nextBlob && activeRef.current) {
        void uploadStt(nextBlob);
      }
    }
  }, [sendUtterance]);

  const stop = useCallback(() => {
    activeRef.current = false;
    window.clearTimeout(flushTimer.current);
    window.clearTimeout(restartTimer.current);
    cancelAnimationFrame(raf.current);
    if (interimRef.current.trim() && !isSelfEcho(interimRef.current)) {
      sendUtterance(interimRef.current);
    }
    interimRef.current = "";
    flushedInterimRef.current = "";
    queuedBlobRef.current = null;
    setTranscript("");
    setTranscribing(false);
    const r = recog.current;
    recog.current = null;
    try { r?.stop?.(); } catch { /* noop */ }
    if (recorder.current && recorder.current.state !== "inactive") {
      try { recorder.current.stop(); } catch { /* noop */ }
    }
    recorder.current = null;
    stream.current?.getTracks().forEach((t) => t.stop());
    stream.current = null;
    ctx.current?.close().catch(() => {});
    ctx.current = null;
    setListening(false);
    setLevelDb(-60);
    setPeakDb(-60);
  }, [sendUtterance]);

  const startRecorderFallback = useCallback((mediaStream: MediaStream) => {
    if (typeof MediaRecorder === "undefined" || recorder.current || !activeRef.current) return;
    const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
      ? "audio/webm;codecs=opus"
      : MediaRecorder.isTypeSupported("audio/webm")
      ? "audio/webm"
      : "";
    const mr = mimeType ? new MediaRecorder(mediaStream, { mimeType }) : new MediaRecorder(mediaStream);
    recChunks.current = [];
    hadVoiceRef.current = false;
    voiceStartAt.current = 0;
    lastVoiceAt.current = 0;
    mr.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) recChunks.current.push(ev.data);
    };
    mr.onstop = () => {
      const chunks = recChunks.current.splice(0);
      const hadVoice = hadVoiceRef.current;
      const dur = voiceStartAt.current ? performance.now() - voiceStartAt.current : 0;
      hadVoiceRef.current = false;
      voiceStartAt.current = 0;

      // Only upload to /api/stt if SpeechRecognition hasn't already transcribed this burst
      const srHandledRecently = srProvenRef.current && Date.now() - lastSrResultAt.current < 2600;
      if (hadVoice && dur >= 350 && chunks.length && !srHandledRecently) {
        const blob = new Blob(chunks, { type: mr.mimeType || "audio/webm" });
        // Give SpeechRecognition a brief 280ms grace window if it is still active
        if (recog.current && srProvenRef.current) {
          window.setTimeout(() => {
            if (Date.now() - lastSrResultAt.current >= 2600 && activeRef.current) {
              void uploadStt(blob);
            }
          }, 280);
        } else {
          void uploadStt(blob);
        }
      }

      // Keep MediaRecorder armed if SpeechRecognition isn't active or hasn't returned results recently
      const srSilentLong = !srProvenRef.current || Date.now() - lastSrResultAt.current > 6000;
      if (activeRef.current && stream.current && (!recog.current || srSilentLong)) {
        recorder.current = null;
        startRecorderFallback(stream.current);
      } else {
        recorder.current = null;
      }
    };
    mr.start(220);
    recorder.current = mr;
  }, [uploadStt]);

  const startRecognition = useCallback((mediaStream: MediaStream) => {
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR || !activeRef.current) {
      startRecorderFallback(mediaStream);
      return;
    }

    // Arm MediaRecorder in parallel until SpeechRecognition proves it receives transcripts
    if (!srProvenRef.current) {
      startRecorderFallback(mediaStream);
    }

    const r = new SR();
    r.continuous = true;
    r.interimResults = true;
    r.maxAlternatives = 1;
    r.lang = localStorage.getItem("ella.lang") || "en-US";
    recog.current = r;

    const scheduleRestart = (delayMs = 160) => {
      window.clearTimeout(restartTimer.current);
      if (!activeRef.current || recog.current !== r) return;
      restartTimer.current = window.setTimeout(() => {
        if (!activeRef.current || recog.current !== r) return;
        try {
          r.start();
        } catch {
          srErrors.current += 1;
          if (srErrors.current >= 3) {
            recog.current = null;
            srProvenRef.current = false;
            if (stream.current) startRecorderFallback(stream.current);
          } else {
            scheduleRestart(420);
          }
        }
      }, delayMs);
    };

    r.onresult = (ev: any) => {
      srErrors.current = 0;

      let finalPart = "";
      let interimPart = "";
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const txt = ev.results[i][0]?.transcript || "";
        if (ev.results[i].isFinal) finalPart += " " + txt;
        else interimPart += " " + txt;
      }

      const combined = (finalPart + " " + interimPart).replace(/\s+/g, " ").trim();
      if (!combined || isSelfEcho(combined)) {
        return;
      }

      srProvenRef.current = true;
      lastSrResultAt.current = Date.now();
      interimRef.current = interimPart.trim();
      setTranscript(combined);
      window.clearTimeout(flushTimer.current);

      const cleanFinal = finalPart.trim();
      if (cleanFinal) {
        const normFinal = normalizePhrase(cleanFinal);
        const normFlushed = normalizePhrase(flushedInterimRef.current);
        const alreadySentLen = flushedInterimRef.current.length;
        flushedInterimRef.current = "";
        if (normFlushed && (normFinal === normFlushed || normFinal.startsWith(normFlushed))) {
          const remainder = cleanFinal.slice(alreadySentLen).trim();
          if (remainder.length > 4) sendUtterance(remainder);
          else {
            interimRef.current = "";
            setTranscript("");
          }
        } else {
          sendUtterance(cleanFinal);
        }
      } else if (interimRef.current) {
        const endsSentence = /[.!?؟۔]$/.test(interimRef.current);
        const waitMs = endsSentence ? 650 : 1000;
        flushTimer.current = window.setTimeout(() => {
          const pending = interimRef.current.trim();
          if (pending && !isSelfEcho(pending)) {
            flushedInterimRef.current = pending;
            sendUtterance(pending);
          }
        }, waitMs);
      }
    };

    r.onerror = (ev: any) => {
      const code = ev?.error || "";
      if (code === "not-allowed" || code === "service-not-allowed" || code === "network" || code === "audio-capture") {
        recog.current = null;
        srProvenRef.current = false;
        if (stream.current) startRecorderFallback(stream.current);
        return;
      }
      if (code === "no-speech" || code === "aborted") {
        srErrors.current += 1;
        if (srErrors.current >= 4) {
          recog.current = null;
          srProvenRef.current = false;
          if (stream.current) startRecorderFallback(stream.current);
        }
      }
    };

    r.onend = () => {
      if (activeRef.current && recog.current === r) {
        scheduleRestart(160);
      }
    };

    try {
      r.start();
    } catch {
      recog.current = null;
      srProvenRef.current = false;
      startRecorderFallback(mediaStream);
    }
  }, [sendUtterance, startRecorderFallback]);

  const start = useCallback(async () => {
    unlockAudio();
    if (!supported) {
      setError("microphone not supported in this browser");
      return;
    }
    if (stream.current) return;
    setError("");
    srErrors.current = 0;
    srProvenRef.current = false;
    flushedInterimRef.current = "";
    noiseFloorRef.current = -54;
    try {
      const s = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      stream.current = s;
      activeRef.current = true;
      const ac = new AudioContext();
      if (ac.state === "suspended") {
        void ac.resume().catch(() => {});
      }
      ctx.current = ac;
      const src = ac.createMediaStreamSource(s);
      const analyser = ac.createAnalyser();
      analyser.fftSize = 1024;
      src.connect(analyser);
      const buf = new Float32Array(analyser.fftSize);
      const tick = () => {
        analyser.getFloatTimeDomainData(buf);
        let sum = 0, peak = 0;
        for (let i = 0; i < buf.length; i++) {
          const v = buf[i];
          sum += v * v;
          if (Math.abs(v) > peak) peak = Math.abs(v);
        }
        const rms = Math.sqrt(sum / buf.length);
        const db = muteRef.current ? -60 : Math.max(-60, Math.min(0, toDb(rms)));
        const pk = muteRef.current ? -60 : Math.max(-60, Math.min(0, toDb(peak)));
        setLevelDb(db);
        setPeakDb(pk);
        onLevelRef.current?.(db, pk);

        const now = performance.now();
        if (!muteRef.current && !isSpeakingNow()) {
          // Adapt ambient noise floor both downward and gently upward (handles AGC laptops/headsets at -42..-35 dB)
          if (db < noiseFloorRef.current + 3) {
            noiseFloorRef.current = Math.max(-60, Math.min(-28, noiseFloorRef.current * 0.93 + db * 0.07));
          } else if (!hadVoiceRef.current && db < -28) {
            noiseFloorRef.current = Math.max(-60, Math.min(-28, noiseFloorRef.current * 0.98 + db * 0.02));
          }
          const speechThresh = Math.max(-48, noiseFloorRef.current + 7.5);
          if (db > speechThresh) {
            if (!hadVoiceRef.current) voiceStartAt.current = now;
            hadVoiceRef.current = true;
            lastVoiceAt.current = now;
            if (!recorder.current && stream.current && (!srProvenRef.current || Date.now() - lastSrResultAt.current > 5000)) {
              startRecorderFallback(stream.current);
            }
          }
        }

        if (recorder.current && !muteRef.current) {
          const silentTooLong = hadVoiceRef.current && now - lastVoiceAt.current > 820;
          const chunkTooLong = hadVoiceRef.current && voiceStartAt.current && now - voiceStartAt.current > 9_500;
          if ((silentTooLong || chunkTooLong) && recorder.current.state === "recording") {
            recorder.current.stop();
          }
        }
        raf.current = requestAnimationFrame(tick);
      };
      tick();
      setListening(true);

      startRecognition(s);
    } catch (err) {
      setListening(false);
      setError(err instanceof Error ? err.message : "microphone access denied");
    }
  }, [startRecognition, startRecorderFallback, supported]);

  useEffect(() => {
    const onWake = () => {
      if (document.hidden) return;
      unlockAudio();
      if (ctx.current && ctx.current.state === "suspended") {
        void ctx.current.resume().catch(() => {});
      }
      if (activeRef.current && stream.current && recog.current && Date.now() - lastSrResultAt.current > 15_000) {
        try { recog.current.stop(); } catch { /* noop */ }
      }
    };
    window.addEventListener("focus", onWake);
    document.addEventListener("visibilitychange", onWake);
    return () => {
      window.removeEventListener("focus", onWake);
      document.removeEventListener("visibilitychange", onWake);
    };
  }, []);

  const toggle = useCallback(async () => {
    if (activeRef.current || stream.current) stop();
    else await start();
  }, [start, stop]);

  const toggleMute = useCallback(() => {
    muteRef.current = !muteRef.current;
    setMuted(muteRef.current);
  }, []);

  useEffect(() => stop, [stop]);

  return { levelDb, peakDb, muted, listening, transcribing, transcript, supported, error, start, stop, toggle, toggleMute };
}

/* Speech output.
   ElevenLabs Jessica first, MiniMax/Gemini/OpenAI fallback, browser voice as floor.
   Keys stay on the server (/api/tts); this module shapes delivery and protects barge-in. */

export type Character = "night" | "warm" | "studio" | "playful";

const HOUR_CHARACTER: Record<string, Character> = {
  dawn: "studio", day: "studio", evening: "warm", night: "night",
};

function asCharacter(style: string): Character | null {
  if (Object.prototype.hasOwnProperty.call(HOUR_CHARACTER, style)) return HOUR_CHARACTER[style];
  return (["night", "warm", "studio", "playful"] as string[]).includes(style) ? (style as Character) : null;
}

type VoiceSettings = {
  character: Character;
  auto: boolean;
  lang: string;
  muted: boolean;
  provider: string;
  voice: string;
  explicitAuto?: boolean;
};

const CHARACTERS: Character[] = ["night", "warm", "studio", "playful"];
const JESSICA_ID = "cgSgspJ2msm6clMCkdW9";
const LEGACY_PAID_RACHEL = "21m00Tcm4TlvDq8ikWAM";

function readSettings(): VoiceSettings {
  const raw = (() => {
    try { return JSON.parse(localStorage.getItem("ella.voice.v1") || "{}"); } catch { return {}; }
  })() as Partial<VoiceSettings> & { style?: string };
  const character = (raw.character ?? raw.style ?? "night") as Character;
  const rawProvider = typeof raw.provider === "string" ? raw.provider : "";
  const rawVoice = typeof raw.voice === "string" ? raw.voice : "";
  const useDefaultJessica =
    rawVoice === LEGACY_PAID_RACHEL ||
    (!rawProvider && !rawVoice && raw.explicitAuto !== true);
  const provider = useDefaultJessica ? "elevenlabs" : rawProvider;
  const voice = useDefaultJessica
    ? JESSICA_ID
    : provider === "elevenlabs" && !rawVoice
    ? JESSICA_ID
    : rawVoice;
  return {
    character: CHARACTERS.includes(character) ? character : "night",
    auto: raw.auto ?? !(raw.character ?? raw.style),
    lang: raw.lang ?? localStorage.getItem("ella.lang") ?? "en-US",
    muted: raw.muted ?? false,
    provider,
    voice,
    explicitAuto: raw.explicitAuto,
  };
}

export function setCharacter(character: Character | "auto") {
  const s = readSettings();
  const patch = character === "auto"
    ? { character: "night" as Character, auto: true }
    : { character, auto: false };
  localStorage.setItem("ella.voice.v1", JSON.stringify({ ...s, ...patch, style: patch.character }));
}

export function getCharacter(): Character | "auto" {
  const s = readSettings();
  return s.auto ? "auto" : s.character;
}

export function setVoiceChoice(provider: string, voice: string, explicitAuto = false) {
  const s = readSettings();
  localStorage.setItem("ella.voice.v1", JSON.stringify({ ...s, provider, voice, explicitAuto }));
}

export function getVoiceChoice(): { provider: string; voice: string } {
  const s = readSettings();
  return { provider: s.provider, voice: s.voice };
}

function clauses(text: string): string[] {
  const clean = text.replace(/\s+/g, " ").trim();
  if (!clean) return [];
  if (clean.length <= 280) return [clean];
  const out: string[] = [];
  for (const sentence of clean.match(/[^.!?…۔।؟！]+[.!?…۔।؟！]*/g) ?? []) {
    const s = sentence.trim();
    if (!s) continue;
    if (s.length <= 220) { out.push(s); continue; }
    const parts = s.split(/(?<=,)\s+/);
    let buf = "";
    for (const p of parts) {
      if ((buf + " " + p).trim().length > 220 && buf) { out.push(buf.trim()); buf = p; } else buf = (buf + " " + p).trim();
    }
    if (buf) out.push(buf);
  }
  return out.slice(0, 10);
}

const EMOTION_WORDS: Record<string, string[]> = {
  seductive: ["bed", "night", "miss", "close", "alone", "stay", "babe", "darling", "love", "hold"],
  playful: ["haha", "fun", "joke", "nice", "cool", "game", "guess", "plot twist"],
  caring: ["tired", "sleep", "rest", "care", "okay", "sorry", "hurt", "water", "eat", "breathe"],
  excited: ["great", "done", "shipped", "win", "yes", "finally", "amazing", "passed", "perfect"],
  apologetic: ["apolog", "my fault", "mistake", "wrong", "failed"],
  urgent: ["now", "urgent", "immediately", "broken", "down", "crash", "alert", "stop"],
  focused: ["code", "build", "test", "file", "deploy", "commit", "fix", "error", "log"],
};

function detectEmotion(text: string): string | null {
  const s = text.toLowerCase();
  let best: string | null = null;
  let bestScore = 0;
  for (const [emo, words] of Object.entries(EMOTION_WORDS)) {
    let score = 0;
    for (const w of words) if (s.includes(w)) score += w.length > 5 ? 2 : 1;
    if (score > bestScore) { bestScore = score; best = emo; }
  }
  return bestScore >= 2 ? best : null;
}

type Delivery = { pace: number; pitch: number; intensity: number; breath: number; emotion: string };

const CHARACTER_DELIVERY: Record<Character, { intensity: number; breath: number }> = {
  night: { intensity: 0.55, breath: 0.55 },
  warm: { intensity: 0.8, breath: 0.42 },
  studio: { intensity: 1, breath: 0.22 },
  playful: { intensity: 1.02, breath: 0.35 },
};

const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));

const QUESTION_END = /[?؟？]$/;
const THOUGHT_END = /[.!۔।！。]$/;
const SOFT_END = /[,;،؛]$/;

function contour(index: number, total: number, clause: string, character: Character) {
  const question = QUESTION_END.test(clause);
  const last = index === total - 1;
  const trailing = /…$/.test(clause);
  const short = clause.length < 26;
  const mood = CHARACTER_DELIVERY[character] ?? CHARACTER_DELIVERY.warm;
  const gain = question ? 1.06 : last ? 0.86 : index === 0 ? 1 : 0.94;
  const rate = question ? 1.03 : last ? 0.9 : 1;
  const arc = index === 0 ? 1 : last ? 0.92 : 0.97;
  const delivery: Delivery = {
    pace: clamp(rate * (short ? 0.97 : 1), 0.6, 1.4),
    pitch: clamp((question ? 1.2 : last ? -0.8 : 0) + (trailing ? 0.4 : 0), -6, 6),
    intensity: clamp(mood.intensity * arc, 0, 1),
    breath: clamp(mood.breath * (last ? 1.12 : 1) + (trailing ? 0.15 : 0), 0, 1),
    emotion: detectEmotion(clause) ?? "",
  };
  const pause = QUESTION_END.test(clause) ? 300 : THOUGHT_END.test(clause) ? 290
    : /…$|\.\.\.$/.test(clause) ? 360 : SOFT_END.test(clause) ? 180 : 130;
  return { gain, rate, question, last, delivery, pause };
}

type Graph = { ctx: AudioContext; master: GainNode; warm: BiquadFilterNode; bus: DynamicsCompressorNode };
let graph: Graph | null = null;
let current: AudioBufferSourceNode | null = null;
let currentAudioEl: HTMLAudioElement | null = null;
let activeFetchAbort: AbortController | null = null;
let stopFlag = 0;
const blobs = new Map<string, string>();

function ensureGraph(): Graph | null {
  if (graph) return graph;
  const Ctor = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Ctor) return null;
  const ctx = new Ctor();
  const master = ctx.createGain();
  master.gain.value = 1;
  const warm = ctx.createBiquadFilter();
  warm.type = "lowshelf";
  warm.frequency.value = 220;
  warm.gain.value = 2.5;
  const bus = ctx.createDynamicsCompressor();
  bus.threshold.value = -18;
  bus.knee.value = 12;
  bus.ratio.value = 3;
  bus.attack.value = 0.006;
  bus.release.value = 0.18;
  warm.connect(bus);
  bus.connect(master);
  master.connect(ctx.destination);
  graph = { ctx, master, warm, bus };
  return graph;
}

export function unlockAudio() {
  const g = ensureGraph();
  if (g && g.ctx.state === "suspended") {
    void g.ctx.resume().catch(() => {});
  }
}

if (typeof window !== "undefined") {
  const resumeOnce = () => unlockAudio();
  window.addEventListener("pointerdown", resumeOnce, { passive: true });
  window.addEventListener("keydown", resumeOnce, { passive: true });
}

export function resetServerVoice() {
  /* server always uses ElevenLabs / Google human voices directly */
}

async function fetchClause(
  clause: string,
  style: Character,
  delivery: Delivery,
  previous: string,
  next: string,
  signal?: AbortSignal,
  forceProvider?: string
): Promise<{ buffer: AudioBuffer | null; url: string }> {
  const s = readSettings();
  const chosenProvider = forceProvider ?? (s.provider || undefined);
  const chosenVoice = forceProvider && forceProvider !== s.provider ? undefined : (s.voice || undefined);
  const key = `${style}|${chosenProvider ?? ""}|${chosenVoice ?? ""}|${JSON.stringify(delivery)}|${previous}|${clause}|${next}`;
  let blobUrl = blobs.get(key);
  let rawBuf: ArrayBuffer | null = null;
  if (blobUrl) {
    rawBuf = await (await fetch(blobUrl)).arrayBuffer();
  } else {
    const res = await fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal,
      body: JSON.stringify({
        text: clause, style,
        pace: delivery.pace, pitch: delivery.pitch,
        intensity: delivery.intensity, breath: delivery.breath,
        emotion: delivery.emotion,
        provider: chosenProvider,
        voice: chosenVoice,
        previous: previous.slice(0, 600), next: next.slice(0, 600),
      }),
    });
    if (!res.ok) {
      const err = new Error(`tts ${res.status}`) as Error & { status?: number };
      err.status = res.status;
      throw err;
    }
    rawBuf = await res.arrayBuffer();
    if (!rawBuf.byteLength) throw new Error("empty audio");
    const mime = res.headers.get("content-type") || "audio/mpeg";
    if (blobs.size > 40) blobs.clear();
    blobUrl = URL.createObjectURL(new Blob([rawBuf], { type: mime }));
    blobs.set(key, blobUrl);
  }

  const g = ensureGraph();
  if (g) {
    if (g.ctx.state === "suspended") {
      try { await g.ctx.resume(); } catch { /* noop */ }
    }
    if (g.ctx.state === "running") {
      try {
        const buffer = await g.ctx.decodeAudioData(rawBuf.slice(0));
        return { buffer, url: blobUrl };
      } catch {
        // fall through to HTMLAudioElement playback
      }
    }
  }
  return { buffer: null, url: blobUrl };
}

function play(clip: { buffer: AudioBuffer | null; url: string }, gain: number, rate: number): Promise<void> {
  const g = ensureGraph();
  if (clip.buffer && g && g.ctx.state === "running") {
    const buf = clip.buffer;
    return new Promise((resolve) => {
      const src = g.ctx.createBufferSource();
      src.buffer = buf;
      src.playbackRate.value = rate;
      const level = g.ctx.createGain();
      level.gain.value = gain;
      src.connect(level);
      level.connect(g.warm);
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        window.clearTimeout(safety);
        if (current === src) current = null;
        resolve();
      };
      const durMs = Math.max(1500, ((buf.duration || 3) / Math.max(0.5, rate)) * 1000 + 1800);
      const safety = window.setTimeout(finish, durMs);
      src.onended = finish;
      current = src;
      src.start();
    });
  }
  return new Promise((resolve, reject) => {
    const el = new Audio(clip.url);
    el.volume = Math.min(1, gain);
    el.playbackRate = rate;
    currentAudioEl = el;
    el.onended = () => { if (currentAudioEl === el) currentAudioEl = null; resolve(); };
    el.onerror = () => { if (currentAudioEl === el) currentAudioEl = null; reject(new Error("audio element error")); };
    el.play().catch((err) => {
      if (currentAudioEl === el) currentAudioEl = null;
      reject(err);
    });
  });
}

function breath(g: Graph, amount: number): Promise<void> {
  const ctx = g.ctx;
  const len = Math.max(1, Math.floor(ctx.sampleRate * 0.2));
  const buf = ctx.createBuffer(1, len, ctx.sampleRate);
  const data = buf.getChannelData(0);
  for (let i = 0; i < len; i++) {
    const env = Math.sin((Math.PI * i) / len) ** 2;
    data[i] = (Math.random() * 2 - 1) * env;
  }
  const src = ctx.createBufferSource();
  src.buffer = buf;
  const band = ctx.createBiquadFilter();
  band.type = "bandpass";
  band.frequency.value = 1100;
  band.Q.value = 0.9;
  const level = ctx.createGain();
  level.gain.value = clamp(amount, 0, 1) * 0.05;
  src.connect(band);
  band.connect(level);
  level.connect(g.master);
  return new Promise((resolve) => { src.onended = () => resolve(); src.start(); });
}

async function gap(c: ReturnType<typeof contour>): Promise<void> {
  const g = ensureGraph();
  if (g && c.pause >= 290 && c.delivery.breath >= 0.35) {
    const b = breath(g, c.delivery.breath);
    await new Promise<void>((r) => setTimeout(r, Math.max(0, c.pause - 130)));
    await b;
    return;
  }
  await new Promise<void>((r) => setTimeout(r, c.pause));
}

export async function speak(text: string, style: string) {
  stopSpeaking();
  const mine = ++stopFlag;
  const s = readSettings();
  if (!text || s.muted) return;
  const character = s.auto ? (asCharacter(style) ?? s.character) : s.character;
  const parts = clauses(text);
  if (!parts.length) return;

  const ac = new AbortController();
  activeFetchAbort = ac;
  setSpeakingState(true, text);
  unlockAudio();

  try {
    for (let i = 0; i < parts.length; i++) {
      if (mine !== stopFlag) return;
      const c = contour(i, parts.length, parts[i], character);
      const previous = parts[i - 1] ?? "";
      const next = parts[i + 1] ?? "";

      // Always speak exclusively through ElevenLabs or Google Gemini human voices (no robotic browser TTS)
      try {
        const clip = await fetchClause(parts[i], character, c.delivery, previous, next, ac.signal);
        if (mine !== stopFlag) return;
        await play(clip, c.gain, c.rate);
        if (i + 1 < parts.length && mine === stopFlag) await gap(c);
        continue;
      } catch {
        if (ac.signal.aborted || mine !== stopFlag) return;
        try {
          await new Promise((r) => setTimeout(r, 300));
          if (mine !== stopFlag) return;
          // Explicit Google Gemini voice fallback retry if primary ElevenLabs/network call failed
          const retryClip = await fetchClause(parts[i], character, c.delivery, previous, next, ac.signal, "gemini");
          if (mine !== stopFlag) return;
          await play(retryClip, c.gain, c.rate);
          if (i + 1 < parts.length && mine === stopFlag) await gap(c);
        } catch {
          // Do not fall back to robotic browser SpeechSynthesis; text caption remains visible
        }
      }
    }
  } finally {
    if (mine === stopFlag) {
      if (activeFetchAbort === ac) activeFetchAbort = null;
      setSpeakingState(false);
    }
  }
}

export function stopSpeaking() {
  stopFlag++;
  if (activeFetchAbort) {
    try { activeFetchAbort.abort(); } catch { /* noop */ }
    activeFetchAbort = null;
  }
  try { current?.stop(); } catch { /* noop */ }
  current = null;
  if (currentAudioEl) {
    try { currentAudioEl.pause(); currentAudioEl.currentTime = 0; } catch { /* noop */ }
    currentAudioEl = null;
  }
  try { speechSynthesis.cancel(); } catch { /* noop */ }
  setSpeakingState(false);
}
