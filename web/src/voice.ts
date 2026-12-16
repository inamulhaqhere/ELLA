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

/* Split on sentence ends, then on the marks a person actually stops at once a
   sentence runs long — a semicolon, a dash, a comma, and a colon followed by a
   space (never 12:30 or https:). Shorter pieces are what let the voice turn and
   breathe like a person. */
/* `[:：]` must be bracketed: written bare, `(?<=:：)` is a fixed two-character
   sequence — a colon followed by a full-width colon — so it matched nothing and
   a long clause never broke at its colon either. */
const CLAUSE_PARTS = /(?<=[,;；—–])\s+|(?<=[:：])\s+/;
/* Matches the server's STREAM_CHARS: a reply is kept whole up to this many
   characters. A hard "first 12 clauses" cut here left a long answer half-spoken
   on the phone with no sign that the rest was dropped. */
const SPEAK_CHARS = 1600;

function clauses(text: string): string[] {
  const out: string[] = [];
  /* A dot inside a word is not a sentence end (ella.ai, file.txt, 3.5): mask it
     before splitting and put it back afterwards. */
  /* The server breaks on the full-width ? ! and the CJK full stop, and on the
     Urdu full stop; this class did not carry all of them, so such a line stayed
     one long clause here. Normalised first, then split as before. */
  const flat = text.replace(/[\u061f\uff1f]/g, "?").replace(/\uff01/g, "!")
    .replace(/[\u3002\u06d4]/g, ".").replace(/\s+/g, " ")
    /* A stop after a title is not the end of a sentence: "Mr. | Khan ne kiya"
       read the title alone and paused inside a name. Masked here, restored
       below, the same set as ABBREVIATIONS in server/tts.py. */
    .replace(/\b(Mr|Mrs|Ms|Dr|Er|Prof|Sr|Jr|St|Vs|Cf|etc|e\.g|i\.e|approx|No|Ltd|Pvt|Inc|Co|Fig|Vol|p)\./gi,
      (m) => m.replace(/\./g, "\u2024"))
    .replace(/\b([A-Z])\.(?=\s+[A-Z])/g, "$1\u2024")
    /* A dot inside a word is not a sentence end (ella.ai, file.txt, 3.5). It
       runs after the title list: masking it first ate the dot that makes "e.g."
       an abbreviation, so "e.g. report kal aayegi" opened with a clause of just
       "e.g." — the server and the panel keep the word and its sentence whole. */
    .replace(/(\w)\.(?=\w)/g, "$1\u2024");
  /* A colon lead-in opens its own breath on the panel and the server
     ("Suno:" | "main kuch kehna chahti hoon:"), but here a colon only split a
     sentence once it ran past 120 characters, so "Note: kal chhutti hai." and
     "Suno: ruko." were one breath on the phone and two everywhere else. Split
     on it always — never at 12:30 or https:// (no space after the mark). */
  const sentences: string[] = [];
  for (const sentence of flat.match(/[^.!?…۔।？！。]+[.!?…।؟？！。]*["'”’)\]]*/g) ?? []) {
    // A semicolon or dash opens a beat only before a space, like the colon and
    // the panel: "Haan—chalo" stayed one clause there and was cut here.
    for (const q of sentence.split(/(?<=[:：])\s+|(?<=[;；—–])\s+/)) {
      const piece = q.trim();
      if (!piece) continue;
      /* A closing quote after the stop belongs to the sentence it closes: cut
         loose it was sent as a one-character clause, said on its own with a
         pause ("Usne kaha, \"theek hai." | "\""), where the panel keeps it. */
      if (/^["'”’)\]]+$/.test(piece) && sentences.length) sentences[sentences.length - 1] += piece;
      else sentences.push(piece);
    }
  }
  // The same end marks the server splits on (CLAUSE_BREAK): ？ ！ and 。 too.
  for (const sentence of sentences) {
    const s = sentence.replace(/\u2024/g, ".");
    if (!s) continue;
    if (s.length <= 120) { out.push(s); continue; }
    const parts = s.split(CLAUSE_PARTS);
    let buf = "";
    for (const p of parts) {
      if ((buf + " " + p).trim().length > 120 && buf) { out.push(buf.trim()); buf = p; } else buf = (buf + " " + p).trim();
    }
    if (buf) out.push(buf);
  }
  /* Keep the reply whole up to the budget instead of counting clauses: the
     first clause always plays, so a single over-long clause still speaks. */
  const kept: string[] = [];
  let used = 0;
  for (const c of out) {
    if (kept.length && used + c.length > SPEAK_CHARS) break;
    kept.push(c);
    used += c.length;
  }
  return kept;
}

/* The tags the server's chain understands (server/tts.py SUPPORTED_TAGS). */
const SOUNDABLE: Record<string, true> = Object.fromEntries(
  ["laughs", "laughs harder", "starts laughing", "wheezing", "whispers", "shouts",
    "sighs", "exhales", "exhales sharply", "gasps", "clears throat", "snorts",
    "sarcastic", "curious", "excited", "happy", "sad", "angry", "crying",
    "mischievously", "softly", "rushed", "drawn out", "thoughtful", "surprised",
    "chuckles", "pause", "short pause", "long pause"].map((t) => [t, true as const]),
);

/* The panel's ACRONYMS (js/voice.js), verbatim: a known acronym is said, not
   read as a word. The server keeps the same table in server/tts.py. */
const ACRONYMS: Record<string, string> = {
  api: "A P I", cli: "C L I", url: "U R L", http: "H T T P", https: "H T T P S",
  json: "json", sql: "sequel", yaml: "yaml", ssh: "S S H", sdk: "S D K",
  cpu: "C P U", gpu: "G P U", ram: "ram", ui: "U I", ux: "U X", db: "database",
  llm: "L L M", tts: "T T S", stt: "speech to text", jwt: "J W T", dns: "D N S",
  ci: "C I", cd: "C D", aws: "A W S", npm: "N P M", os: "O S", id: "I D",
  uuid: "U U I D", grep: "grep", regex: "regex", env: "environment",
};

/* The assistant's own feeling names. js/voice.js uses the same vocabulary, so a
   reply sounds the same in the classic panel and the HUD. */
const EMOTION_WORDS: Record<string, string[]> = {
  seductive: ["bed", "night", "miss", "close", "alone", "stay", "babe", "darling", "love", "hold",
    "dil se", "jaan", "pyar", "paas aao", "raat ko", "miss kiya", "close to me",
    "pyar karti", "pyar karta", "tumse pyar", "miss kar rahi", "tumhare bina", "dil karta",
    "intezaar", "raat ho gayi", "miss karti", "miss karta", "tumhari yaad", "tumhe yaad",
    "tum pasand ho", "mohabbat", "baahon mein", "kareeb aao",
    "mujhe pasand ho", "tum bahut special",
    "i really like you", "you look beautiful", "hold me", "i miss us", "mean a lot to me", "i need you"],
  caring: ["tired", "sleep", "rest", "care", "okay", "hurt", "water", "eat", "breathe",
    "aram", "thak gaye", "thak lag", "thak rahe", "thak lage", "pani pi", "so jao", "khana kha", "bhookh", "take care", "rest well",
    "ghabrao mat", "tension mat", "fikr mat", "main hoon na", "koi baat nahi", "ro mat",
    "honsla", "sambhal jaoge", "baith jao", "chai bana", "kya chal raha",
    "apna khayal", "khayal rakho", "saath hoon",
    "here for you", "get some rest", "worried about you", "need a hug"],
  playful: ["haha", "fun", "joke", "nice", "cool", "game", "guess", "plot twist",
    "mazaa", "mazedaar", "kya baat", "wah wah", "acha joke"],
  excited: ["great", "done", "shipped", "win", "yes", "finally", "amazing", "passed", "perfect",
    "zabardast", "shabash", "ho gaya", "well done"],
  apologetic: ["sorry", "sorry yaar", "apolog", "my fault", "mistake", "wrong", "failed",
    "meri ghalti", "galti ho gayi", "maaf", "maaf kar", "maaf kar do", "maaf karna"],
  urgent: ["now", "urgent", "immediately", "broken", "down", "crash", "alert", "stop",
    "abhi", "turant", "jaldi", "right now", "jaldi batao", "jaldi karo", "jaldi se", "fatafat",
    "abhi batao"],
  focused: ["code", "build", "test", "file", "deploy", "commit", "fix", "error", "log"],
  sad: ["udaas", "udaasi", "bura laga", "dil bhar", "afsoos", "rona", "rone", "akela", "miss karta",
    "feel sad", "so sad", "dhoka diya", "bahut dukhi", "rona aa", "afsos", "o", "dukh", "bura hua",
    "dil dukha", "laga", "miss you",
    "akela hoon", "akela feel", "kami mehsoos", "rula diya",
    "bura ho gaya", "udaas hoon", "udas hoon",
    "i feel so alone", "nobody cares", "feel invisible", "that really hurt",
    "it hurts so much", "i feel nothing", "done with this", "take it anymore"],
  happy: ["khush", "khushi", "acha laga", "mubarak", "so happy", "bahut acha", "khushkhabri",
    "khushkhabri hai", "khush hoon", "khush hu", "bahut khush", "mazaa aa gaya", "accha laga", "good news",
    "kitna pyaara"],
  tired: ["thak gaya", "thak gayi", "thaka hua", "thaki hui", "neend aa", "neend nahi",
    "soya nahi", "soyi nahi", "dimaag lag", "exhausted", "koi energy nahi", "sust", "kamzori",
    "pressure mein", "pressure hai"],
  annoyed: ["gussa", "gussa aa", "gussa hai", "gussa ho", "gusse", "irritate", "chidh",
    "chidhaya", "frustrat", "annoyed", "pareshan kar raha", "sir dard kar raha", "bas bas",
    "bas bas ho gaya", "bas bas ho gaya hai", "ab bas", "sab kuch bas",
    "hadd ho gayi", "naraz", "naaraz", "naraz kar", "naraz ho", "narazgi", "bakwas", "kya bakwas"],
};

/* A negated feeling word says the opposite of what it looks like: "aaj bahut
   khushi nahi hai" is not a happy line. Hinglish puts the negation straight
   after the word, English puts "not" straight before it, so both sides are read
   — the same rule as _negated() in server/tts.py and negated() in js/voice.js. */
const NEGATIONS = new Set(["nahi", "nahin", "nah", "nhi", "mat", "not", "no",
  "never", "isn't", "aren't", "don't", "dont", "without"]);
const BEFORE_NEGATIONS = new Set(["not", "no", "never", "isn't", "arent", "aren't"]);
const WORD = /[a-z0-9']+/g;

function negated(s: string, cue: string): boolean {
  let at = s.indexOf(cue);
  if (at === -1) return true;
  while (at !== -1) {
    let before: string[] = s.slice(Math.max(0, at - 14), at).match(WORD) || [];
    let after: string[] = s.slice(at + cue.length, at + cue.length + 14).match(WORD) || [];
    if (at > 0 && /[a-z0-9]/i.test(s[at - 1]) && before.length) before = before.slice(0, -1);
    if (at + cue.length < s.length && /[a-z0-9]/i.test(s[at + cue.length]) && after.length) {
      after = after.slice(1);
    }
    const post = after.length > 0 && NEGATIONS.has(after[0] ?? "");
    const pre = before.length > 0 && BEFORE_NEGATIONS.has(before[before.length - 1] ?? "");
    if (!post && !pre) return false;
    at = s.indexOf(cue, at + 1);
  }
  return true;
}

function hits(s: string, cue: string): boolean {
  if (cue.length > 5 || !/^[a-z']+$/.test(cue)) return s.includes(cue);
  const esc = cue.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp("(^|[^a-z])" + esc + "s?([^a-z]|$)").test(s);
}

/* A word that means the feeling by itself reaches the floor alone: "sorry" is
   never small talk, so a bare "Sorry!" was read flat on the phone while the
   server said it as an apology (`SELF_SUFFICIENT` in server/tts.py). */
const SELF_SUFFICIENT = new Set(["apologetic"]);

/* A mark is the feeling itself, not a word for it: "I love you ❤️" was said flat
   here, on the panel and on the server. One mark counts two, the floor on its
   own. Mirrors EMOJI_WORDS in server/tts.py and js/voice.js. */
const EMOJI_WORDS: Record<string, string[]> = {
  seductive: ["❤", "💕", "💖", "💘", "💋", "😍"],
  caring: ["🤗", "🫂"],
  playful: ["😂", "🤣", "😜", "😝"],
  happy: ["😊", "😄", "😁"],
  excited: ["🎉", "🤩", "🔥"],
  sad: ["😢", "😞", "😔", "💔", "🥺"],
  annoyed: ["😡", "😠", "🤬"],
  tired: ["😴", "🥱", "😪"],
};

/* How much one cue is worth, the server's rule (`infer_emotion`): a longer cue
   carries more, up to four, and a cue said twice insists — "bas bas" is not one
   "bas". The phone counted every cue once at 1 or 2, so a repeated or long cue
   stayed under the two-point floor here while the server heard the feeling. */
function cueWeight(s: string, cue: string): number {
  const said = s.split(cue).length - 1;
  const weight = cue.length <= 5 ? 1 : Math.min(4, 1 + Math.floor(cue.length / 6));
  return weight * Math.max(1, said);
}

/* Which clause is said with which feeling. Null means "leave the preset alone". */
function detectEmotion(text: string): string | null {
  const s = text.toLowerCase();
  const marks: Record<string, number> = {};
  for (const [emo, list] of Object.entries(EMOJI_WORDS)) {
    let n = 0;
    for (const mark of list) n += s.split(mark).length - 1;
    if (n) marks[emo] = 2 * n;
  }
  let best: string | null = null;
  let bestScore = 0;
  for (const [emo, words] of Object.entries(EMOTION_WORDS)) {
    let score = marks[emo] ?? 0;
    for (const w of words) {
      if (!hits(s, w)) continue;
      score += negated(s, w) ? 0 : cueWeight(s, w);
    }
    if (score > bestScore) { bestScore = score; best = emo; }
  }
  return bestScore >= 2 || (bestScore >= 1 && best !== null && SELF_SUFFICIENT.has(best))
    ? best : null;
}

/* Per-clause delivery. Deterministic: the same line is read the same way twice. */
type Delivery = { text: string; pace: number; pitch: number; intensity: number; breath: number; emotion: string };

/* How close the microphone feels in each character: night is breathy and quiet,
   studio is a straight read. Multiplied by the clause's own arc below. */
/* A feeling's own breath, the same numbers as EMOTIONS[feeling].breath in
   js/voice.js: a tired or a seductive line draws closer than a focused one. */
const EMOTION_BREATH: Record<string, number> = {
  warm: 0.4, seductive: 0.72, playful: 0.3, caring: 0.55, focused: 0.2,
  excited: 0.25, apologetic: 0.5, urgent: 0.15, sad: 0.6, happy: 0.3,
  tired: 0.75, annoyed: 0.25,
};

/* How expressive a character is, the same numbers as the panel's CHARACTERS
   (js/voice.js): the server folds this into its `style` (`_apply`), so Studio
   1.0 here asked for full theatre where the panel asks for crisp and level —
   the phone's Studio came out as played as her Playful. */
const CHARACTER_DELIVERY: Record<Character, { intensity: number; breath: number; pace: number; pitch: number }> = {
  night: { intensity: 0.7, breath: 0.78, pace: 0.92, pitch: -0.06 },
  warm: { intensity: 0.62, breath: 0.45, pace: 0.97, pitch: -0.03 },
  studio: { intensity: 0.4, breath: 0.22, pace: 1.0, pitch: 0 },
  playful: { intensity: 0.66, breath: 0.3, pace: 1.06, pitch: 0.06 },
};

/* How much quieter or louder a feeling is said. The panel shaped this and the
   HUD did not, so her seductive line dropped 28% on the desktop and stayed at
   full level on the phone. Same numbers in both places. */
/* A question lifts, but not by the same amount in every feeling: a tired or sad
   question rises barely at all, an excited one nearly sings. The same numbers as
   clause_delivery() in server/tts.py and askScale() in js/voice.js. */
const SOFT_FEELINGS = new Set(["seductive", "caring", "sad", "apologetic", "tired"]);
const PUSHED_FEELINGS = new Set(["excited", "happy", "playful", "urgent", "annoyed", "angry"]);
/* Clipped, not raised: an annoyed question lifts a third of a plain one, the same
   rule as CLIPPED_EMOTIONS in server/tts.py and askScale() in js/voice.js. */
const CLIPPED_FEELINGS = new Set(["annoyed", "angry"]);

function askLift(feeling: string): number {
  /* The server's numbers exactly (clause_delivery: 0.5 clipped, 0.85 soft,
     1.45 pushed, 1.2 plain). These rows carried a stale ×1.2 — a soft question
     rose 1.02 semitones here against the server's 0.85, a clipped one 0.6
     against 0.5, a pushed one 1.74 against 1.45, while a plain question
     matched at 1.2 — so the same "Aa jao?" lifted a fifth higher on the
     phone's voice than on the server's or the panel's. */
  if (CLIPPED_FEELINGS.has(feeling)) return 0.5;
  if (SOFT_FEELINGS.has(feeling)) return 0.85;
  if (PUSHED_FEELINGS.has(feeling)) return 1.45;
  return 1.2;
}

const EMOTION_GAIN: Record<string, number> = {
  seductive: 0.72, caring: 0.82, apologetic: 0.8, warm: 1,
  playful: 1, focused: 1, excited: 1.05, urgent: 1.08,
  tired: 0.78, annoyed: 1.02,
  /* sad and happy had no row, so a sad line played as loud as a happy one
     while every other table already gave it its own quieter, lower treatment. */
  sad: 0.8, happy: 1.02,
};

/* The feeling each character speaks in when a clause carries none: the panel's
   `CHARACTERS[name].emotion`, which `shape()` falls back to
   (`EMOTIONS[emo] || EMOTIONS.warm`). The phone read a neutral clause as no
   feeling at all, so Night lost seductive's loudness (0.72), breath and height
   and that line came out at a flat 1.0, further from the microphone than the
   panel's. */
const CHARACTER_FEELING: Record<Character, string> = {
  night: "seductive", warm: "warm", studio: "focused", playful: "playful",
};

/* A feeling also sits at its own baseline pitch, the same numbers as
   EMOTIONS[feeling].pitch in js/voice.js: tired and sad lower, excited higher.
   Without it the phone said a tired line at the same height as a neutral one. */
const EMOTION_PITCH: Record<string, number> = {
  warm: -0.03, seductive: -0.08, playful: 0.06, caring: -0.04, focused: -0.02,
  excited: 0.1, apologetic: -0.07, urgent: 0.04, sad: -0.09, happy: 0.07,
  tired: -0.11, annoyed: -0.04,
};

/* How long a feeling holds the gap before the next clause: a tired or sad line
   hangs, an excited or urgent one runs on. Same factors as PAUSE_FEELING in
   js/voice.js, so the phone and the desktop breathe alike. */
const FEELING_PAUSE: Record<string, number> = {
  tired: 1.3, sad: 1.25, apologetic: 1.2, seductive: 1.15, caring: 1.1,
  warm: 1.05, happy: 1, focused: 0.95, playful: 0.95, annoyed: 0.92,
  excited: 0.88, urgent: 0.85,
};

/* The tempo a feeling carries, the same numbers as EMOTIONS[feeling].pace in
   js/voice.js: a tired line drags at 0.86 and an urgent one pushes at 1.14.
   Without this table the phone said every feeling at the character's pace, so a
   tired or an urgent line had no tempo of its own there while the panel and the
   server had one. */
const EMOTION_PACE: Record<string, number> = {
  warm: 0.97, seductive: 0.9, playful: 1.04, caring: 0.93, focused: 1.02,
  excited: 1.08, apologetic: 0.92, urgent: 1.14, sad: 0.9, happy: 1.04,
  tired: 0.86, annoyed: 1.02,
};

/* The browser's own voice, chosen the way the panel chooses it (pickBrowserVoice
   in js/voice.js): a remembered pick first, then a warm female name — including
   the Indian ones — inside the same language family, then that language's own
   default. An exact-language search alone fell through to the default voice on
   a phone whose only female voice is en-IN while the setting says en-US. */
const FEMALE_VOICE = /samantha|zira|aria|jenny|female|google uk english female|sonia|libby|natasha|hazel|susan|karen|moira|tessa|veena|kalpana|heera|lekha|aditi|ananya|google हिन्दी/i;

function pickBrowserVoice(want: string, chosen?: string): SpeechSynthesisVoice | undefined {
  const voices = speechSynthesis.getVoices();
  if (chosen) {
    const exact = voices.find((v) => v.name === chosen || v.voiceURI === chosen);
    if (exact) return exact;
  }
  const family = String(want || "en-US").slice(0, 2).toLowerCase();
  const same = voices.filter((v) => (v.lang || "").toLowerCase().startsWith(family));
  const pool = same.length ? same : voices;
  return pool.find((v) => FEMALE_VOICE.test(v.name))
    ?? voices.find((v) => v.lang === want)
    ?? voices[0];
}

const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));

/* The sentence marks of the scripts she answers in: Urdu ۔, Devanagari ।,
   Arabic/Gurmukhi question marks ؟ ？ and their commas ، ؛. The splitter already
   treats these as ends, so the lift and the pause must too. */
const QUESTION_END = /[?؟？]$/;
const THOUGHT_END = /[.!۔।！。]$/;
/* `!` is separated from a full stop: an exclamation lifts and runs on instead of
   settling like the end of a statement (same rule as clause_delivery). */
const EXCLAIM_END = /[!！]$/;
/* A colon or a dash announces what follows: it is held longer than a comma.
   The pause reads it, and so do the pace and the clause's own lift — the panel
   and the server now read the dash too (`lead` in js/voice.js and in
   clause_delivery), so a closing line that trails off "Theek hai —" keeps its
   pace and its lead-in lift on every layer. It used to slow to 0.9 and stay
   flat on the panel and through the server while the phone alone held it. */
const COLON_END = /[:：—–]$/;
const SOFT_END = /[,;،؛]$/;
/* A line that opens with one of these is being led into: she holds a little
   longer before it, the panel's OPENER rule in pauseAfter(). */
const OPENER = /^(so|now|anyway|alright|okay|well|but|then|and then|listen|look|first|honestly)\b/i;

/* The silence before the next clause, the panel's pauseAfter() move for move:
   a trailing thought waits longest, a full stop ends a thought, a question
   waits, a colon is held longer than a comma, an opener is led into. The phone
   held roughly double these gaps (question 300 against 150, comma 180 against
   65, full stop 290 against 175) and had no opener hold at all, so the same
   reply breathed twice as slowly on the phone as on the desktop. */
function pauseAfter(clause: string, next: string, feeling: string): number {
  const s = String(clause || "").trim().replace(/[)\]"'\u2019\u201d]+$/, "");
  let ms: number;
  if (/…$|\.\.\.$/.test(s)) ms = 230;
  else if (THOUGHT_END.test(s)) ms = 175;
  else if (QUESTION_END.test(s)) ms = 150;
  else if (COLON_END.test(s)) ms = 240;
  else if (/-$/.test(s)) ms = 120;
  else if (SOFT_END.test(s)) ms = 65;
  else ms = 55;
  if (OPENER.test(String(next || "").trim())) ms += 40;
  ms *= FEELING_PAUSE[feeling] ?? 1;
  return clamp(Math.round(ms), 40, 420);
}

/* A clause never lands on exactly the same note twice — the server's rule
   (clause_drift): under a quarter tone, so a question still sits above a
   closing line. Without it two identical sentences are said at one pitch. */
function clauseDrift(text: string, index: number) {
  let h = 0;
  // Code points, the server's own loop: see the note in js/voice.js.
  const s = Array.from(String(text || "")).slice(0, 120);
  for (let i = 0; i < s.length; i++) h = (h * 31 + (s[i].codePointAt(0) ?? 0)) % 997;
  return (h / 997 - 0.5) * 0.36 + (index % 2 ? 0.05 : -0.05);
}

/* How much energy a clause carries: gathered, leaning in, then settling — the
   same curve as intensityArc() in js/voice.js and clause_arc in server/tts.py,
   so the phone rises and falls where the other two do. The private three-step
   version (1 / 0.97 / 0.92) held every middle clause flat and exempted an
   excited ending that the server settles like any other. */
function clauseArc(index: number, total: number) {
  const n = Math.max(1, total | 0);
  if (n === 1) return 0.98;
  const x = clamp(index / (n - 1), 0, 1);
  const peak = 0.3;
  if (x <= peak) return 0.94 + 0.12 * (x / peak);
  return 1.06 - 0.2 * ((x - peak) / (1 - peak));
}

/* The panel's rule, clauseGain() in js/voice.js, move for move: a later clause
   sits a touch quieter, a question lifts, an exclamation lifts and does not fade
   the way a closing statement does, a closing line settles, a short line is
   softer. The phone used a one-of-four table instead (1.06 / 1.08 / 0.86 / 0.94),
   so a closing question came out 0.14 louder there than on the panel and a
   middle clause 0.02 quieter, and every position rule the panel applies on top
   of the mark was simply missing. */
function clauseGain(said: string, index: number, isLast: boolean): number {
  const s = said || "";
  const exclaim = /[!！]["'”’)\]]*$/.test(s);
  let g = 1;
  if (index > 0) g -= 0.04;
  if (/\?["'”’)]*$/.test(s)) g += 0.06;
  if (exclaim) g += 0.05;
  if (isLast && !exclaim) g -= 0.1;
  if (s.length < 18) g -= 0.03;
  return clamp(g, 0.78, 1.08);
}

/* The panel's humanised() move for move (js/voice.js): a comma where a person
   would draw breath inside a long clause, and a trailing softener on a very short
   line, which reads warm rather than clipped. *//* Deterministic micro-variation, the panel's `hash()` and `wobble()` move for
   move: -0.5..0.5 from a string, always the same for the same line so a
   replayed clause breathes the same way twice and the server's cache stays
   honest. The phone had none, so every line came out at exactly the same pace
   and every gap the same length, while the panel was never mechanically
   identical. */
function hash(str: string): string {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(36);
}

function wobble(text: string, salt: string): number {
  const h = hash(`${salt || ""}|${text || ""}`);
  let n = 0;
  for (let i = 0; i < h.length; i++) n = (n * 36 + parseInt(h[i], 36)) % 10007;
  return n / 10007 - 0.5;
}

/* The line as it will be heard. Both length tests in this file measure the
   line she says, not the markdown around it: the panel is handed the spoken
   text (`spokenText()` in js/voice.js) and the server measures `speakable()`
   (`clause_softener` in server/tts.py). Counting the written clause left
   "main abhi aa rahi hoon 😊😊" (28 units written, 22 spoken) without the "…"
   the other two layers give it, and "achha 👍👍 theek hai bilkul" running at the
   unslowed pace of a long line here while the panel and the server quickened it. */
function heardLength(text: string): number {
  return speaksAloud(String(text || "")).length;
}

/* Where the breath comma goes inside `text`: 55% of the way through what she
   says, walked back onto the written line word by word so a mark in the middle
   does not push the comma a word late. Mirrors `breath_point()` in
   server/tts.py, and the panel's own `indexOf(" ")` on the spoken text. */
function breathPoint(text: string): number {
  const target = Math.floor(heardLength(text) * 0.55);
  for (let i = 0; i < text.length; i++) {
    if (text[i] === " " && heardLength(text.slice(0, i)) >= target) return i;
  }
  return -1;
}

function humanised(text: string): string {
  /* Both moves land on the line she says, and the mark is placed on the written
     one: the panel is handed `spokenText()`, so its comma falls at 55% of the
     words. Measuring the written line here drew it a word early on a marked
     line ("`Koi baat nahi … bahut bahut`"), and the softener put its "…" after
     a closing `*`, where `speaksAloud()`'s star strip could no longer see it. */
  let s = String(text || "");
  const heard = speaksAloud(s);
  if (heard.length > 70 && !/[,;:—]/.test(heard)) {
    const cut = heard.indexOf(" ", Math.floor(heard.length * 0.55));
    let mid = -1;
    if (cut > 24) {
      for (let i = 0; i < s.length; i++) {
        if (s[i] === " " && heardLength(s.slice(0, i)) >= cut) { mid = i; break; }
      }
    }
    if (mid > 24) s = `${s.slice(0, mid)},${s.slice(mid)}`;
  }
  if (heard.length < 26 && !/[.!?…۔।؟！]$/.test(heard)) {
    let end = s.length;
    while (end > 0 && "*_`~".includes(s[end - 1])) end -= 1;
    s = `${s.slice(0, end)}…${s.slice(end)}`;
  }
  return s;
}

function contour(index: number, total: number, clause: string, character: Character,
                 next = "", overall = "") {
  /* `"Aa jao?"` closes on the quote, not the mark: without this strip a quoted
     question was read as a statement (same rule as spoken_tail in server/tts.py). */
  const said = clause.trim().replace(/[)\]"'”’»]+$/, "");
  const question = QUESTION_END.test(said);
  const exclaim = EXCLAIM_END.test(said);
  const last = index === total - 1;
  const short = heardLength(said) < 26;
  /* Tested on the humanised text, as the panel does: humanised() gives a short
     line its trailing "…", so testing the raw clause missed the breath on
     exactly the lines that just earned it — and ASCII "..." was not read as a
     trailing thought at all, where the panel accepts both. */
  const spoken = humanised(said);
  const trailing = /…$|\.\.\.$/.test(spoken.replace(/[*_`~]+$/, ""));
  /* The lift is the server's `trailing`: a "…" she wrote. The phone never made
     it, so "theek hai…" sat 0.4 semitones lower here than through the server. */
  const writtenTrailing = /…$|\.\.\.$/.test(said.replace(/[*_`~]+$/, ""));
  const mood = CHARACTER_DELIVERY[character] ?? CHARACTER_DELIVERY.warm;
  const feeling = detectEmotion(clause) || overall || CHARACTER_FEELING[character] || "";
  const feelingGain = EMOTION_GAIN[feeling] ?? 1;
  const gain = clauseGain(said, index, last) * feelingGain;
  const rate = question ? 1.03 : exclaim ? 1.05 : COLON_END.test(said) ? 0.98 : last ? 0.9 : 1;
  /* A question lifts, an exclamation lifts and runs on, a closing line settles
     and slows, a short line is said softer — the same moves a person makes
     across one reply. The energy curve is the shared one (`clauseArc`). */
  const arc = clauseArc(index, total);
  const feelingPitch = EMOTION_PITCH[feeling] ?? 0;
  const feelingPace = EMOTION_PACE[feeling] ?? 1;
  /* A clipped feeling does not settle either: an irritated last line would drop
     away like a sighed one and read as hurt, not annoyed. The server's rule
     (clause_delivery: `settle`) and the panel's (clausePitchOffset). */
  /* A closing line settles only when it ends the reply *and* ends on a full
     stop: an unmarked last clause is a trailing thought, and humanised() has
     already given it a "…" to lean in on. Position alone settled those, so
     "theek hai…" sank 0.8 where the panel lifted it 0.4. The panel's rule is
     `[.!۔।。]` on the last clause; the pace keeps using the position. */
  const closing = last && THOUGHT_END.test(said);
  const settle = CLIPPED_FEELINGS.has(feeling) ? 0 : -0.8;
  /* The clause's own mark: a question lifts, an exclamation lifts and runs on,
     a colon leads in, a closing line settles. */
  const contour = question ? askLift(feeling) : exclaim ? 0.9
    : COLON_END.test(said) ? 0.4 : closing ? settle : 0;
  const delivery: Delivery = {
    /* The two moves a person makes on a clause, the panel's humanised()
       (js/voice.js): a comma where they would draw breath in a long run-on, and
       a trailing softener on a very short line. The phone sent every clause
       exactly as written, so a 90-character sentence went out as one held
       breath and "Haan" arrived clipped. */
    text: spoken,
    /* The mark and its arc, applied here: `/api/tts` speaks one clause and never
       runs `clause_delivery` (only the streaming path does), so this is the only
       place the bend exists on the phone's server voice. `rate` carries the mark
       (1.03 / 1.05 / 0.9); the arc scales how far it travels. */
    pace: clamp((1 + (rate - 1) * arc) * (short ? 0.97 : 1) * feelingPace
      * (1 + wobble(clause, "pace") * 0.03), 0.6, 1.4),
    /* The character's own height, halved as the panel halves it (shape():
       `(cfg.pitch || 0) * 0.5`). It was missing here, so Night was not lower than
       Playful on the phone — 0.12 semitones of character simply absent — while
       the panel and the server carried it. */
    pitch: clamp(mood.pitch * 0.5 + feelingPitch + contour * arc + clauseDrift(clause, index)
      + (writtenTrailing ? 0.4 : 0), -6, 6),
    /* The character's own intensity, flat: it is the preset knob the server
       folds into `style` and `softening` (`_apply` in server/tts.py), not a
       clause mark. This was `mood.intensity * arc`, so her style and softening
       drifted clause to clause on the phone (Night 0.65 → 0.66 → 0.70 → 0.61)
       while the panel sent the preset value (0.7) for every clause and the
       server's `clause_arc` says the arc scales the marks, never the setting. */
    intensity: clamp(mood.intensity, 0, 1),
    /* Distance from the microphone, the server's rule (clause_delivery:
       `breath`): the last line leans in, a trailing thought and a soft feeling
       draw close, an excited or clipped one pulls back. Only the last-clause
       and trailing terms were here. */
    /* The base breath is the character's and the feeling's together, weighted as
       the panel weights them (`0.6 * char + 0.6 * feeling`), and it rides the
       arc. The feeling's own breath was missing here, so a seductive line drew
       only as close as the character alone allowed: on Warm that is 0.42 where
       the panel has 0.6 * (0.45 + 0.72) = 0.702, and the whole clause came out
       1.0 close on the panel against 0.72 on the phone. */
    breath: clamp(0.6 * (mood.breath + (EMOTION_BREATH[feeling] ?? 0)) * arc * (last ? 1.12 : 1)
      + (trailing ? 0.30 : 0)
      + (SOFT_FEELINGS.has(feeling) ? 0.20 : 0)
      - (CLIPPED_FEELINGS.has(feeling) ? 0.05
        : (exclaim || PUSHED_FEELINGS.has(feeling)) ? 0.20 : 0)
      + (short && !exclaim ? 0.10 : 0)
      + (last ? 0.12 : 0), 0, 1),
    emotion: feeling,
  };
  /* The silence a person leaves after a sentence: `pauseAfter` carries the
     panel's whole rule, including the opener hold and the feeling factor. */
  const held = pauseAfter(said, next, feeling);
  return { gain, rate, question, exclaim, last, delivery, pause: held };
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

async function fetchClause(clause: string, style: Character, delivery: Delivery,
                           previous: string, next: string): Promise<AudioBuffer | null> {
  const g = ensureGraph();
  if (!g) return null;
  const key = `${style}|${JSON.stringify(delivery)}|${previous}|${clause}|${next}`;
  const cached = blobs.get(key);
  if (cached) return g.ctx.decodeAudioData(await (await fetch(cached)).arrayBuffer());
  const res = await fetch("/api/tts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text: delivery.text || clause, style,
      // The bare clause pitch, base half and feeling height left out: the
      // server adds both inside its own clause_delivery before the round, so
      // sending them too double-counted them and a question could round a
      // semitone low ("Udaas udaas?" said level where the server said sad).
      // The browser voice below keeps the full contour.
      pace: delivery.pace,
      pitch: delivery.pitch - CHARACTER_DELIVERY[style].pitch * 0.5
        - (EMOTION_PITCH[delivery.emotion] ?? 0),
      intensity: delivery.intensity, breath: delivery.breath,
      emotion: delivery.emotion,
      previous: previous.slice(0, 600), next: next.slice(0, 600),
    }),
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

/* The phone cannot act a tag, it would say "sighs" out loud. */
/* The map the panel and the server share: only the fractions a person writes in
   a recipe are words; "5/12" is a date in this house, not five twelfths. */
const SPOKEN_FRACTIONS: Record<string, string> = {
  "1/2": "half", "1/4": "a quarter", "3/4": "three quarters",
  "1/3": "a third", "2/3": "two thirds", "1/8": "an eighth", "3/8": "three eighths",
};

const MONTHS = ["January", "February", "March", "April", "May", "June", "July",
  "August", "September", "October", "November", "December"];

function spokenDate(day: string, month: string, year: string) {
  const name = MONTHS[Number(month) - 1];
  return name ? `${Number(day)} ${name} ${year}` : null;
}

/* What she says, before any engine reads it. The panel (shape() in js/voice.js)
   and the server (speakable() in server/tts.py) carry this rule set; the phone
   only stripped tags, so the browser voice — the one she actually speaks with
   now — read "₹500" as a symbol, "1/2 cup" as "one slash two", "25°C" as "25 C"
   and "1,00,000" with commas in the middle of the number. */
function speaksAloud(text: string): string {
  let s = text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/(^|\s)[*_]{1,2}([^*_]+)[*_]{1,2}(?=\s|$)/g, "$1$2")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/^\s*(?:[-*•]|\d+[.)])\s+/gm, "")
    /* A markdown table read aloud is "pipe Naam pipe Kaam pipe": the separator
       row goes silent and a data row becomes its cells, as _TABLE_ROW does. */
    .replace(/^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-*:?\s*$/gm, " ")
    .replace(/^\s*\|(.+)\|\s*$/gm, (m, cells) =>
      cells.split("|").map((c: string) => c.trim()).filter(Boolean).join(", "))
    .replace(/https?:\/\/\S+/gi, "a link")
    .replace(/~\/[\w./-]*/g, "your project folder")
    /* A mark is a feeling to read, not a word to say: the panel and the server
       strip emoji before speaking (`speakable()` in server/tts.py), and this
       layer handed "❤️" to the browser engine, which said "red heart" mid-line. */
    .replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}]/gu, " ")
    /* A file name is a name, not marks: the panel and the server both say
       "ELLA dot js" and "js slash voice dot js", and this layer handed the
       browser engine the raw "ELLA.js" and "js/voice.js". A slash between two
       digits stays: that is a date or a recipe amount, read by the rules below. */
    .replace(/\b([\w-]+)\.(js|ts|tsx|jsx|py|json|md|css|html|sh|yml|yaml|sql|toml|env|lock|txt|png|jpg|svg)\b/gi,
      "$1 dot $2")
    .replace(/\s\/\s/g, " slash ")
    .replace(/(\w)\/(\w)/g, (m: string, a: string, b: string) =>
      (/\d/.test(a) && /\d/.test(b) ? m : `${a} slash ${b}`))
    .replace(/\[([^\[\]]{1,40})\]/g, (m, tag) =>
      Object.prototype.hasOwnProperty.call(SOUNDABLE, tag.trim().toLowerCase()) ? " " : m);

  /* Two words written as one, then a known acronym said as letters: the panel
     splits snake_case and camelCase and reads ACRONYMS before speaking, and the
     server does the same. This layer handed "api", "db" and "useState" to the
     engine as words — "appy" for an API, "db" for a database. */
  s = s
    .replace(/([A-Za-z0-9])_+([A-Za-z0-9])/g, "$1 $2")
    .replace(/([A-Za-z0-9])_+([A-Za-z0-9])/g, "$1 $2")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/\b([A-Za-z]{2,6})s?\b/g, (m: string, w: string) => {
      const hit = ACRONYMS[w.toLowerCase()];
      if (!hit) return m;
      const plural = m.endsWith("s") && !w.endsWith("s");
      return plural ? `${hit}s` : hit;
    });

  s = s.replace(/&&/g, " and ")
    .replace(/\s*&\s*/g, " and ")
    .replace(/\s*→\s*/g, " to ")
    .replace(/\s*->\s*/g, " to ")
    .replace(/\s*≥\s*/g, " at least ")
    .replace(/\s*≤\s*/g, " at most ")
    .replace(/\s*≈\s*/g, " about ")
    .replace(/\s+×\s+/g, " times ")
    .replace(/%+/g, "%")
    .replace(/(\d)\s*%/g, "$1 percent")
    .replace(/₹\s*(\d[\d,]*(?:\.\d+)?)/g, "$1 rupees")
    .replace(/€\s*(\d[\d,]*(?:\.\d+)?)/g, "$1 euros")
    .replace(/\$\s*(\d[\d,]*(?:\.\d+)?)/g, "$1 dollars")
    .replace(/(\d[\d,]*(?:\.\d+)?)\s*\$/g, "$1 dollars")
    .replace(/\b(?:Rs\.?|INR)\s*(\d[\d,]*(?:\.\d+)?)/gi, "$1 rupees")
    .replace(/\s*\+\s*/g, " plus ")
    .replace(/\b(\d{1,2})\/(\d{1,2})\/(\d{4})\b/g,
      (m, d, mo, y) => spokenDate(d, mo, y) ?? m)
    .replace(/\b(\d{4})-(\d{1,2})-(\d{1,2})\b/g,
      (m, y, mo, d) => spokenDate(d, mo, y) ?? m)
    .replace(/\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b/g,
      (m, d, mo, y) => spokenDate(d, mo, y) ?? m)
    .replace(/\b(\d{1,2})\.(\d{2})(?=\s*(?:baje|bje|am|pm)\b)/gi, "$1:$2 ")
    .replace(/\b(\d{1,3})[-–](\d{1,3})\b/g, "$1 se $2")
    .replace(/(?<![\d.])\d[\d,]*(?:\.\d+)?(?![\d])/g, (num) => {
      if (!num.includes(",")) return num;
      const whole = num.split(".")[0];
      const grouped = /^\d{1,3}(?:,\d{3})+$/.test(whole) || /^\d{1,2}(?:,\d{2})*,\d{3}$/.test(whole);
      return grouped ? num.replace(/,/g, "") : num;
    })
    .replace(/\s*(?:\.{2,}|…)\s*(?:(?:\.{2,}|…)\s*)*/g, "… ")
    .replace(/(?<=\d)\s*[x*×]\s*(?=\d)/g, " times ")
    .replace(/(?<=\d)\s*=\s*(?=\d)/g, " equals ")
    .replace(/(\d)\s*(km|cm|mm|kg|mg|ml|GB|MB|KB|TB|mbps|ms|hrs?|mins?|secs?)\b/gi, "$1 $2")
    .replace(/(\d)\s*°\s*C\b/gi, "$1 degrees celsius")
    .replace(/(\d)\s*°\s*F\b/gi, "$1 degrees fahrenheit")
    .replace(/(?<![\d/.])(1\/2|1\/4|3\/4|1\/3|2\/3|1\/8|3\/8)(?![\d/.])/g,
      (m) => SPOKEN_FRACTIONS[m] || m)
    .replace(/([!?])\1+/g, "$1")
    .replace(/\s+([,.;:!?…])/g, "$1")
    .replace(/\s{2,}/g, " ")
    .trim();
  return s;
}

/* The characters' own height in the server presets' unit (PRESETS `pitch`:
   Night -2, Warm 0, Studio 0, Playful +2 semitones), so the browser voice sits
   where ElevenLabs and MiniMax are told to sit. The private 0.9 / 1.12 / 1.02
   ratio it used put Warm and Studio a third of a semitone above that height and
   Night a fifth below it. */
const CHARACTER_HEIGHT: Record<Character, number> = { night: -2, warm: 0, studio: 0, playful: 2 };

function browserClause(clause: string, style: Character, c: ReturnType<typeof contour>,
                       index = 0): Promise<void> {
  return new Promise((resolve) => {
    if (typeof speechSynthesis === "undefined") return resolve();
    const s = readSettings();
    const u = new SpeechSynthesisUtterance(speaksAloud(c.delivery.text || clause).slice(0, 400));
    // The character's own pace and the clause's mark: the panel's 0.92 / 0.97 /
    // 1.00 / 1.06 and the server presets' `speed`. A private 0.9 / 1.07 made
    // Night slower than she is and Playful quicker, and left Warm at a straight
    // read where both other voices have her unhurried.
    const characterPace = CHARACTER_DELIVERY[style]?.pace ?? 1;
    u.lang = s.lang;
    /* The character's pace, the clause's mark and its arc, and the feeling's own
       tempo — the product `contour` already built for the audio paths, which is
       what the panel hands the browser voice (`clamp(shaped.pace, 0.6, 1.5)`).
       Reading `c.rate` alone left a tired or an urgent line at the mark's pace,
       so the phone's browser voice had no feeling in its tempo at all. */
    u.rate = clamp(characterPace * c.delivery.pace, 0.6, 1.5);
    /* The panel's own conversion: `2^(clause semitones / 12) * 2^(height / 12)`.
       `c.delivery.pitch` is already in semitones — the feeling's height, the
       clause's mark scaled by the arc and the drift — so it multiplies in
       exactly as the panel's `shaped.pitch` does. It used to be added as flat
       ratio offsets (`+ 0.08`, `feeling * 0.35`, `drift * 0.35`), which made a
       sad line drop about 0.6 semitones deeper here than anywhere else and let
       the mark lift every clause by the same amount, arc or no arc. */
    u.pitch = Math.pow(2, CHARACTER_HEIGHT[style] / 12) * Math.pow(2, (c.delivery.pitch ?? 0) / 12);
    u.volume = Math.min(1, c.gain);
    const want = pickBrowserVoice(s.lang);
    if (want) u.voice = want;
    u.onend = () => resolve();
    u.onerror = () => resolve();
    speechSynthesis.speak(u);
  });
}

/* An inhale before a new thought. Generated rather than sampled: the classic
   panel plays one (js/voice.js playBreath) and the HUD never did, which is part
   of why its clauses ran together like a list read out loud. */
function breath(g: Graph, amount: number): Promise<void> {
  const ctx = g.ctx;
  const len = Math.max(1, Math.floor(ctx.sampleRate * 0.2));
  const buf = ctx.createBuffer(1, len, ctx.sampleRate);
  const data = buf.getChannelData(0);
  for (let i = 0; i < len; i++) {
    /* a soft swell in and out, so neither edge clicks */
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

/* The silence after a clause. At a sentence end she takes a breath into it;
   after a comma she does not. The gap is jittered and padded as the panel's
   sleep is (`base + wobble(text, 'pause') * 40 + 20` in js/voice.js): without
   it every gap here was exactly 20 ms shorter and always the same length. */
async function gap(c: ReturnType<typeof contour>): Promise<void> {
  const g = ensureGraph();
  const ms = c.pause + wobble(c.delivery.text, "pause") * 40 + 20;
  if (g && c.pause >= 290 && c.delivery.breath >= 0.35) {
    const b = breath(g, c.delivery.breath);
    await new Promise<void>((r) => setTimeout(r, Math.max(0, ms - 130)));
    await b;
    return;
  }
  await new Promise<void>((r) => setTimeout(r, ms));
}

/* A clause that fails does not silence the server voice for the rest of the
   session: one 429 or one dropped request used to leave her on the browser's
   robotic voice until the page was reloaded. The wait grows on repeat
   failures and resets as soon as the server speaks again. */
let serverDownUntil = 0;
let serverFails = 0;

function serverUsable(): boolean {
  return performance.now() >= serverDownUntil;
}

function serverFailed(): void {
  serverFails = Math.min(serverFails + 1, 5);
  serverDownUntil = performance.now() + Math.min(30_000 * (2 ** (serverFails - 1)), 300_000);
}

function serverSpoke(): void {
  serverFails = 0;
  serverDownUntil = 0;
}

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
  /* The panel's `overall`: a feeling anywhere in the reply carries into a
     clause that has none of its own, before the character's own stands in. */
  const overall = detectEmotion(parts.join(" ")) ?? "";
  for (let i = 0; i < parts.length; i++) {
    if (mine !== stopFlag) return;
    const c = contour(i, parts.length, parts[i], character, parts[i + 1] ?? "", overall);
    const previous = parts[i - 1] ?? "";
    const next = parts[i + 1] ?? "";
    if (serverUsable()) {
      try {
        const audio = await (prefetch ?? fetchClause(parts[i], character, c.delivery, previous, next));
        if (i + 1 < parts.length) {
          const n = contour(i + 1, parts.length, parts[i + 1], character, parts[i + 2] ?? "", overall);
          prefetch = fetchClause(parts[i + 1], character, n.delivery, parts[i], parts[i + 2] ?? "");
        } else {
          prefetch = null;
        }
        if (audio) {
          serverSpoke();
          // The server already spoke this clause at c.delivery.pace; playing it
          // at c.rate again slowed it twice and dragged the pitch down with it.
          await play(audio, c.gain, 1);
          if (i + 1 < parts.length && mine === stopFlag) await gap(c);
          continue;
        }
      } catch {
        /* server has no key, no quota, or the network is down: the browser speaks */
        serverFailed();
      }
    }
    if (mine !== stopFlag) return;
    await browserClause(parts[i], character, c, i);
    if (i + 1 < parts.length && mine === stopFlag) await gap(c);
  }
  if (prefetch) prefetch.catch(() => { /* nothing left to play */ });
}

export function stopSpeaking() {
  stopFlag++;
  current?.stop();
  current = null;
  try { speechSynthesis.cancel(); } catch { /* noop */ }
}
