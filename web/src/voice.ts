import { useCallback, useEffect, useRef, useState } from "react";

/* Microphone level, push-to-talk transcript and speech output.
   Level is real: RMS of the analyser buffer mapped to dBFS. */

export type Audio = {
  levelDb: number;
  peakDb: number;
  muted: boolean;
  listening: boolean;
  transcript: string;
  supported: boolean;
  start: () => Promise<void>;
  stop: () => void;
  toggleMute: () => void;
};

const toDb = (v: number) => 20 * Math.log10(Math.max(v, 1e-6));

export function useAudio(onLevel?: (db: number, peak: number) => void): Audio {
  const [levelDb, setLevelDb] = useState(-60);
  const [peakDb, setPeakDb] = useState(-60);
  const [muted, setMuted] = useState(false);
  const [listening, setListening] = useState(false);
  const [transcript, setTranscript] = useState("");
  const ctx = useRef<AudioContext | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const raf = useRef(0);
  const recog = useRef<any>(null);
  const muteRef = useRef(false);
  const lastSend = useRef(0);
  const onLevelRef = useRef(onLevel);
  onLevelRef.current = onLevel;

  const supported = typeof navigator !== "undefined" && !!navigator.mediaDevices?.getUserMedia;

  const stop = useCallback(() => {
    cancelAnimationFrame(raf.current);
    stream.current?.getTracks().forEach((t) => t.stop());
    stream.current = null;
    ctx.current?.close().catch(() => {});
    ctx.current = null;
    recog.current?.stop?.();
    recog.current = null;
    setListening(false);
    setLevelDb(-60);
    setPeakDb(-60);
  }, []);

  const start = useCallback(async () => {
    if (!supported || stream.current) return;
    try {
      const s = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      stream.current = s;
      const ac = new AudioContext();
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
        if (now - lastSend.current > 200) { lastSend.current = now; }
        raf.current = requestAnimationFrame(tick);
      };
      tick();
      setListening(true);

      const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
      if (SR) {
        const r = new SR();
        r.continuous = true;
        r.interimResults = true;
        r.lang = localStorage.getItem("ella.lang") || "en-US";
        r.onresult = (ev: any) => {
          let text = "";
          for (let i = ev.resultIndex; i < ev.results.length; i++) text += ev.results[i][0].transcript;
          setTranscript(text.trim());
        };
        r.onerror = () => { /* permission or network; the VU meter still works */ };
        try { r.start(); recog.current = r; } catch { /* already started */ }
      }
    } catch {
      setListening(false);
    }
  }, [supported]);

  const toggleMute = useCallback(() => {
    muteRef.current = !muteRef.current;
    setMuted(muteRef.current);
  }, []);

  useEffect(() => stop, [stop]);

  return { levelDb, peakDb, muted, listening, transcript, supported, start, stop, toggleMute };
}

/* Speech output.
   ElevenLabs first, MiniMax second, the browser voice as the floor. Keys stay on
   the server (/api/tts); this module only moves audio and shapes the delivery:
   clause by clause, a question rising, the last beat dropping, a breath between.
   Character presets mirror the server ones and are stored in ella.voice.v1, the
   key the classic app already writes, so the identity carries over. */

export type Character = "night" | "warm" | "studio" | "playful";

/* The persona names delivery by hour; the audio layer has four characters. */
const HOUR_CHARACTER: Record<string, Character> = {
  dawn: "studio", day: "studio", evening: "warm", night: "night",
};

function asCharacter(style: string): Character | null {
  if (Object.prototype.hasOwnProperty.call(HOUR_CHARACTER, style)) return HOUR_CHARACTER[style];
  return (["night", "warm", "studio", "playful"] as string[]).includes(style) ? (style as Character) : null;
}

type VoiceSettings = { character: Character; auto: boolean; lang: string; muted: boolean };

const CHARACTERS: Character[] = ["night", "warm", "studio", "playful"];

function readSettings(): VoiceSettings {
  const raw = (() => {
    try { return JSON.parse(localStorage.getItem("ella.voice.v1") || "{}"); } catch { return {}; }
  })() as Partial<VoiceSettings> & { style?: string };
  const character = (raw.character ?? raw.style ?? "night") as Character;
  return {
    character: CHARACTERS.includes(character) ? character : "night",
    /* auto: follow the hour the server sends. Choosing a character turns it off. */
    auto: raw.auto ?? !(raw.character ?? raw.style),
    lang: raw.lang ?? localStorage.getItem("ella.lang") ?? "en-US",
    muted: raw.muted ?? false,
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

/* Split on sentence ends, then on commas once a sentence runs long: shorter
   pieces are what let the voice turn and breathe like a person. */
function clauses(text: string): string[] {
  const out: string[] = [];
  for (const sentence of text.replace(/\s+/g, " ").match(/[^.!?…]+[.!?…]*/g) ?? []) {
    const s = sentence.trim();
    if (!s) continue;
    if (s.length <= 120) { out.push(s); continue; }
    const parts = s.split(/(?<=,)\s+/);
    let buf = "";
    for (const p of parts) {
      if ((buf + " " + p).trim().length > 120 && buf) { out.push(buf.trim()); buf = p; } else buf = (buf + " " + p).trim();
    }
    if (buf) out.push(buf);
  }
  return out.slice(0, 12);
}

/* Per-clause delivery. Deterministic: the same line is read the same way twice. */
function contour(index: number, total: number, clause: string) {
  const question = /\?$/.test(clause);
  const last = index === total - 1;
  const gain = question ? 1.06 : last ? 0.86 : index === 0 ? 1 : 0.94;
  const rate = question ? 1.03 : last ? 0.9 : 1;
  return { gain, rate, question, last };
}

type Graph = { ctx: AudioContext; master: GainNode; warm: BiquadFilterNode; bus: DynamicsCompressorNode };
let graph: Graph | null = null;
let current: AudioBufferSourceNode | null = null;
let stopFlag = 0;
const blobs = new Map<string, string>();

function ensureGraph(): Graph | null {
  if (graph) return graph;
  const Ctor = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Ctor) return null;
  const ctx = new Ctor();
  const master = ctx.createGain();
  master.gain.value = 1;
  /* A gentle low shelf lift and a 3:1 compressor: the "close mic" weight that
     makes a synthetic read sound spoken rather than announced. */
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

async function fetchClause(clause: string, style: Character): Promise<AudioBuffer | null> {
  const g = ensureGraph();
  if (!g) return null;
  const key = `${style}|${clause}`;
  const cached = blobs.get(key);
  if (cached) return g.ctx.decodeAudioData(await (await fetch(cached)).arrayBuffer());
  const res = await fetch("/api/tts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: clause, style }),
  });
  if (!res.ok) throw new Error(`tts ${res.status}`);
  const buf = await res.arrayBuffer();
  if (!buf.byteLength) throw new Error("empty audio");
  if (blobs.size > 40) blobs.clear();
  blobs.set(key, URL.createObjectURL(new Blob([buf], { type: "audio/mpeg" })));
  return g.ctx.decodeAudioData(buf);
}

function play(audio: AudioBuffer, gain: number, rate: number): Promise<void> {
  const g = ensureGraph();
  if (!g) return Promise.resolve();
  return new Promise((resolve) => {
    const src = g.ctx.createBufferSource();
    src.buffer = audio;
    src.playbackRate.value = rate;
    const level = g.ctx.createGain();
    level.gain.value = gain;
    src.connect(level);
    level.connect(g.warm);
    src.onended = () => { if (current === src) current = null; resolve(); };
    current = src;
    src.start();
  });
}

function browserClause(clause: string, style: Character, c: ReturnType<typeof contour>): Promise<void> {
  return new Promise((resolve) => {
    if (typeof speechSynthesis === "undefined") return resolve();
    const s = readSettings();
    const u = new SpeechSynthesisUtterance(clause.slice(0, 400));
    const slow = style === "night" ? 0.9 : style === "playful" ? 1.07 : 1;
    u.lang = s.lang;
    u.rate = slow * c.rate;
    u.pitch = (style === "night" ? 0.9 : style === "playful" ? 1.12 : 1.02) + (c.question ? 0.08 : c.last ? -0.06 : 0);
    u.volume = Math.min(1, c.gain);
    const voices = speechSynthesis.getVoices();
    const want = voices.find((v) => v.lang === s.lang && /female|samantha|aria|zira|swara|google uk english female/i.test(v.name))
      ?? voices.find((v) => v.lang === s.lang)
      ?? voices[0];
    if (want) u.voice = want;
    u.onend = () => resolve();
    u.onerror = () => resolve();
    speechSynthesis.speak(u);
  });
}

let serverVoice = true;

export async function speak(text: string, style: string) {
  stopSpeaking();
  const mine = ++stopFlag;
  const s = readSettings();
  if (!text || s.muted) return;
  const character = s.auto ? (asCharacter(style) ?? s.character) : s.character;
  const parts = clauses(text);
  if (!parts.length) return;
  if (graph?.ctx.state === "suspended") { try { await graph.ctx.resume(); } catch { /* needs a tap */ } }

  let prefetch: Promise<AudioBuffer | null> | null = null;
  for (let i = 0; i < parts.length; i++) {
    if (mine !== stopFlag) return;
    const c = contour(i, parts.length, parts[i]);
    if (serverVoice) {
      try {
        const audio = await (prefetch ?? fetchClause(parts[i], character));
        prefetch = i + 1 < parts.length ? fetchClause(parts[i + 1], character) : null;
        if (audio) {
          await play(audio, c.gain, c.rate);
          continue;
        }
      } catch {
        /* server has no key, no quota, or the network is down: the browser speaks */
        serverVoice = false;
      }
    }
    if (mine !== stopFlag) return;
    await browserClause(parts[i], character, c);
  }
  if (prefetch) prefetch.catch(() => { /* nothing left to play */ });
}

export function stopSpeaking() {
  stopFlag++;
  current?.stop();
  current = null;
  try { speechSynthesis.cancel(); } catch { /* noop */ }
}
