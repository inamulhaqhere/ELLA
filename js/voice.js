/* ELLA · voice — provider chain, prosody shaping, streaming playback, barge-in. */
(function () {
  'use strict';

  const STORE_KEY = 'ella.voice.v1';

  const DEFAULTS = {
    provider: 'browser',
    fallback: 'browser',
    keys: {},
    group: '',
    voiceId: '',
    model: '',
    proxy: '',
    localTts: '',
    emotion: 'warm',
    intensity: 0.65,
    breath: 0.45,
    pace: 0.95,
    pitch: 0,
    autoEmotion: true,
    arc: true,
    normalise: true,
    humanise: true,
    stream: true,
    bargeIn: true,
    localStt: false,
    cache: true,
    wake: true,
    wakeWord: 'ella',
    lang: 'en-US',
    ack: true,
    bed: false,
    autoMood: true,
    character: '',
  };

  /* One tap for a whole mood — emotion, pace, breath and pitch move together,
     because "seductive" is not a single slider. */
  /* How far a feeling moves the character's stability, the same numbers as
     EMOTION_MAP in server/tts.py: a sad line is steadier, a playful one looser. */
  const FEELING_STABILITY = {
    seductive: -0.1, warm: 0, caring: 0.06, playful: -0.05, excited: -0.08,
    apologetic: 0.05, urgent: -0.04, focused: 0.08, sad: 0.1, happy: -0.04,
    tired: 0.09, annoyed: -0.03,
  };

  /* How far a feeling moves the character's expression, the same numbers as
     EMOTION_MAP in server/tts.py: seductive and excited push, focused and sad
     hold back. */
  const FEELING_STYLE = {
    seductive: 0.15, warm: 0.05, caring: -0.05, playful: 0.12, excited: 0.15,
    apologetic: -0.05, urgent: 0.08, focused: -0.1, sad: -0.1, happy: 0.1,
    tired: -0.08, annoyed: 0.06,
  };

  /* The feeling's own MiniMax emotion, the same names as EMOTION_MAP in
     server/tts.py. The panel used only the character's default, so a sad or
     seductive clause came back in the character's mood — the server has had the
     feeling win since its emotion list was built. */
  const FEELING_MINIMAX = {
    seductive: 'whisper', warm: 'happy', caring: 'calm', playful: 'happy',
    excited: 'happy', apologetic: 'sad', urgent: 'calm', focused: 'calm',
    sad: 'sad', happy: 'happy', tired: 'sad', annoyed: 'angry',
  };

  /* Whole semitones a feeling adds when a clause carries no swing of its own,
     the server's EMOTION_STEP: MiniMax pitch is an integer, so a feeling's
     fractional height is said as one step where it reads as that feeling. */
  const FEELING_STEP = {
    seductive: -1, apologetic: -1, sad: -1, tired: -1,
    excited: 1, happy: 1, playful: 1,
  };

  /* `similarity` is each character's own, the same numbers as the server's
     PRESETS: a hardcoded 0.82 for all four made the panel's night, warm, studio
     and playful voices more alike than the server's. `stability` is the base the
     feeling and the breathiness move (see the ElevenLabs body below).
     `softening` is how close this character is said, again the server's own
     numbers (PRESETS.softening): it is the base the MiniMax close-mic knob
     starts from. */
  const CHARACTERS = {
    night: { label: 'Night', note: 'close, slow, breathy', emotion: 'seductive', intensity: 0.7, breath: 0.78, pace: 0.92, pitch: -0.06, height: -2, similarity: 0.82, stability: 0.32, style: 0.62, softening: 0.62 },
    warm: { label: 'Warm', note: 'the default — easy, glad you are here', emotion: 'warm', intensity: 0.62, breath: 0.45, pace: 0.97, pitch: -0.03, height: 0, similarity: 0.80, stability: 0.45, style: 0.45, softening: 0.35 },
    studio: { label: 'Studio', note: 'crisp, level, no theatre', emotion: 'focused', intensity: 0.4, breath: 0.22, pace: 1.00, pitch: 0, height: 0, similarity: 0.85, stability: 0.60, style: 0.25, softening: 0.10 },
    playful: { label: 'Playful', note: 'quick, smiling, light', emotion: 'playful', intensity: 0.66, breath: 0.3, pace: 1.06, pitch: 0.06, height: 2, similarity: 0.78, stability: 0.38, style: 0.72, softening: 0.22 },
  };

  /* Bracketed tags are directions only for the models that read them (v3/v4).
     An invented one — "[breathily]" — is read out loud as words, so the list
     below is the documented set and everything else is filtered before send. */
  const KNOWN_TAGS = new Set([
    'laughs', 'whispers', 'sighs', 'exhales', 'gasps', 'clears throat', 'shouts',
    'sarcastic', 'curious', 'excited', 'happy', 'sad', 'angry', 'crying',
    'mischievously', 'softly', 'rushed', 'drawn out', 'thoughtful', 'surprised',
    'chuckles', 'snorts', 'laughs harder', 'starts laughing', 'wheezing',
    'exhales sharply', 'pause', 'short pause', 'long pause',
  ]);
  const isKnownTag = (t) => KNOWN_TAGS.has(String(t || '').replace(/[\[\]]/g, '').trim().toLowerCase());

  /* MiniMax writes a direction in parentheses and only performs them on 2.8;
     on any other model the parenthesis is read as pronunciation. */
  const MINI_INTERJECTIONS = {
    laughs: 'laughs', 'laughs harder': 'laughs', chuckles: 'chuckle', sighs: 'sighs',
    exhales: 'exhale', 'exhales sharply': 'exhale', gasps: 'gasps', snorts: 'snorts',
    'clears throat': 'clear-throat',
  };
  const miniText = (text, miniModel) => {
    const plain = String(text || '').replace(/\[([^\[\]]{1,40})\]/g, ' ').replace(/\s{2,}/g, ' ').trim();
    if (!/^speech-2\.8/i.test(miniModel || '')) return plain;
    const found = [...String(text || '').matchAll(/\[([^\[\]]{1,40})\]/g)]
      .map((m) => MINI_INTERJECTIONS[m[1].trim().toLowerCase()])
      .filter(Boolean);
    const uniq = [...new Set(found)].slice(0, 2);
    return uniq.length ? `${uniq.map((t) => `(${t})`).join(' ')} ${plain}` : plain;
  };

  /* Emotion vocabulary: one intent, four provider dialects. */
  const EMOTIONS = {
    warm: {
      tags: ['[softly]', '[chuckles]'],
      instructions: 'Warm, low and unhurried. Speak like someone who is glad you walked in — close, easy, a little smiling.',
      miniEmotion: 'happy', cartesia: ['positivity', 'calm'], eleven: { stability: 0.55, style: 0.18 },
      pace: 0.97, pitch: -0.03, breath: 0.4,
    },
    seductive: {
      tags: ['[softly]', '[whispers]', '[sighs]'],
      instructions: 'Intimate and slow, close to the microphone. Breathy consonants, long vowels, small pauses that let the room breathe. Never theatrical — restrained is what makes it land.',
      miniEmotion: 'whisper', cartesia: ['positivity', 'calm', 'curiosity'], eleven: { stability: 0.34, style: 0.62 },
      pace: 0.9, pitch: -0.08, breath: 0.72,
    },
    playful: {
      tags: ['[chuckles]', '[laughs]'],
      instructions: 'Light, quick, amused — a smile you can hear. Little upward lifts at the end of phrases.',
      miniEmotion: 'happy', cartesia: ['positivity', 'surprise'], eleven: { stability: 0.45, style: 0.5 },
      pace: 1.04, pitch: 0.06, breath: 0.3,
    },
    caring: {
      tags: ['[softly]', '[sighs]'],
      instructions: 'Gentle and steady, the way you talk to someone tired. Slow the last two words of every sentence.',
      miniEmotion: 'happy', cartesia: ['positivity', 'calm'], eleven: { stability: 0.62, style: 0.2 },
      pace: 0.93, pitch: -0.04, breath: 0.55,
    },
    focused: {
      tags: [],
      instructions: 'Crisp, low, efficient. No filler, no lift at the end. Confident and level.',
      miniEmotion: 'neutral', cartesia: ['calm'], eleven: { stability: 0.7, style: 0.12 },
      pace: 1.02, pitch: -0.02, breath: 0.2,
    },
    excited: {
      tags: ['[excited]', '[laughs]'],
      instructions: 'Bright and quick with real energy behind it — the voice of someone who found something good.',
      miniEmotion: 'happy', cartesia: ['positivity', 'surprise'], eleven: { stability: 0.4, style: 0.66 },
      pace: 1.08, pitch: 0.1, breath: 0.25,
    },
    apologetic: {
      tags: ['[sighs]', '[softly]'],
      instructions: 'Quiet and sincere, slightly slower, trailing off at the end. Say it plainly — no performance.',
      miniEmotion: 'sad', cartesia: ['sadness', 'calm'], eleven: { stability: 0.6, style: 0.3 },
      pace: 0.92, pitch: -0.07, breath: 0.5,
    },
    urgent: {
      tags: ['[rushed]'],
      instructions: 'Fast, tight, front-loaded. Hit the important word first and keep the rest short.',
      miniEmotion: 'surprised', cartesia: ['surprise', 'anger'], eleven: { stability: 0.38, style: 0.5 },
      pace: 1.14, pitch: 0.04, breath: 0.15,
    },
    sad: {
      tags: ['[sighs]', '[softly]'],
      instructions: 'Quiet, slow and low, with a little space around the words. Nothing bright in it.',
      miniEmotion: 'sad', cartesia: ['sadness', 'calm'], eleven: { stability: 0.62, style: 0.35 },
      pace: 0.9, pitch: -0.09, breath: 0.6,
    },
    happy: {
      tags: ['[happy]', '[laughs]'],
      instructions: 'Warm and bright, a real smile behind it, quickening slightly towards the end.',
      miniEmotion: 'happy', cartesia: ['positivity'], eleven: { stability: 0.45, style: 0.55 },
      pace: 1.04, pitch: 0.07, breath: 0.3,
    },
    // Same two feelings as server/tts.py: a tired user and a frustrated one were
    // both said at her full pace and brightness.
    tired: {
      tags: ['[sighs]', '[exhales]'],
      instructions: 'Slow and heavy, the words arriving a little late, air going out of the line.',
      miniEmotion: 'sad', cartesia: ['sadness', 'calm'], eleven: { stability: 0.66, style: 0.28 },
      pace: 0.86, pitch: -0.11, breath: 0.75,
    },
    annoyed: {
      tags: ['[sighs]'],
      instructions: 'Flat and clipped, an irritated edge held back, no brightness at all.',
      miniEmotion: 'angry', cartesia: ['anger'], eleven: { stability: 0.5, style: 0.62 },
      pace: 1.02, pitch: -0.04, breath: 0.25,
    },
  };

  // Same vocabulary as server/tts.py EMOTION_CUES: she speaks Hinglish, so the
  // panel's own-key path has to hear "dil se" and "thak gaye", not only English.
  const EMOTION_WORDS = {
    seductive: ['bed', 'night', 'miss', 'close', 'alone', 'stay', 'babe', 'darling', 'love', 'hold', 'dil se', 'jaan', 'pyar', 'paas aao', 'raat ko', 'miss kiya', 'close to me', 'pyar karti', 'pyar karta', 'tumse pyar', 'miss kar rahi', 'tumhare bina', 'dil karta', 'intezaar', 'raat ho gayi', 'miss karti', 'miss karta', 'tumhari yaad', 'tumhe yaad', 'tum pasand ho', 'mohabbat', 'baahon mein', 'kareeb aao', 'mujhe pasand ho', 'tum bahut special', 'i really like you', 'you look beautiful', 'hold me', 'i miss us', 'mean a lot to me', 'i need you'],
    caring: ['tired', 'sleep', 'rest', 'care', 'okay', 'hurt', 'water', 'eat', 'breathe', 'aram', 'thak gaye', 'thak lag', 'thak rahe', 'thak lage', 'pani pi', 'so jao', 'khana kha', 'bhookh', 'take care', 'rest well', 'ghabrao mat', 'tension mat', 'fikr mat', 'main hoon na', 'koi baat nahi', 'ro mat', 'honsla', 'sambhal jaoge', 'baith jao', 'chai bana', 'kya chal raha', 'apna khayal', 'khayal rakho', 'saath hoon', 'here for you', 'get some rest', 'worried about you', 'need a hug'],
    playful: ['haha', 'fun', 'joke', 'nice', 'cool', 'game', 'guess', 'plot twist', 'mazaa', 'mazedaar', 'kya baat', 'wah wah', 'acha joke'],
    excited: ['great', 'done', 'shipped', 'win', 'yes', 'finally', 'amazing', 'passed', 'perfect', 'zabardast', 'shabash', 'ho gaya', 'well done'],
    apologetic: ['sorry', 'meri ghalti', 'galti ho gayi', 'maaf', 'my fault', 'mistake', 'maaf kar', 'maaf kar do', 'maaf karna', 'sorry yaar', 'apolog', 'failed', 'wrong'],
    urgent: ['now', 'urgent', 'immediately', 'broken', 'down', 'crash', 'alert', 'stop', 'abhi', 'turant', 'jaldi', 'right now', 'jaldi batao', 'jaldi karo', 'jaldi se', 'fatafat', 'abhi batao'],
    focused: ['code', 'build', 'test', 'file', 'deploy', 'commit', 'fix', 'error', 'log'],
    sad: ['udaas', 'udaasi', 'bura laga', 'dil bhar', 'afsoos', 'rona', 'rone', 'akela', 'miss karta', 'miss you', 'feel sad', 'so sad', 'dhoka diya', 'bahut dukhi', 'rona aa', 'afsos', 'o', 'dukh', 'bura hua', 'dil dukha', 'laga', 'akela hoon', 'akela feel', 'kami mehsoos', 'rula diya', 'bura ho gaya', 'udaas hoon', 'udas hoon', 'i feel so alone', 'nobody cares', 'feel invisible', 'that really hurt', 'it hurts so much', 'i feel nothing', 'done with this', 'take it anymore'],
    happy: ['khush', 'khushi', 'acha laga', 'mubarak', 'so happy', 'bahut acha', 'khushkhabri', 'khushkhabri hai', 'good news', 'khush hoon', 'khush hu', 'bahut khush', 'mazaa aa gaya', 'accha laga', 'kitna pyaara'],
    tired: ['thak gaya', 'thak gayi', 'thaka hua', 'thaki hui', 'neend aa', 'neend nahi', 'soya nahi', 'soyi nahi', 'dimaag lag', 'exhausted', 'koi energy nahi', 'sust', 'kamzori', 'pressure mein', 'pressure hai'],
    annoyed: ['gussa', 'gussa aa', 'gussa hai', 'gussa ho', 'gusse', 'irritate', 'chidh', 'chidhaya', 'frustrat', 'annoyed', 'pareshan kar raha', 'sir dard kar raha', 'bas bas', 'bas bas ho gaya', 'bas bas ho gaya hai', 'ab bas', 'sab kuch bas', 'hadd ho gayi', 'naraz', 'naaraz', 'naraz kar', 'naraz ho', 'narazgi', 'bakwas', 'kya bakwas'],
  };

  /* A negated feeling word says the opposite of what it looks like: "aaj bahut
     khushi nahi hai" is not a happy line. Hinglish puts the negation straight
     after the word and English puts "not" straight before it, so both sides are
     read — the same rule as _negated() in server/tts.py. */
  const NEGATIONS = new Set(['nahi', 'nahin', 'nah', 'nhi', 'mat', 'not', 'no',
    'never', "isn't", "aren't", "don't", 'dont', 'without']);
  const BEFORE_NEGATIONS = new Set(['not', 'no', 'never', "isn't", 'arent', "aren't"]);
  const WORD = /[a-z0-9']+/g;

  function negated(s, cue) {
    let at = s.indexOf(cue);
    if (at === -1) return true;
    while (at !== -1) {
      let before = (s.slice(Math.max(0, at - 14), at).match(WORD) || []);
      let after = (s.slice(at + cue.length, at + cue.length + 14).match(WORD) || []);
      if (at > 0 && /[a-z0-9]/i.test(s[at - 1]) && before.length) before = before.slice(0, -1);
      if (at + cue.length < s.length && /[a-z0-9]/i.test(s[at + cue.length]) && after.length) {
        after = after.slice(1);
      }
      const post = after.length && NEGATIONS.has(after[0]);
      const pre = before.length && BEFORE_NEGATIONS.has(before[before.length - 1]);
      if (!post && !pre) return false;
      at = s.indexOf(cue, at + 1);
    }
    return true;
  }

  const DEFAULTS_BY_PROVIDER = {
    server: { voiceId: '', model: '' },
    // the server's default (server/tts.py: `ELLA_ELEVEN_MODEL`,
    // eleven_multilingual_v2). The panel asked flash v2.5 instead, so the same
    // key and voice came back as two different voices — flat and quick on the
    // panel, warmer and better at Hinglish through the server.
    // every default here is the server's own (server/tts.py, the
    // `ELLA_*_VOICE` fallbacks). They had drifted apart — Sarah on the panel
    // and Rachel through the server, shimmer against nova, two different
    // Cartesia ids — so the same key and provider gave two different women
    // depending on which half spoke.
    elevenlabs: { voiceId: '21m00Tcm4TlvDq8ikWAM', model: 'eleven_multilingual_v2' },
    minimax: { voiceId: 'English_Graceful_Lady', model: 'speech-02-hd' },
    cartesia: { voiceId: '694f9389-aac1-45b6-b726-9d9369183238', model: 'sonic-2' },
    openai: { voiceId: 'nova', model: 'gpt-4o-mini-tts' },
    google: { voiceId: 'Kore', model: 'gemini-2.5-flash-preview-tts' },
    local: { voiceId: 'af_heart', model: 'kokoro' },
    browser: { voiceId: '', model: '' },
  };

  /* Each character's own Google AI Studio voice (Google's description of each):
     the server's `gemini_voice` per preset, so the panel's own key and the
     server's key say a character in the same voice. Night keeps Kore, the voice
     her user has heard; a voice picked by hand in settings still wins. */
  const CHARACTER_GOOGLE = { night: 'Kore', warm: 'Sulafat', studio: 'Erinome', playful: 'Zephyr' };

  const LABELS = {
    server: 'Server voice', elevenlabs: 'ElevenLabs', minimax: 'MiniMax', cartesia: 'Cartesia',
    openai: 'OpenAI TTS', google: 'Google AI Studio', local: 'Local TTS', browser: 'Browser speech',
  };

  /* Google AI Studio prebuilt voices (Gemini TTS). The API has no list
     endpoint, so this is the documented set; a name typed by hand is sent as is. */
  const GOOGLE_VOICES = [
    'Kore', 'Puck', 'Charon', 'Fenrir', 'Leda', 'Orus', 'Aoede', 'Callirrhoe',
    'Autonoe', 'Enceladus', 'Iapetus', 'Umbriel', 'Algieba', 'Despina', 'Erinome',
    'Algenib', 'Rasalgethi', 'Laomedeia', 'Achernar', 'Alnilam', 'Schedar',
    'Gacrux', 'Pulcherrima', 'Achird', 'Zubenelgenubi', 'Vindemiatrix',
    'Sadachbia', 'Sadaltager', 'Sulafat', 'Zephyr',
  ];

  /* ── settings ────────────────────────────────────────── */
  let settings = { ...DEFAULTS };

  function load() {
    try {
      const raw = localStorage.getItem(STORE_KEY);
      if (raw) settings = { ...DEFAULTS, ...JSON.parse(raw) };
    } catch (e) { /* private mode */ }
    if (!DEFAULTS_BY_PROVIDER[settings.provider]) settings.provider = 'browser';
    return settings;
  }

  function save(patch) {
    settings = { ...settings, ...(patch || {}) };
    api.settings = settings;
    try { localStorage.setItem(STORE_KEY, JSON.stringify(settings)); } catch (e) { /* ignore */ }
    if (api.onSettings) api.onSettings(settings);
    return settings;
  }

  /* ── text work ───────────────────────────────────────── */
  /* Code and markdown read aloud wrong. This turns what she is about to say
     into something a voice can actually carry: identifiers become words,
     symbols become language, markdown disappears. */
  const ACRONYMS = {
    api: 'A P I', cli: 'C L I', url: 'U R L', http: 'H T T P', https: 'H T T P S',
    json: 'json', sql: 'sequel', yaml: 'yaml', ssh: 'S S H', sdk: 'S D K',
    cpu: 'C P U', gpu: 'G P U', ram: 'ram', ui: 'U I', ux: 'U X', db: 'database',
    llm: 'L L M', tts: 'T T S', stt: 'speech to text', jwt: 'J W T', dns: 'D N S',
    ci: 'C I', cd: 'C D', aws: 'A W S', npm: 'N P M', os: 'O S', id: 'I D',
    uuid: 'U U I D', grep: 'grep', regex: 'regex', env: 'environment',
  };

  const EXT = 'js ts tsx jsx py json md css html sh yml yaml sql toml env lock txt png jpg svg';

  function spokenText(raw) {
    let s = String(raw == null ? '' : raw);

    // code fences and inline code: say the content, not the backticks
    s = s.replace(/```[\s\S]*?```/g, ' ');
    s = s.replace(/`([^`]+)`/g, '$1');
    s = s.replace(/\[([^\]]+)\]\([^)]*\)/g, '$1');
    s = s.replace(/\*\*([^*]+)\*\*/g, '$1');
    s = s.replace(/(^|\s)[*_]{1,2}([^*_]+)[*_]{1,2}(?=\s|$)/g, '$1$2');
    s = s.replace(/^#{1,6}\s+/gm, '');
    s = s.replace(/^\s*(?:[-*•]|\d+[.)])\s+/gm, '');
    // a markdown table read aloud is "pipe Naam pipe Kaam pipe": the separator
    // row goes silent and a data row becomes its cells (mirrors _TABLE_ROW)
    s = s.replace(/^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-*:?\s*$/gm, ' ');
    s = s.replace(/^\s*\|(.+)\|\s*$/gm, (m, cells) => cells.split('|').map((c) => c.trim()).filter(Boolean).join(', '));
    s = s.replace(/https?:\/\/\S+/gi, 'a link');
    s = s.replace(/~\/[\w./-]*/g, 'your project folder');
    s = s.replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}]/gu, ' ');
    // a tag is direction for the providers; a phone would say "sighs" out loud
    s = s.replace(/\[([^\[\]]{1,40})\]/g, (m, t) => (isKnownTag(t) ? ' ' : m));

    // file names: index.html -> index dot html
    s = s.replace(new RegExp(`\\b([\\w-]+)\\.(${EXT.split(' ').join('|')})\\b`, 'gi'), '$1 dot $2');
    // paths keep their separators out of the way — but a slash between two digits
    // is a date or a recipe amount, and reading it as "slash" here spent the
    // string before the date and fraction rules below could look at it, so
    // "15/12/2026" came out "fifteen slash twelve slash twenty twenty-six".
    s = s.replace(/\s\/\s/g, ' slash ');
    s = s.replace(/(\w)\/(\w)/g, (m, a, b) => (/\d/.test(a) && /\d/.test(b) ? m : `${a} slash ${b}`));

    // identifiers
    s = s.replace(/\(\)/g, '');
    s = s.replace(/([A-Za-z0-9])_+([A-Za-z0-9])/g, '$1 $2')
      .replace(/([A-Za-z0-9])_+([A-Za-z0-9])/g, '$1 $2')
      .replace(/([a-z])([A-Z])/g, '$1 $2');

    // known acronyms, and their plurals
    s = s.replace(/\b([A-Za-z]{2,6})s?\b/g, (m, w) => {
      const hit = ACRONYMS[w.toLowerCase()];
      if (!hit) return m;
      const plural = m.endsWith('s') && !w.endsWith('s');
      return plural ? `${hit}s` : hit;
    });

    // symbols
    // "&&" first: the single-ampersand rule matched one at a time and said
    // "and and" out loud (mirrors speakable() in server/tts.py).
    s = s.replace(/&&/g, ' and ')
      .replace(/\s*&\s*/g, ' and ')
      .replace(/\s*→\s*/g, ' to ')
      .replace(/\s*->\s*/g, ' to ')
      .replace(/\s*≥\s*/g, ' at least ')
      .replace(/\s*≤\s*/g, ' at most ')
      .replace(/\s*≈\s*/g, ' about ')
      .replace(/\s+×\s+/g, ' times ')
      .replace(/%+/g, '%')
      .replace(/(\d)\s*%/g, '$1 percent')
      // Money said as words: an engine reads "₹" and a trailing "$" as nothing
      // or as a stray symbol, so "₹500 bache hain" lost the unit. Same words as
      // speakable() in server/tts.py, in the same order (symbol, then the
      // written forms).
      .replace(/₹\s*(\d[\d,]*(?:\.\d+)?)/g, '$1 rupees')
      .replace(/€\s*(\d[\d,]*(?:\.\d+)?)/g, '$1 euros')
      .replace(/\$\s*(\d[\d,]*(?:\.\d+)?)/g, '$1 dollars')
      .replace(/(\d[\d,]*(?:\.\d+)?)\s*\$/g, '$1 dollars')
      .replace(/\b(?:Rs\.?|INR)\s*(\d[\d,]*(?:\.\d+)?)/gi, '$1 rupees')
      .replace(/\s*\+\s*/g, ' plus ')
      // A date and a clock time as this house writes them, a range of small
      // numbers, and doubled marks (mirrors speakable() in server/tts.py).
      .replace(/\b(\d{1,2})\/(\d{1,2})\/(\d{4})\b/g, (m, d, mo, y) => {
        const name = ['January','February','March','April','May','June','July',
          'August','September','October','November','December'][Number(mo) - 1];
        return name ? `${Number(d)} ${name} ${y}` : m;
      })
      .replace(/\b(\d{4})-(\d{1,2})-(\d{1,2})\b/g, (m, y, mo, d) => {
        const name = ['January','February','March','April','May','June','July',
          'August','September','October','November','December'][Number(mo) - 1];
        return name ? `${Number(d)} ${name} ${y}` : m;
      })
      // The dotted form ("05.12.2026"), the same three parts and a four-digit
      // year; a plain "5.12" stays a decimal.
      .replace(/\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b/g, (m, d, mo, y) => {
        const name = ['January','February','March','April','May','June','July',
          'August','September','October','November','December'][Number(mo) - 1];
        return name ? `${Number(d)} ${name} ${y}` : m;
      })
      .replace(/\b(\d{1,2})\.(\d{2})(?=\s*(?:baje|bje|am|pm)\b)/gi, '$1:$2 ')
      .replace(/\b(\d{1,3})[-–](\d{1,3})\b/g, '$1 se $2')
      // Grouping commas are formatting, not words: "1,00,000" and "1,000,000"
      // lose them, an ambiguous "12,30" keeps its comma (server `_ungroup`). The
      // panel had no such rule, so a locally spoken amount went to the engine as
      // digits with commas in the middle.
      .replace(/(?<![\d.])\d[\d,]*(?:\.\d+)?(?!\d)/g, (num) => {
        if (!num.includes(',')) return num;
        const whole = num.split('.')[0];
        const grouped = /^\d{1,3}(?:,\d{3})+$/.test(whole) || /^\d{1,2}(?:,\d{2})*,\d{3}$/.test(whole);
        return grouped ? num.replace(/,/g, '') : num;
      })
      .replace(/(?<=\d)\s*[x*×]\s*(?=\d)/g, ' times ')
      .replace(/(?<=\d)\s*=\s*(?=\d)/g, ' equals ')
      .replace(/([!?])\1+/g, '$1')
      // a run of dots is one pause, not a longer silence (mirrors speakable())
      .replace(/\s*(?:\.{2,}|…)\s*(?:(?:\.{2,}|…)\s*)*/g, '… ')
      // Indian digit grouping is not speech: "1,00,000" was read as commas.
      // Only a real grouping is joined (English 1,000,000, Indian 1,00,000);
      // an ambiguous "12,30" keeps its comma (mirrors speakable()).
      .replace(/(?<![\d.])\d[\d,]*(?:\.\d+)?(?![\d])/g, (num) => {
        if (!num.includes(',')) return num;
        const whole = num.split('.')[0];
        if (/^\d{1,3}(?:,\d{3})+$/.test(whole) || /^\d{1,2}(?:,\d{2})*,\d{3}$/.test(whole)) {
          return num.replace(/,/g, '');
        }
        return num;
      })
      // A unit against the number is a unit once it has a space: "3km", "4GB".
      .replace(/(\d)\s*(km|cm|mm|kg|mg|ml|GB|MB|KB|TB|mbps|ms|hrs?|mins?|secs?)\b/gi, '$1 $2')
      // A degree is a word, not a symbol: "25°C" was read "25 C". Both forms —
      // the sign and the written F/C — become words, as the server's rule does
      // for units (same lookbehind, so "25 C" typed by hand is untouched).
      .replace(/(\d)\s*°\s*C\b/gi, '$1 degrees celsius')
      .replace(/(\d)\s*°\s*F\b/gi, '$1 degrees fahrenheit')
      // A recipe amount ("1/2 cup chai") is read "one slash two". Only the
      // common fractions are words — "5/12" stays, because in this house that
      // is a date (day/month), not five twelfths. Same map as server/tts.py.
      .replace(/(?<![\d/.])(1\/2|1\/4|3\/4|1\/3|2\/3|1\/8|3\/8)(?![\d/.])/g, (m) => ({
        '1/2': 'half', '1/4': 'a quarter', '3/4': 'three quarters',
        '1/3': 'a third', '2/3': 'two thirds', '1/8': 'an eighth', '3/8': 'three eighths',
      }[m] || m))
      .replace(/\s+([,.;:!?…])/g, '$1')
      .replace(/\s{2,}/g, ' ')
      .trim();

    return s;
  }

  function splitSentences(text) {
    const clean = String(text).replace(/\s+/g, ' ').replace(/؟/g, '?').replace(/！/g, '!').trim();
    if (!clean) return [];
    /* A colon inside a word or a number is not a beat (12:30, https://): it is
       masked here and put back on every piece below. */
    const safe = clean.replace(/(\w):(?=[\w/])/g, '$1\u2236')
      /* A stop after a title is not the end of a sentence: "Mr. | Khan ne kiya"
         read the title alone and paused inside a name. Masked here, restored
         below, the same set as ABBREVIATIONS in server/tts.py. */
      .replace(/\b(Mr|Mrs|Ms|Dr|Er|Prof|Sr|Jr|St|Vs|Cf|etc|e\.g|i\.e|approx|No|Ltd|Pvt|Inc|Co|Fig|Vol|p)\./gi,
        (m) => m.replace(/\./g, '\u2024'))
      .replace(/\b([A-Z])\.(?=\s+[A-Z])/g, '$1\u2024')
      /* A dot inside a word is not a sentence end: "ella.ai pe file.txt kholo"
         was cut into "ella." | "ai pe file." | "txt kholo.", and "3.5 baje" into
         "3." | "5 baje." — the server (`src[i+1].isalnum()`) and the phone keep
         the word whole. Masked after the title list above, so "e.g." has no dot
         left to break on, and put back with it on every piece below. */
      .replace(/(\w)\.(?=\w)/g, '$1\u2024');
    // The same end marks the server splits on (CLAUSE_BREAK): a full-width
    // ？ ！ and the CJK 。 were missing, so a line a model wrote with them stayed
    // one long clause here while the server gave it its own breath.
    const sentences = safe.match(/[^.!?…۔।？！。]+[.!?…۔।？！。]+["')\]]*|[^.!?…۔।？！。]+$/g) || [clean];
    /* The same marks the server (clauses) and the HUD (CLAUSE_PARTS) split on: a
       semicolon, a dash and a colon each open a beat. They were absent here, so
       "Teen cheezein: pehla; doosra — teesra" was shaped as one long breath on
       this path while the other two split it. */
    const parts = [];
    for (const s of sentences) for (const q of s.split(/(?<=[;；—–:])\s+/)) if (q.trim()) parts.push(q.trim());
    const out = [];
    let buf = '';
    for (const p of parts) {
      const s = p.trim().replace(/\u2236/g, ":").replace(/\u2024/g, ".");
      if (!s) continue;
      /* The merge below is for a comma inside one sentence; it must not re-join
         an announced list, where the beat is what makes the list audible. */
      const beat = /[;；—–:：]["'”’)\]]*$/.test(s) || /[;；—–:：]["'”’)\]]*$/.test(buf);
      /* A finished sentence is its own breath: `clauses()` on the server never
         joins two, and gluing them here flattened "Aaj mausam acha hai. Chai
         piyenge?" into one clause with no pause, while the server and the phone
         gave it two. */
      const closed = /[.!?…۔।？！。]["'”’)\]]*$/.test(buf);
      if (buf && !beat && !closed && (buf + ' ' + s).length < 60) { buf += ' ' + s; continue; }
      if (buf) out.push(buf);
      buf = s;
    }
    if (buf) out.push(buf);
    // hard cap for very long sentences so speech starts sooner. 220 is the
    // server's `clauses(limit=220)`: at 240 the panel kept a 230-character
    // sentence whole while the server cut it at a space, so the same line had one
    // breath here and two there.
    const capped = [];
    for (const s of out) {
      if (s.length <= 220) { capped.push(s); continue; }
      const clauses = s.match(/[^,;:—]+[,;:—]?/g) || [s];
      let chunk = '';
      for (const cl of clauses) {
        if ((chunk + cl).length > 200 && chunk) { capped.push(chunk.trim()); chunk = ''; }
        chunk += cl;
      }
      if (chunk.trim()) capped.push(chunk.trim());
    }
    // A long sentence with no punctuation to break on stayed whole here (410
    // chars) while the server cut it at a space at 220. Same cut here.
    const cappedAtWords = [];
    for (const c of capped) {
      let rest = c;
      while (rest.length > 220) {
        const cut = rest.indexOf(' ', 219);
        if (cut < 0) break;
        cappedAtWords.push(rest.slice(0, cut).trim());
        rest = rest.slice(cut + 1);
      }
      if (rest.trim()) cappedAtWords.push(rest.trim());
    }
    return cappedAtWords.filter(Boolean);
  }

  function hits(s, cue) {
    if (cue.length > 5 || !/^[a-z']+$/.test(cue)) return s.includes(cue);
    const esc = cue.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    return new RegExp('(^|[^a-z])' + esc + "s?([^a-z]|$)").test(s);
  }

  /* How long a feeling holds the gap before the next clause. A tired or sad line
     hangs where an excited one runs on; a neutral line keeps the mark's own
     length. Mirrors FEELING_PAUSE in web/src/voice.ts. */
  const PAUSE_FEELING = {
    tired: 1.3, sad: 1.25, apologetic: 1.2, seductive: 1.15, caring: 1.1,
    warm: 1.05, happy: 1, focused: 0.95, playful: 0.95, annoyed: 0.92,
    excited: 0.88, urgent: 0.85,
  };

  /* A word that means the feeling by itself reaches the floor alone: "sorry" is
     never small talk, so a bare "Sorry!" was read flat on the panel while the
     server said it as an apology (`SELF_SUFFICIENT` in server/tts.py). */
  const SELF_SUFFICIENT = new Set(['apologetic']);

  /* A mark is the feeling itself: "I love you ❤️" was said flat on the panel
     because cleaning strips emoji before this runs, so the overall feeling is
     read from the raw line (`detectEmotion(raw)` in speak). One mark counts
     two, the floor on its own. Mirrors EMOJI_WORDS in server/tts.py and
     web/src/voice.ts. */
  const EMOJI_WORDS = {
    seductive: ['❤', '💕', '💖', '💘', '💋', '😍'],
    caring: ['🤗', '🫂'],
    playful: ['😂', '🤣', '😜', '😝'],
    happy: ['😊', '😄', '😁'],
    excited: ['🎉', '🤩', '🔥'],
    sad: ['😢', '😞', '😔', '💔', '🥺'],
    annoyed: ['😡', '😠', '🤬'],
    tired: ['😴', '🥱', '😪'],
  };

  /* How much one cue is worth, the server's rule (`infer_emotion`): a longer cue
     carries more, up to four, and a cue said twice insists — "bas bas" is not
     one "bas". The panel counted every cue once at 1 or 2, so a repeated or long
     cue stayed under the two-point floor here while the server heard the
     feeling. */
  function cueWeight(s, cue) {
    const said = s.split(cue).length - 1;
    const weight = cue.length <= 5 ? 1 : Math.min(4, 1 + Math.floor(cue.length / 6));
    return weight * Math.max(1, said);
  }

  function detectEmotion(text) {
    const s = String(text).toLowerCase();
    const marks = {};
    for (const [emo, list] of Object.entries(EMOJI_WORDS)) {
      let n = 0;
      for (const mark of list) n += s.split(mark).length - 1;
      if (n) marks[emo] = 2 * n;
    }
    let best = null, bestScore = 0;
    for (const [emo, words] of Object.entries(EMOTION_WORDS)) {
      let score = marks[emo] || 0;
      for (const w of words) {
        if (!hits(s, w)) continue;
        score += negated(s, w) ? 0 : cueWeight(s, w);
      }
      if (score > bestScore) { bestScore = score; best = emo; }
    }
    return bestScore >= 2 || (bestScore >= 1 && SELF_SUFFICIENT.has(best)) ? best : null;
  }

  function hash(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return (h >>> 0).toString(36);
  }

  /* Deterministic micro-variation, -0.5..0.5 from a string. A replayed line
     must breathe the same way twice: random jitter would make the cache lie,
     because the audio you hear the second time is the first take. */
  /* A clause never lands on exactly the same note twice: the same drift the
     server applies (clause_drift) — under a quarter tone, so a question still
     sits above a closing line, with a small rise and fall clause to clause.
     Without it two identical sentences are said at one pitch, which is the
     read-not-said tell. */
  function clauseDrift(text, index) {
    let h = 0;
    /* Counted in code points, the server's `for ch in text[:120]`: a clause with
       a mark in it ("Theek hai yaar 😊") was one surrogate pair here and one
       character there, so the drift that keeps her off one flat note came out
       -0.2217 on the panel against -0.1419 on the server for the same line. */
    const s = Array.from(String(text || '')).slice(0, 120);
    for (let i = 0; i < s.length; i++) h = (h * 31 + s[i].codePointAt(0)) % 997;
    return (h / 997 - 0.5) * 0.36 + (index % 2 ? 0.05 : -0.05);
  }

  function wobble(text, salt) {
    const h = hash(`${salt || ''}|${text || ''}`);
    let n = 0;
    for (let i = 0; i < h.length; i++) n = (n * 36 + parseInt(h[i], 36)) % 10007;
    return n / 10007 - 0.5;
  }

  /* Emotional energy is not flat across a reply. She opens slightly gathered,
     leans in through the first beat, then settles as the thought closes. A
     constant level is the single biggest "this is read, not said" tell. */
  function intensityArc(index, total) {
    const n = Math.max(1, total | 0);
    if (n === 1) return 0.98;
    const x = clamp(index / (n - 1), 0, 1);
    const peak = 0.3;
    if (x <= peak) return 0.94 + 0.12 * (x / peak);
    return 1.06 - 0.2 * ((x - peak) / (1 - peak));
  }

  /* How long a human leaves before the next clause: a full stop ends a
     thought, a comma is a breath, a trailing ellipsis is her still deciding. */
  const OPENER = /^(so|now|anyway|alright|okay|well|but|then|and then|listen|look|first|honestly)\b/i;
  /* The sentence marks of the scripts she answers in: Urdu ۔, Devanagari ।,
     Arabic/Gurmukhi question marks ؟ ？ and their commas ، ؛. The splitters
     already treat these as clause ends, so the pause and the lift must too —
     otherwise an Urdu reply runs together at the shortest gap in the list. */
  const QUESTION_END = /[?؟？]$/;
  const THOUGHT_END = /[.!۔।！。]$/;
  const SOFT_END = /[,;،؛]$/;
  function pauseAfter(clause, next, overall) {
    const s = String(clause || '').trim().replace(/[)\]"'\u2019\u201d]+$/, '');
    let ms;
    if (/…$|\.\.\.$/.test(s)) ms = 230;
    else if (THOUGHT_END.test(s)) ms = 175;
    else if (QUESTION_END.test(s)) ms = 150;
    /* A colon or a dash is a lead-in: she holds it longer than a comma, because
       what follows is being announced. It used to sit at comma length. */
    else if (/[:：—–]$/.test(s)) ms = 240;
    else if (/-$/.test(s)) ms = 120;
    else if (SOFT_END.test(s)) ms = 65;
    else ms = 55;
    if (OPENER.test(String(next || '').trim())) ms += 40;
    /* The feeling holds or shortens the gap: a tired or sad line hangs, an
       excited one runs on. The clause's own first, then the reply's — the
       phone's `detectEmotion(clause) || overall` — so a clause with no cue of
       its own still hangs inside a tired reply instead of snapping on. */
    ms *= PAUSE_FEELING[detectEmotion(clause) || overall || ''] || 1;
    return clamp(Math.round(ms), 40, 420);
  }

  /* Turn one clause into provider-ready prosody. */
  /* Pitch is not one number per mood. A person's pitch drifts clause to clause,
     lifts at a question and settles at the end of a thought. Deterministic on
     purpose: the same line must sound the same twice, or a replayed sentence
     wobbles. */
  /* A question lifts, but not by the same amount in every feeling: a tired or sad
     question rises barely at all, an excited one nearly sings. The same numbers
     as clause_delivery() in server/tts.py, so both paths bend the same way. */
  const SOFT_FEELINGS = new Set(['seductive', 'caring', 'sad', 'apologetic', 'tired']);
  const PUSHED_FEELINGS = new Set(['excited', 'happy', 'playful', 'urgent', 'annoyed', 'angry']);
  /* A clipped feeling is pushed but does not climb: irritation is flat and close,
     so its question lifts a third of a plain one (server CLIPPED_EMOTIONS). */
  const CLIPPED_FEELINGS = new Set(['annoyed', 'angry']);

  function askScale(emo) {
    // The server's own ask numbers divided out (clause_delivery: 0.5 clipped,
    // 0.85 soft, 1.45 pushed, 1.2 plain), because the contour below is
    // multiplied by them on the way out and `clausePitchOffset` already carries
    // the mark. Divided exactly: rounded to two decimals (0.42 / 0.71 / 1.21)
    // the product landed 0.002 to 0.005 semitones above the server's number, so
    // a sad question sat a shade high against the same line through the server.
    const ask = CLIPPED_FEELINGS.has(emo) ? 0.5
      : SOFT_FEELINGS.has(emo) ? 0.85
        : PUSHED_FEELINGS.has(emo) ? 1.45 : 1.2;
    return ask / CLAUSE_PITCH.question;
  }

  /* How far a clause's own ending moves the pitch, in semitones — the same
     numbers the phone uses (`askLift` etc. in web/src/voice.ts) and the same
     unit the server's `Delivery.pitch` is read in. These were fractions of a
     semitone (0.06 for a question), so the lift was inaudible on the server
     path: a question rose 0.06 st there where the phone rises 1.2. */
  const CLAUSE_PITCH = { question: 1.2, exclaim: 0.9, lead: 0.4, stop: -0.8 };

  function clausePitchOffset(text, index, isLast, emo) {
    const s = String(text || '');
    // An exclamation lifts too, a little under a question: `!` read as a full
    // stop was the flattest line in a reply.
    // A question lifts, but not by the same amount whatever she is feeling:
    // the server's rule (clause_delivery: `ask`) — the panel used a flat 1.2,
    // so a tired question rose as high as an excited one here and nowhere else.
    if (/[?？؟]["'”’)]*$/.test(s)) return CLAUSE_PITCH.question * askScale(emo);
    // An exclamation lifts too, a little under a question: `!` read as a full
    // stop was the flattest line in a reply.
    if (/[!！]["'”’)]*$/.test(s)) return CLAUSE_PITCH.exclaim;

    // A colon announces what follows and rises into it, just under an exclamation.
    if (/[:：]["'”’)\]]*$/.test(s)) return CLAUSE_PITCH.lead;
    // A clipped feeling does not settle either: an irritated last line drops
    // away like a sighed one otherwise, which reads as hurt rather than annoyed.
    // The server's rule (clause_delivery: `settle`).
    if (/[.!۔।。]["'"”’)]*$/.test(s) && isLast) {
      return CLIPPED_FEELINGS.has(emo) ? 0 : CLAUSE_PITCH.stop;
    }
    // A plain clause carries no mark of its own: the note it lands on comes
    // from `clauseDrift`, added once by shape(). This branch used to return a
    // drift of its own (0.4, ±0.08, counted in UTF-16 units), so every plain
    // clause on the panel carried two drifts — "main aa raha hoon" bent 0.364
    // semitones against the server's and the phone's 0.161. The server's `lift`
    // is 0 here and the phone's `contour` returns 0.
    return 0;
  }

  /* The two moves a person makes on a single clause: a comma where they would
     draw breath in a long run-on, and a trailing softener on a very short line,
     which reads as warm rather than clipped. The phone runs the same function
     (humanised() in web/src/voice.ts): it used to send every clause exactly as
     written, so a 90-character sentence went out as one held breath there. */
  function humanised(text) {
    let s = String(text || '');
    if (s.length > 70 && !/[,;:—]/.test(s)) {
      const mid = s.indexOf(' ', Math.floor(s.length * 0.55));
      if (mid > 24) s = `${s.slice(0, mid)},${s.slice(mid)}`;
    }
    if (s.length < 26 && !/[.!?…۔।؟！]$/.test(s)) s += '…';
    return s;
  }

  function shape(clause, emo, cfg, index, isLast, total) {
    const profile = EMOTIONS[emo] || EMOTIONS.warm;
    const intensity = cfg.intensity;
    const human = cfg.humanise;

    // emotional arc: lean in through the first beat, settle by the end
    const arc = human ? intensityArc(index || 0, total || 1) : 1;
    // An excited line does not settle: `!` keeps its lift and its pace even when
    // it closes the reply.
    const exclaim = /[!！]["'”’)\]]*$/.test(String(clause || '').trim());
    // The same three marks the server quickens or holds (clause_delivery): a
    // question leans forward, an exclamation runs, a colon settles into what it
    // announces. Only the exclamation was here, so the panel's questions and
    // lead-ins sat at a different pace than the server's and the HUD's.
    const question = /[?？؟]["'”’)\]]*$/.test(String(clause || '').trim());
    const lead = /[:：]["'”’)\]]*$/.test(String(clause || '').trim())
      || /[—–]["'”’)\]]*$/.test(String(clause || '').trim());
    // sentence-final decay: the last clause of a thought softens. A question or a
    // colon lead-in closes a reply but is not a finished thought, so it keeps its
    // pace — the server (clause_delivery) and the HUD (spokenClauses) let those
    // two win over `last`, and only the panel slowed a closing "Samajh rahe ho?".
    // A closing line slows to 0.9: the server's `shape` and the phone's `rate`
    // both settle by a tenth. The panel used 0.96 and gave only a soft trailing
    // drop, so the same closing line ended noticeably quicker here than there.
    /* Both steps travel only as far as the arc has: the server's
       `1 + (shape - 1) * arc` and the phone's `1 + (rate - 1) * arc` scale the
       mark, and applied flat here a closing line ran 0.9 against their 0.914 at
       the end of a four-clause reply, and a question 1.03 against 1.0258. The
       distance from 1 is what the arc scales; a plain clause stays at 1. */
    const decay = human && isLast && !exclaim && !question && !lead
      ? 1 + (0.9 - 1) * arc : 1;
    const jitter = human ? 1 + wobble(clause, 'pace') * 0.03 : 1;
    const bend = !human ? 1 : 1 + ((exclaim ? 1.05 : question ? 1.03 : lead ? 0.98 : 1) - 1) * arc;
    /* A short line runs: the phone's `short ? 0.97 : 1` and the server's
       `(0.97 if short else 1.0)` both quicken a clause under 26 characters, so
       "Haan." and "Chalo." were the one place the panel alone stayed slow. The
       length is the phone's measure, the clause without its closing quotes. */
    const shortLine = String(clause || '').trim().replace(/[)\]"'”’»]+$/, '').length < 26;
    const pace = clamp((cfg.pace || 1) * (profile.pace || 1) * decay * jitter * bend
      * (shortLine ? 0.97 : 1), 0.6, 1.4);
    const base = (cfg.pitch || 0) * 0.5 + (profile.pitch || 0);
    const contour = human ? clausePitchOffset(clause, index, isLast, emo) : 0;
    // The character's and feeling's own pitch is a fraction; the contour is
    // semitones. The sum is what the server reads as `Delivery.pitch` and what
    // MiniMax takes whole, so the bound is the server's (-6..6), not -1..1.
    const drift = human ? clauseDrift(clause, index) : 0;
    /* A trailing thought is a "…" she wrote: the server lifts the note 0.4 for
       it (`trailing` in clause_delivery) and the clients never did, so "theek
       hai…" sat 0.4 semitones lower on the panel and the phone. The breath is
       read from what is spoken below, the softener's "…" included, as both
       clients already did. */
    const written = String(clause || '').trim().replace(/[)\]"'”’»]+$/, '');
    const writtenTrailing = /(\u2026|\.\.\.)$/.test(written);
    // The arc scales the clause's marks (the lift, the settle), never the
    // feeling's own height: the server does the same (`pitch = d.pitch +
    // lift * arc`). Multiplying the whole sum shrank a feeling by 0.86 on a
    // closing line and swelled it by 1.06 on the first, which the server voice
    // never did — the same mood sat at two heights depending where it fell.
    const pitch = clamp(base + contour * arc + drift + (writtenTrailing ? 0.4 : 0), -6, 6);
    // How close to the microphone this clause is said — the server's rule
    // (clause_delivery: `breath`): the last line leans in, a trailing thought
    // and a soft feeling draw close, an excited or clipped one pulls back.

    let spoken = clause;

    if (human) spoken = humanised(spoken);

    const trailingBreath = /(\u2026|\.\.\.)$/.test(spoken) ? 0.30 : 0;
    const pullback = CLIPPED_FEELINGS.has(emo) ? -0.05
      : (exclaim || PUSHED_FEELINGS.has(emo)) ? -0.20 : 0;
    /* The short line's lean is measured on the clause as written, like the pace
       above: the phone's `said.length < 26` and the server's `len(tail) < 26`.
       Reading `spoken` here counted the "…" humanised() appends, so a 25-letter
       line came out at 26 and lost the +0.10 the other two gave it — the one
       length the two measures disagree on. */
    const breath = clamp(((cfg.breath || 0) * 0.6 + (profile.breath || 0) * 0.6) * arc
      * (isLast ? 1.12 : 1) + trailingBreath
      + (SOFT_FEELINGS.has(emo) ? 0.20 : 0) + pullback
      + (shortLine && !exclaim ? 0.10 : 0)
      + (isLast ? 0.12 : 0), 0, 1);

    // `emotion` is the feeling this clause is said with: elevenSettings() and the
    // API body both read `shaped.emotion`, and without it every feeling table
    // (stability, style, volume) missed and the panel sent an empty emotion.
    return { text: spoken, pace, pitch, drift, breath, emotion: emo, profile, intensity };
  }

  function providerText(shaped, provider, cfg) {
    const tags = (shaped.profile.tags || []).filter(isKnownTag);
    const wantTags = (provider === 'elevenlabs' && /v[34]/i.test(model())) ||
      (provider === 'minimax' && /^speech-2\.8/i.test(model() || ''));
    if (!wantTags || !cfg.humanise || !tags.length) return shaped.text;

    const tag = tags[Math.floor((wobble(shaped.text, 'tag') + 0.5) * tags.length)] || '';
    const mid = shaped.text.length > 60 && wobble(shaped.text, 'breath') < -0.1 ? ' [exhales]' : '';
    return `${tag} ${shaped.text}${mid}`;
  }

  /* ElevenLabs' latency dial trades quality for time, and 3 is its roughest
     setting. The panel forced it on every model, including its default
     `eleven_multilingual_v2` — the same model the server asks for without it, so
     the same key and voice came back cleaner through the server than from the
     panel. Flash and turbo models are fast by design and keep it; the rest are
     asked plainly, as server/tts.py does. */
  function latencyParam(m) {
    return /^eleven_(flash|turbo)/.test(String(m || '')) ? '&optimize_streaming_latency=3' : '';
  }

  function model() {
    return settings.model || DEFAULTS_BY_PROVIDER[settings.provider].model || '';
  }

  function voiceId() {
    return settings.voiceId || DEFAULTS_BY_PROVIDER[settings.provider].voiceId || '';
  }

  function googleVoice(cfg) {
    return settings.voiceId || CHARACTER_GOOGLE[cfg.character] || 'Kore';
  }

  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

  /* ── audio graph ─────────────────────────────────────── */
  /* source → level (per emotion) → master (fades) → compressor → analyser → out.
     The compressor is what stops a loud syllable from clipping and makes a
     laptop speaker sound produced instead of raw. */
  let ctx = null, master = null, level = null, analyser = null, ampData = null, freqData = null;
  let ampRaf = 0;
  let sources = [];
  let speakToken = 0;
  let speaking = false;

  const EMOTION_GAIN = {
    seductive: 0.72, caring: 0.82, apologetic: 0.8, warm: 1,
    playful: 1, focused: 1, excited: 1.05, urgent: 1.08,
    tired: 0.78, annoyed: 1.02,
    // sad and happy had no row, so a sad line played as loud as a happy one
    // while every other table already gave it its own quieter, lower treatment.
    sad: 0.8, happy: 1.02,
  };

  function emotionGain(emotion) {
    return EMOTION_GAIN[emotion] == null ? 1 : EMOTION_GAIN[emotion];
  }

  function ensureAudio() {
    if (!ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      ctx = new AC();
      level = ctx.createGain();
      level.gain.value = 1;
      master = ctx.createGain();
      master.gain.value = 1;
      const comp = ctx.createDynamicsCompressor();
      comp.threshold.value = -18;
      comp.knee.value = 12;
      comp.ratio.value = 3;
      comp.attack.value = 0.006;
      comp.release.value = 0.18;
      /* The same "close mic" weight the phone has (web/src/voice.ts): a gentle
         low shelf before the compressor. Without it the panel said the same
         line thinner than the phone did — one voice, two timbres. */
      const warm = ctx.createBiquadFilter();
      warm.type = 'lowshelf';
      warm.frequency.value = 220;
      warm.gain.value = 2.5;
      analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      analyser.smoothingTimeConstant = 0.65;
      ampData = new Uint8Array(analyser.fftSize);
      freqData = new Uint8Array(analyser.frequencyBinCount);
      level.connect(warm);
      warm.connect(master);
      master.connect(comp);
      comp.connect(analyser);
      analyser.connect(ctx.destination);
    }
    if (ctx.state === 'suspended') ctx.resume().catch(() => {});
    return ctx;
  }

  function setLevel(emotion) {
    if (!ctx || !level) return;
    const t = ctx.currentTime;
    level.gain.cancelScheduledValues(t);
    level.gain.setValueAtTime(level.gain.value, t);
    level.gain.linearRampToValueAtTime(emotionGain(emotion), t + 0.12);
  }

  /* Each clause sits at its own loudness: a thought that trails off is quieter
     than the clause that opens it, and a question leans in. Deterministic, so a
     replayed line keeps the same shape. */
  function clauseGain(text, index, isLast) {
    const s = String(text || '');
    // An exclamation is louder than the line around it, and it does not fade
    // out the way a closing statement does.
    const exclaim = /[!！]["'”’)\]]*$/.test(s);
    let g = 1;
    if (index > 0) g -= 0.04;
    if (/\?["'”’)]*$/.test(s)) g += 0.06;
    if (exclaim) g += 0.05;
    if (isLast && !exclaim) g -= 0.1;
    if (s.length < 18) g -= 0.03;
    return clamp(g, 0.78, 1.08);
  }

  function setClauseLevel(emotion, gain) {
    if (!ctx || !level) return;
    const t = ctx.currentTime;
    level.gain.cancelScheduledValues(t);
    level.gain.setValueAtTime(level.gain.value, t);
    level.gain.linearRampToValueAtTime(emotionGain(emotion) * gain, t + 0.09);
  }

  /* A person does not cut off mid-word; she lifts off it. */
  function fadeOutAndStop() {
    if (!ctx || !master) {
      sources.forEach((s) => { try { s.stop(); } catch (e) { /* ignore */ } });
      sources = [];
      return;
    }
    const t = ctx.currentTime;
    master.gain.cancelScheduledValues(t);
    master.gain.setValueAtTime(Math.max(0.0001, master.gain.value), t);
    master.gain.linearRampToValueAtTime(0.0001, t + 0.06);
    const dying = sources.slice();
    sources = [];
    setTimeout(() => {
      dying.forEach((s) => { try { s.stop(); } catch (e) { /* ignore */ } });
      if (!master || !ctx) return;
      const t2 = ctx.currentTime;
      master.gain.cancelScheduledValues(t2);
      master.gain.setValueAtTime(0, t2);
      master.gain.linearRampToValueAtTime(1, t2 + 0.05);
    }, 95);
  }

  function startMeter() {
    stopMeter();
    const tick = () => {
      if (!analyser) return;
      analyser.getByteTimeDomainData(ampData);
      analyser.getByteFrequencyData(freqData);
      api.bins = freqData;
      let sum = 0;
      for (let i = 0; i < ampData.length; i++) {
        const v = (ampData[i] - 128) / 128;
        sum += v * v;
      }
      const rms = Math.sqrt(sum / ampData.length);
      api.amp = clamp(rms * 3.4, 0, 1);
      if (ELLA.widgets) ELLA.widgets.setAmp(api.amp);
      drawVu();
      if (api.onAmp) api.onAmp(api.amp);
      ampRaf = requestAnimationFrame(tick);
    };
    ampRaf = requestAnimationFrame(tick);
  }

  function stopMeter() {
    if (ampRaf) cancelAnimationFrame(ampRaf);
    ampRaf = 0;
    api.amp = 0;
    if (ELLA.widgets) ELLA.widgets.setAmp(0);
    drawVu();
  }

  /* Room tone: a quiet low-passed noise floor under her voice. It is what makes
     a close mic feel close instead of sterile. Off unless asked for. */
  let bedNode = null, bedGain = null;

  function setBed(level) {
    if (!ctx) return;
    if (!bedNode) {
      if (!(level > 0)) return;
      const len = Math.floor(ctx.sampleRate * 2);
      const buf = ctx.createBuffer(1, len, ctx.sampleRate);
      const data = buf.getChannelData(0);
      let last = 0;
      for (let i = 0; i < len; i++) {
        last = (last + 0.02 * (Math.random() * 2 - 1)) / 1.02;
        data[i] = last * 3.2;
      }
      bedNode = ctx.createBufferSource();
      bedNode.buffer = buf;
      bedNode.loop = true;
      const lp = ctx.createBiquadFilter();
      lp.type = 'lowpass';
      lp.frequency.value = 620;
      bedGain = ctx.createGain();
      bedGain.gain.value = 0;
      bedNode.connect(lp);
      lp.connect(bedGain);
      bedGain.connect(master);
      bedNode.start();
    }
    const target = Math.max(0, Math.min(0.05, level || 0));
    bedGain.gain.cancelScheduledValues(ctx.currentTime);
    bedGain.gain.linearRampToValueAtTime(target, ctx.currentTime + 0.3);
  }

  // simulated envelope for the browser voice, which exposes no analyser
  // Browser TTS exposes no analyser, so the core would sit dead while she talks.
  // A formant-shaped synthetic spectrum keeps the same visual contract.
  let fakeBins = null;

  function fakeMeter(activeToken) {
    stopMeter();
    let t = 0;
    if (!fakeBins) fakeBins = new Uint8Array(64);
    const tick = () => {
      if (activeToken !== speakToken) return;
      t += 0.16;
      const v = (Math.sin(t) * 0.5 + 0.5) * (0.35 + Math.random() * 0.45);
      api.amp = clamp(v, 0, 1);
      for (let i = 0; i < fakeBins.length; i++) {
        const f = i / fakeBins.length;
        const env = Math.exp(-Math.pow((f - 0.16 - 0.07 * Math.sin(t * 0.7)) / 0.09, 2))
          + 0.65 * Math.exp(-Math.pow((f - 0.42 - 0.10 * Math.sin(t * 0.43)) / 0.13, 2))
          + 0.18 * Math.exp(-Math.pow((f - 0.72) / 0.20, 2));
        fakeBins[i] = clamp(env * v * 210, 0, 255);
      }
      api.bins = fakeBins;
      if (ELLA.widgets) ELLA.widgets.setAmp(api.amp);
      drawVu();
      if (api.onAmp) api.onAmp(api.amp);
      ampRaf = requestAnimationFrame(tick);
    };
    ampRaf = requestAnimationFrame(tick);
  }

  let vuBars = [];
  function buildVu() {
    const el = document.getElementById('vu');
    if (!el || el.children.length) return;
    for (let i = 0; i < 18; i++) {
      const bar = document.createElement('i');
      el.appendChild(bar);
      vuBars.push(bar);
    }
  }

  function drawVu() {
    if (!vuBars.length) return;
    const amp = api.amp;
    const t = performance.now() / 240;
    vuBars.forEach((bar, i) => {
      const shape = 0.4 + 0.6 * Math.abs(Math.sin(i * 0.55 + t));
      const h = 3 + amp * 23 * shape;
      bar.style.height = `${h.toFixed(1)}px`;
    });
  }

  /* An inhale, synthesised once: dark filtered noise with a soft attack and
     release. Cheap, offline, and the single biggest "this is a person" cue
     after the mouth. */
  let breathBuffer = null;
  function playBreath(amount, token) {
    if (!ctx || !level || token !== speakToken) return;
    if (!breathBuffer) {
      const len = Math.max(1, Math.floor(ctx.sampleRate * 0.24));
      breathBuffer = ctx.createBuffer(1, len, ctx.sampleRate);
      const d = breathBuffer.getChannelData(0);
      let lp = 0;
      for (let i = 0; i < len; i++) {
        const n = Math.random() * 2 - 1;
        lp = 0.94 * lp + 0.06 * n;
        const t = i / len;
        d[i] = lp * Math.sin(Math.PI * Math.min(1, t * 1.1)) ** 2 * 3.4;
      }
    }
    const src = ctx.createBufferSource();
    src.buffer = breathBuffer;
    const g = ctx.createGain();
    g.gain.value = 0.04 + clamp(amount, 0, 1) * 0.06;
    src.connect(g);
    g.connect(level);
    try { src.start(); } catch (e) { /* ignore */ }
  }

  async function playBuffer(buffer, token) {
    if (!ctx || token !== speakToken) return;
    return new Promise((resolve) => {
      const src = ctx.createBufferSource();
      src.buffer = buffer;
      src.connect(level);
      sources.push(src);
      src.onended = () => {
        sources = sources.filter((s) => s !== src);
        resolve();
      };
      try { src.start(); } catch (e) { resolve(); }
    });
  }

  /* A mood that follows the clock, because how she should sound at 2am is not
     how she should sound at 10am. The bands and the hour names are the server's
     (`style_for()` in server/persona.py: 5-9 dawn, 9-17 day, 17-22 evening, else
     night) and the phone's `HOUR_CHARACTER`; the panel used to cut the day
     differently, so 7am was Warm here and Studio everywhere else, and 7pm Playful
     here against Warm there. */
  const HOUR_CHARACTER = {
    dawn: 'studio', day: 'studio', evening: 'warm', night: 'night',
  };

  function characterForHour(hour) {
    const h = Number.isFinite(hour) ? ((hour % 24) + 24) % 24 : 12;
    const name = h >= 5 && h < 9 ? 'dawn'
      : h >= 9 && h < 17 ? 'day'
      : h >= 17 && h < 22 ? 'evening'
      : 'night';
    return HOUR_CHARACTER[name];
  }

  function applyCharacter(name) {
    const c = CHARACTERS[name];
    if (!c) return settings;
    return save({
      character: name,
      emotion: c.emotion,
      intensity: c.intensity,
      breath: c.breath,
      pace: c.pace,
      pitch: c.pitch,
    });
  }

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  /* ── provider requests ───────────────────────────────── */
  const abortables = new Set();

  async function request(url, opts, timeoutMs) {
    const ctrl = new AbortController();
    abortables.add(ctrl);
    const timer = setTimeout(() => ctrl.abort(), timeoutMs || 25000);
    try {
      const res = await fetch(url, { ...opts, signal: ctrl.signal });
      if (!res.ok) {
        let detail = '';
        try { detail = (await res.text()).slice(0, 220); } catch (e) { /* ignore */ }
        throw new Error(`${res.status} ${detail || res.statusText}`);
      }
      return res;
    } finally {
      clearTimeout(timer);
      abortables.delete(ctrl);
    }
  }

  function proxyRequest(payload) {
    return request(settings.proxy, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    });
  }

  async function fetchAudio(provider, text, shaped, cfg) {
    const t0 = performance.now();
    try {
      const buf = await fetchAudioRaw(provider, text, shaped, cfg);
      const T = window.ELLA && window.ELLA.telemetry;
      if (T) T.record({ kind: 'tts', provider, ms: Math.round(performance.now() - t0), chars: String(shaped && shaped.text || text || '').length, ok: true });
      return buf;
    } catch (err) {
      const T = window.ELLA && window.ELLA.telemetry;
      if (T) T.record({ kind: 'tts', provider, ms: Math.round(performance.now() - t0), chars: String(shaped && shaped.text || text || '').length, ok: false, error: err });
      throw err;
    }
  }

  async function fetchAudioRaw(provider, text, shaped, cfg) {
    const key = (cfg.keys && cfg.keys[provider]) || '';
    const proxy = settings.proxy;

    if (provider === 'server') {
      const A = window.ELLA && window.ELLA.api;
      if (!A) throw new Error('server voice: api client missing');
      // the clause's own emotion and shaping, not the reply's opening mood —
      // otherwise a question and the closing line are said identically.
      // The second argument is the server's preset name, so it must be the
      // character's key (night/warm/studio/playful): the feeling is not one of
      // them, and 'seductive' or 'focused' fell through to the default preset,
      // so a chosen Night or Studio was heard as Warm on this path while the
      // panel shaped that character's delivery. The feeling travels in
      // `emotion` below, where the server reads it.
      // The clause's own pace, not the character's whole speed: the server folds
      // a delivery pace into the preset's own (`_apply`: speed = p.speed × pace),
      // and the preset already carries the character's 0.92/0.97/1.00/1.06. Sending
      // the full product slowed a slow character twice — Night went out at 0.83
      // where the panel says 0.90 — and quickened Playful twice. The phone sends
      // its clause rate alone for the same reason.
      // The marks stay in: `/api/tts` speaks one clause and never runs
      // `clause_delivery` (only `synthesize_stream` does), so a closing line's
      // 0.96 and a question's 1.03 are applied here or nowhere.
      const clausePace = clamp(shaped.pace / (cfg.pace || 1), 0.6, 1.4);
      const out = await A.tts(shaped.text, cfg.character || 'night', {
        pace: clausePace,
        // The drift stays in: this clause is spoken by `/api/tts`, which never
        // runs `clause_delivery` (only the streaming path does), so the note
        // would otherwise be one flat pitch per clause. The two fractions the
        // server adds again on its own side (the character's half-height and
        // the feeling's, `_apply`) stay out: sending them too put the same
        // clause on different sides of the half-semitone, so "Haan." said
        // caring closed a semitone lower here than the server's own shaping.
        pitch: shaped.pitch - (cfg.pitch || 0) * 0.5 - (shaped.profile.pitch || 0),
        intensity: shaped.intensity,
        breath: shaped.breath,
        voice: (cfg.voices && cfg.voices.server) || '',
        emotion: shaped.emotion || '',
        previous: shaped.previous || '',
        next: shaped.next || '',
      });
      return toBuffer(await out.blob.arrayBuffer());
    }

    if (provider === 'elevenlabs') {
      const settingsBody = elevenSettings(shaped, cfg);
      const body = {
        text: providerText(shaped, provider, cfg),
        model_id: model(),
        voice_settings: settingsBody,
      };
      // One breath across the reply: the server path has done this since phase 6,
      // the panel's own-key path did not, so a reply with your key sounded
      // assembled from pieces. v3/v4 reject neighbours (same rule as server/tts.py).
      if (!/^eleven_(v3|v4)/.test(model())) {
        if (shaped.previous) body.previous_text = shaped.previous;
        if (shaped.next) body.next_text = shaped.next;
      }
      const url = `https://api.elevenlabs.io/v1/text-to-speech/${encodeURIComponent(voiceId())}/stream?output_format=mp3_44100_128${latencyParam(model())}`;
      const res = proxy
        ? await proxyRequest({ provider, url, body })
        : await request(url, {
          method: 'POST',
          headers: { 'xi-api-key': key, 'content-type': 'application/json' },
          body: JSON.stringify(body),
        });
      return toBuffer(await res.arrayBuffer());
    }

    if (provider === 'minimax') {
      const miniModel = model() || 'speech-02-hd';
      // Its enum has no "neutral" and only 2.6/2.8 can whisper: either one sent
      // to an older model is ignored, and the line comes back flat.
      const whisperOk = /^speech-2\.[68]/.test(miniModel);
      const wanted = String((shaped.emotion && FEELING_MINIMAX[shaped.emotion])
        || shaped.profile.miniEmotion || 'happy').toLowerCase();
      // When a whisper feeling meets a model that cannot whisper, the server
      // (`minimax_emotion`) skips it and takes the character's own name next:
      // happy on Warm and Playful, calm on Night and Studio. Sending `calm`
      // everywhere dropped Warm's smile on every seductive-looking clause.
      const own = (EMOTIONS[(cfg.emotion || 'warm').toLowerCase()] || EMOTIONS.warm).miniEmotion;
      const nextMini = (own === 'whisper' || own === 'neutral') ? 'calm' : String(own || 'calm').toLowerCase();
      const emotion = wanted === 'neutral' ? 'calm'
        : (wanted === 'whisper' && !whisperOk ? nextMini : wanted);
      // The server's whole-semitone rule (`_apply`): the clause's own swing is
      // rounded half-to-even, the character's height sits on top, and a clause
      // with no swing at all gets the feeling's own step. Sending `shaped.pitch`
      // alone left Night ~2 semitones higher here than through the server/phone.
      const swing = shaped.pitch - (cfg.pitch || 0) * 0.5 - (shaped.profile.pitch || 0);
      const lo = Math.floor(swing);
      const rounded = swing - lo === 0.5 ? (lo % 2 === 0 ? lo : lo + 1) : Math.round(swing);
      const feeling = String(shaped.emotion || '').trim().toLowerCase().replace(/_/g, ' ');
      const miniPitch = clamp((cfg.height || 0) + rounded
        + (swing === 0 ? (FEELING_STEP[feeling] || 0) : 0), -12, 12);
      const body = {
        model: miniModel,
        text: miniText(providerText(shaped, provider, cfg), miniModel),
        stream: false,
        voice_setting: {
          voice_id: voiceId() || 'English_Graceful_Lady',
          speed: clamp(shaped.pace, 0.5, 2),
          vol: 1,
          // MiniMax takes whole semitones (-12..12): the clause's own swing
          // rounded, the character's height and the feeling's step on top,
          // exactly the server's `_apply`.
          pitch: miniPitch,
          emotion,
        },
        text_normalization_mode: 'basic',
        audio_setting: { sample_rate: 32000, bitrate: 128000, format: 'mp3', channel: 1 },
      };
      // voice_modify is the close-mic knob: +intensity softer, -timbre fuller.
      // The server folds the character's own closeness with the clause's breath
      // and intensity (`_apply`), so every character comes out close-mic'd. The
      // panel sent it only above breath 0.55, which left warm (0.45), studio
      // (0.22) and playful (0.30) with no close-mic at all, and it read the
      // feeling's breath instead of the clause's.
      const breath = Number(shaped.breath || 0);
      const intensity = shaped.intensity == null ? 0.6 : Number(shaped.intensity);
      const soft = clamp((cfg.softening == null ? 0.35 : Number(cfg.softening)) * 0.5
        + (breath * 0.7 + (1 - intensity) * 0.3) * 0.5, 0, 1);
      if (soft > 0.02 || emotion === 'whisper') {
        body.voice_modify = { intensity: Math.round(soft * 70), timbre: -Math.round(soft * 40) };
      }
      const group = cfg.group || '';
      // MiniMax's current host is api.minimax.io; older keys still answer on
      // api.minimax.chat. A 401/403 is about the key, not the host, so only a
      // missing route or a network failure moves on to the second host.
      const post = async (host) => {
        const url = `${host}/v1/t2a_v2?GroupId=${encodeURIComponent(group)}`;
        return proxy
          ? proxyRequest({ provider, url, body })
          : request(url, {
            method: 'POST',
            headers: { authorization: `Bearer ${key}`, 'content-type': 'application/json' },
            body: JSON.stringify(body),
          });
      };
      let res;
      try {
        res = await post('https://api.minimax.io');
      } catch (err) {
        if (/^40[13]\b/.test(String(err && err.message))) throw err;
        res = await post('https://api.minimax.chat');
      }
      const ct = res.headers.get('content-type') || '';
      if (ct.includes('application/json')) {
        const json = await res.json();
        const hex = json?.data?.audio;
        if (!hex) throw new Error(json?.base_resp?.status_msg || 'minimax: no audio in response');
        return hexToBuffer(hex);
      }
      return toBuffer(await res.arrayBuffer());
    }

    if (provider === 'cartesia') {
      // speed and volume belong under generation_config (server/tts.py
      // `_cartesia` sends them there). Sent at the top level, Cartesia ignores
      // them, so a line whose pace and loudness were shaped came out at one
      // fixed speed and level — the same reply was paced on the server path and
      // flat on this one. The clamp is the server's 0.7..1.2 too.
      const body = {
        model_id: model() || 'sonic-2',
        transcript: shaped.text,
        voice: { mode: 'id', id: voiceId() },
        output_format: { container: 'mp3', bit_rate: 128000, sample_rate: 44100 },
        generation_config: {
          speed: clamp(shaped.pace, 0.7, 1.2),
          volume: 1.0,
        },
      };
      // Cartesia reads emotion steering under `__experimental_controls`, the
      // field the server's `cartesia_body()` uses; sent at the top level it was
      // ignored, so a line steered here came back emotionally neutral.
      if (shaped.profile.cartesia && shaped.profile.cartesia.length) {
        body.__experimental_controls = { emotion: shaped.profile.cartesia };
      }
      const url = 'https://api.cartesia.ai/tts/bytes';
      const res = proxy
        ? await proxyRequest({ provider, url, body })
        : await request(url, {
          method: 'POST',
          headers: {
            'X-API-Key': key,
            'Cartesia-Version': '2024-06-10',
            'content-type': 'application/json',
          },
          body: JSON.stringify(body),
        });
      return toBuffer(await res.arrayBuffer());
    }

    if (provider === 'openai') {
      // The clause's own swing, not the height: the server's
      // `openai_instructions` writes `clause_pitch` (Night's -2 is the
      // character, not a pitch the clause was told to take).
      const swing = shaped.pitch - ((cfg.pitch || 0) * 0.5 + (shaped.profile.pitch || 0));
      const instructions = `${shaped.profile.instructions} Pace ${shaped.pace.toFixed(2)}x, pitch ${swing > 0 ? '+' : ''}${swing.toFixed(2)}.` +
        (cfg.humanise ? ' Take small audible breaths at commas; let the last words of a sentence soften.' : '');
      const body = {
        model: model() || 'gpt-4o-mini-tts',
        voice: voiceId() || 'nova',
        input: shaped.text,
        instructions,
        speed: clamp(shaped.pace, 0.25, 4),
        response_format: 'mp3',
      };
      const res = proxy
        ? await proxyRequest({ provider, url: 'https://api.openai.com/v1/audio/speech', body })
        : await request('https://api.openai.com/v1/audio/speech', {
          method: 'POST',
          headers: { authorization: `Bearer ${key}`, 'content-type': 'application/json' },
          body: JSON.stringify(body),
        });
      return toBuffer(await res.arrayBuffer());
    }

    if (provider === 'google') {
      // Google AI Studio (Gemini TTS): returns raw PCM; wrap it in a WAV so one
      // audio element can play it like every other provider's mp3.
      const mdl = model() || 'gemini-2.5-flash-preview-tts';
      const said = geminiDirection(shaped, cfg);
      const body = {
        contents: [{ parts: [{ text: said ? `${said} ${shaped.text}` : shaped.text }] }],
        generationConfig: {
          responseModalities: ['AUDIO'],
          speechConfig: { voiceConfig: { prebuiltVoiceConfig: { voiceName: googleVoice(cfg) } } },
        },
      };
      const res = proxy
        ? await proxyRequest({ provider, url: `https://generativelanguage.googleapis.com/v1beta/models/${mdl}:generateContent`, body })
        : await request(`https://generativelanguage.googleapis.com/v1beta/models/${mdl}:generateContent`, {
          method: 'POST',
          headers: { 'x-goog-api-key': key, 'content-type': 'application/json' },
          body: JSON.stringify(body),
        });
      const json = await res.json();
      const parts = (((json.candidates || [{}])[0] || {}).content || {}).parts || [];
      for (const part of parts) {
        const inline = part.inlineData || {};
        if (inline.data) {
          const rate = Number((/rate=(\d+)/.exec(String(inline.mimeType || '')) || [])[1] || 24000);
          return pcm16ToWav(inline.data, rate);
        }
      }
      throw new Error((json && json.error && json.error.message) || 'google: no audio in response');
    }

    if (provider === 'local') {
      // any OpenAI-compatible local TTS: Kokoro-FastAPI, openedai-speech, Piper shim
      const base = String(settings.localTts || '').replace(/\/$/, '');
      const res = await request(`${base}/audio/speech`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({
          model: model() || 'kokoro',
          voice: voiceId() || 'af_heart',
          input: shaped.text,
          response_format: 'mp3',
          speed: clamp(shaped.pace, 0.5, 2),
        }),
      }, 12000);
      return toBuffer(await res.arrayBuffer());
    }

    throw new Error('unknown provider');
  }

  /* The voice_settings every ElevenLabs request sends: the character's own
     stability, lowered by breathiness and moved by the feeling; the expression
     knob from the character, the intensity chosen and the feeling; and the
     clause's pace. The streamed socket and the request path built these
     separately, so the streamed style was still the old intensity-only number
     (warm 0.22 where the server sends 0.57) and its stability ignored both the
     character and the feeling. v3/v4 are tuned around 0.0 creative / 0.5
     natural / 1.0 robust and ignore style, so their stability is snapped
     (same rule as server/tts.py). */
  function elevenSettings(shaped, cfg) {
    const tagModel = /^eleven_(v3|v4)/.test(model());
    const raw = clamp((cfg.stability ?? 0.45)
      - shaped.breath * 0.12 + (FEELING_STABILITY[shaped.emotion] ?? 0), 0.05, 0.95);
    const out = {
      stability: !tagModel ? raw : raw >= 0.8 ? 1 : raw < 0.5 ? 0 : 0.5,
      similarity_boost: cfg.similarity ?? 0.82,
    };
    if (!tagModel) {
      out.style = clamp((cfg.style ?? 0.45) * 0.6 + cfg.intensity * 0.4
        + (FEELING_STYLE[shaped.emotion] ?? 0), 0, 1);
      out.speed = clamp(shaped.pace, 0.7, 1.2);
      out.use_speaker_boost = true;
    }
    return out;
  }

  /* The feeling's own direction, the same words as GEMINI_DIRECTIONS in
     server/tts.py. Gemini takes no style field, so this sentence is the whole
     steer: the panel sent only the character's generic one, so a seductive line
     on the panel's own Google key was told to sound "close, easy, a little
     smiling" where the server says "low, breathy, intimate". */
  const GEMINI_DIRECTIONS = {
    seductive: 'in a low, breathy, intimate voice, close to the microphone',
    warm: 'warmly and gently, as if glad they came',
    caring: 'softly and kindly, unhurried',
    playful: 'playfully, with a smile you can hear',
    excited: 'with bright, real energy',
    apologetic: 'quietly and sincerely, a little sorry',
    urgent: 'quickly and firmly, but not shouting',
    focused: 'calmly and precisely, level and clear',
    happy: 'warmly, with a light smile',
    sad: 'softly and sadly',
    tired: 'slowly and wearily, as if the day has been long',
    annoyed: 'with a flat, irritated edge, clipped but not raised',
  };

  /* Gemini TTS takes no style field, so the steer has to be spoken words in the
     prompt. The feeling's direction comes first, then the character's own tone,
     then this clause's pace, lift and breath, otherwise the Google voice reads
     every clause the same way whatever mood was asked for. */
  function geminiDirection(shaped, cfg) {
    if (!cfg || !cfg.humanise) return '';
    const bits = [];
    const feel = GEMINI_DIRECTIONS[String(shaped.emotion || '').trim().toLowerCase()];
    if (feel) bits.push(feel);
    const mood = String((shaped.profile && shaped.profile.instructions) || '')
      .replace(/\s+/g, ' ').trim().replace(/\.$/, '');
    if (mood) bits.push(mood.charAt(0).toLowerCase() + mood.slice(1));
    if (shaped.pace < 0.95) bits.push('a little slower than normal');
    else if (shaped.pace > 1.05) bits.push('a little faster than normal');
    // Same rule as server/tts.py (`gemini_direction` on `clause_pitch`): the
    // clause's own swing decides the lift and the settle, never the character's
    // base pitch — Night sits at -2 and was told to "settle" on every clause.
    const swing = shaped.pitch - ((cfg.pitch || 0) * 0.5 + (shaped.profile.pitch || 0));
    if (swing >= 0.15) bits.push('lifting at the end, as a question');
    else if (swing <= -0.15) bits.push('settling at the end, unhurried');
    if (shaped.breath > 0.6) bits.push('breathy');
    if (!bits.length) return '';
    return `Say the following ${bits.join(', ')}:`;
  }

  function toBuffer(ab) {
    return ab instanceof ArrayBuffer ? ab : new Uint8Array(ab).buffer;
  }

  function hexToBuffer(hex) {
    const len = hex.length >> 1;
    const bytes = new Uint8Array(len);
    for (let i = 0; i < len; i++) bytes[i] = parseInt(hex.substr(i * 2, 2), 16);
    return bytes.buffer;
  }

  /* base64 16-bit little-endian PCM → a WAV file, so a provider that answers in
     raw samples (Gemini TTS) plays through the same audio element as mp3 ones. */
  function pcm16ToWav(b64, rate) {
    const bin = atob(b64);
    const samples = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) samples[i] = bin.charCodeAt(i);
    const out = new ArrayBuffer(44 + samples.length);
    const view = new DataView(out);
    const writeStr = (off, str) => { for (let i = 0; i < str.length; i++) view.setUint8(off + i, str.charCodeAt(i)); };
    writeStr(0, 'RIFF');
    view.setUint32(4, 36 + samples.length, true);
    writeStr(8, 'WAVE');
    writeStr(12, 'fmt ');
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, rate || 24000, true);
    view.setUint32(28, (rate || 24000) * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, 'data');
    view.setUint32(40, samples.length, true);
    new Uint8Array(out, 44).set(samples);
    return out;
  }

  /* ── browser speech ──────────────────────────────────── */
  function browserVoices() {
    if (!window.speechSynthesis) return [];
    const lang = (settings.lang || 'en-US').slice(0, 2).toLowerCase();
    const all = window.speechSynthesis.getVoices();
    const local = all.filter((v) => (v.lang || '').toLowerCase().startsWith(lang));
    return local.length ? local : all.filter((v) => /en/i.test(v.lang));
  }

  function pickBrowserVoice() {
    const list = browserVoices();
    if (!list.length) return null;
    if (settings.voiceId) {
      const exact = list.find((v) => v.name === settings.voiceId || v.voiceURI === settings.voiceId);
      if (exact) return exact;
    }
    const female = /samantha|zira|aria|jenny|female|google uk english female|sonia|libby|natasha|hazel|susan|karen|moira|tessa|veena|kalpana|heera|lekha|aditi|ananya|google हिन्दी/i;
    return list.find((v) => female.test(v.name)) || list[0];
  }

  function browserSpeak(clause, shaped, cfg, token) {
    return new Promise((resolve) => {
      if (!window.speechSynthesis) { resolve(); return; }
      const u = new SpeechSynthesisUtterance(clause);
      const v = pickBrowserVoice();
      if (v) u.voice = v;
      u.rate = clamp(shaped.pace, 0.6, 1.5);
      /* `shaped.pitch` is semitones — the server's unit, and the panel's own
         contour, feeling and drift are all in it. The browser takes a ratio around
         1, so the conversion is 2^(semitones/12): a plain question's 1.2 semitones
         is +1.07, not the +0.48 that `1 + pitch * 0.4` produced (6.8 semitones),
         and a closing clause's -0.9 is -0.83, not -0.36 (-7.6 semitones).
         `cfg.height` is the character's own height, the server PRESETS' pitch
         (Night -2 … Playful +2): the audio paths leave it out of
         `Delivery.pitch` because the server adds it, and the browser has no
         server, so here it goes back in as its own ratio factor (adding
         semitones is multiplying ratios). Without it Night spoke at 0 on the
         browser voice while the phone and the server put her at -2. */
      u.pitch = clamp(Math.pow(2, shaped.pitch / 12) * Math.pow(2, (cfg.height || 0) / 12), 0.4, 1.8);
      /* The fallback said every clause at full volume, so a trailing whisper
         came out as loud as an excited line. It now takes the clause's own
         gain, the same one the audio paths use, folded with its feeling. */
      u.volume = clamp((shaped.gain || 1) * emotionGain(shaped.emotion || ''), 0.35, 1);
      u.onend = () => resolve();
      u.onerror = () => resolve();
      window.speechSynthesis.speak(u);
      fakeMeter(token);
      // hard safety: some engines never fire onend
      const est = Math.max(1200, clause.length * 62 / clamp(shaped.pace, 0.6, 1.5));
      setTimeout(() => resolve(), est + 2500);
    });
  }

  /* ── the public speak() ──────────────────────────────── */
  const audioCache = new Map();

  /* ElevenLabs WebSocket streaming: she starts talking on the first PCM chunk
     instead of waiting for a whole clause to render. Falls back to HTTP if the
     socket never delivers audio. */
  function pcmToBuffer(b64) {
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const view = new DataView(bytes.buffer);
    const samples = Math.floor(bytes.length / 2);
    const buf = ctx.createBuffer(1, Math.max(1, samples), 22050);
    const out = buf.getChannelData(0);
    for (let i = 0; i < samples; i++) out[i] = view.getInt16(i * 2, true) / 32768;
    return buf;
  }

  async function streamEleven(text, cfg, token, emotion) {
    const key = (cfg.keys && cfg.keys.elevenlabs) || '';
    if (!key || settings.proxy || !window.WebSocket) return false;
    ensureAudio();
    if (!ctx) return false;
    /* ElevenLabs takes one voice setting for the whole socket, so it is the
       closing clause's — shaped the way the buffered path shapes that clause
       (its own feeling, the reply's arc) — and the text sent is the buffered
       path's own per-clause humanised text, joined. */
    const clauses = splitSentences(String(text));
    const closing = clauses.length ? clauses[clauses.length - 1] : String(text);
    let closeEmo = emotion;
    if (cfg.arc !== false && cfg.autoEmotion && clauses.length > 1) {
      const local = detectEmotion(closing);
      if (local && local !== emotion) closeEmo = local;
    }
    const shaped = shape(closing, closeEmo, cfg, clauses.length - 1, true, clauses.length);
    const pieces = clauses.map((c) => (cfg.humanise ? humanised(c) : c));
    const spoken = pieces.join(' ');
    /* Character spans of each clause in `spoken`, so the alignment on every
       ElevenLabs frame says which clause is playing. The frames carry no
       `clause` text of their own, so the gap and loudness below read these. */
    const spans = [];
    let off = 0;
    pieces.forEach((p) => { spans.push({ start: off, end: off + p.length, text: p }); off += p.length + 1; });
    const url = `wss://api.elevenlabs.io/v1/text-to-speech/${encodeURIComponent(voiceId())}/stream-input`
      + `?model_id=${encodeURIComponent(model())}&output_format=pcm_22050&auto_mode=true&inactivity_timeout=20`;
    return new Promise((resolve) => {
      let ws;
      let settled = false;
      let started = false;
      let nextStart = 0;
      let prevClause = '';
      let consumed = 0;
      let clauseIdx = 0;
      let pendingGap = 0;
      const finishWith = (value) => {
        if (settled) return;
        settled = true;
        try { ws && ws.close(); } catch (e) { /* ignore */ }
        resolve(value);
      };
      const guard = setTimeout(() => finishWith(started), 9000);
      try { ws = new WebSocket(url); } catch (e) { clearTimeout(guard); resolve(false); return; }
      ws.onopen = () => {
        ws.send(JSON.stringify({
          text: ' ',
          // One settings rule for both paths: built by elevenSettings, the same
          // function the request path uses, so a streamed line is acted exactly
          // like a buffered one.
          voice_settings: elevenSettings(shaped, cfg),
          generation_config: { chunk_length_schedule: [20, 60, 120, 200] },
          xi_api_key: key,
        }));
        // feed it in breath-sized pieces so the first chunk can be spoken early
        const words = spoken.split(/(\s+)/);
        let chunk = '';
        // The socket wants every piece to end with a single space.
        const flush = (trigger) => {
          const out = chunk.replace(/^\s+/, '');
          chunk = '';
          if (!out) return;
          const piece = /\s$/.test(out) ? out : `${out} `;
          ws.send(JSON.stringify(trigger ? { text: piece, try_trigger_generation: true } : { text: piece }));
        };
        for (const w of words) {
          chunk += w;
          if (chunk.length >= 80) flush(true);
        }
        flush(false);
        ws.send(JSON.stringify({ text: '' }));
      };
      ws.onmessage = (ev) => {
        let msg;
        try { msg = JSON.parse(ev.data); } catch (e) { return; }
        if (token !== speakToken) { finishWith(false); return; }
        if (msg.audio) {
          clearTimeout(guard);
          if (!started) {
            started = true;
            if (api.onProvider) api.onProvider('elevenlabs');
            startMeter();
          }
          const buf = pcmToBuffer(msg.audio);
          const src = ctx.createBufferSource();
          src.buffer = buf;
          src.connect(level);
          sources.push(src);
          /* The clause gap the non-streaming path already leaves (pauseAfter):
             frames used to be scheduled 40 ms apart, so on this path her
             sentences ran together while the same reply read from a buffer
             breathed at the full stops. */
          const span = spans[clauseIdx];
          const frameClause = msg.clause || (span ? span.text : '');
          /* Real ElevenLabs frames carry no clause text, only an alignment, so
             the clause's own gap is queued when its character span is covered
             and applied to the next frame. */
          const gap = msg.clause ? (prevClause ? pauseAfter(prevClause, msg.clause || '', emotion) : 0) : pendingGap;
          pendingGap = 0;
          const at = Math.max(ctx.currentTime + 0.04, nextStart + gap / 1000);
          /* Loudness per clause, which the buffered path gets from
             setClauseLevel: a soft line came out as loud as an excited one on
             this path because the shared node was never set. */
          try {
            level.gain.setValueAtTime(emotionGain(emotion) * clauseGain(frameClause, clauseIdx, clauseIdx === spans.length - 1), at);
          } catch (e) { /* ignore */ }
          try { src.start(at); } catch (e) { /* ignore */ }
          nextStart = at + buf.duration;
          prevClause = msg.clause || '';
          /* `alignment` is the characters as sent; `normalizedAlignment` is
             rewritten (numbers, abbreviations, script), so it is the fallback. */
          const align = msg.alignment || msg.normalizedAlignment;
          if (!msg.clause && align && Array.isArray(align.chars)) {
            consumed += align.chars.join('').length;
            while (clauseIdx < spans.length - 1 && consumed >= spans[clauseIdx].end) {
              pendingGap = pauseAfter(spans[clauseIdx].text, spans[clauseIdx + 1].text, emotion);
              clauseIdx += 1;
            }
          }
          src.onended = () => { sources = sources.filter((s) => s !== src); };
        }
        if (msg.isFinal) {
          const wait = Math.max(0, (nextStart - ctx.currentTime) * 1000) + 60;
          setTimeout(() => finishWith(started), wait);
        }
      };
      ws.onerror = () => finishWith(started);
      ws.onclose = () => finishWith(started);
    });
  }

  async function speak(text, opts) {
    const cfg = { ...settings, ...(opts || {}) };
    const raw = String(text || '').trim();
    if (!raw) return;
    api.lastLine = raw;
    const clean = opts && opts.raw ? raw : (cfg.normalise === false ? raw : spokenText(raw));
    if (!clean) return;

    // DND / kill switch: the line still becomes captions, the speakers stay quiet
    if (cfg.muted && !(opts && opts.urgent)) {
      const silent = {
        text: clean,
        index: 0,
        total: 1,
        startedAt: performance.now(),
        duration: Math.max(900, (clean.length / 13.5) * 1000),
        muted: true,
      };
      api.clause = silent;
      if (api.onClause) { try { api.onClause(silent); } catch (e) { /* ignore */ } }
      setTimeout(() => {
        if (api.clause === silent) {
          api.clause = null;
          if (api.onClause) { try { api.onClause(null); } catch (e) { /* ignore */ } }
        }
      }, silent.duration + 400);
      return null;
    }
    // rough timing so the face can follow which word is being said
    api.line = {
      text: clean,
      startedAt: performance.now(),
      duration: Math.max(500, (clean.length / (13.5 * (cfg.pace || 1))) * 1000),
    };
    stop();

    const token = ++speakToken;
    speaking = true;
    api.state = 'speaking';
    if (api.onStart) api.onStart({ text: clean, provider: cfg.provider });

    const overall = cfg.autoEmotion ? (detectEmotion(raw) || cfg.emotion) : cfg.emotion;
    let emotion = overall;
    api.emotion = overall;
    // a whisper close to the mic is quieter than an urgent one — that difference
    // is most of what makes an emotion land
    ensureAudio();
    setLevel(overall);
    if (cfg.bed) setBed(0.022);

    const clauses = splitSentences(clean);
    /* The same clauses of the raw line, so a mark inside one clause still
       counts: `clean` keeps the words and drops the emoji. */
    const marked = splitSentences(raw);
    // emotional arc: each clause can move on its own — a question lifts, a short
    // closing line softens — instead of one flat emotion across the whole reply
    const shapedClauses = clauses.map((c, i) => {
      let emo = overall;
      if (cfg.arc !== false && cfg.autoEmotion && i > 0) {
        const local = detectEmotion(marked[i] || c);
        if (local && local !== overall) emo = local;
      }
      const s = shape(c, emo, cfg, i, i === clauses.length - 1, clauses.length);
      s.emotion = emo;
      // the clauses on either side, so the server can condition a take on them
      // instead of starting every clause from silence
      s.previous = clauses[i - 1] || '';
      s.next = clauses[i + 1] || '';
      return s;
    });

    /* Her ElevenLabs key lives on the server (the Vault keeps it as
       ELEVEN_LABS_KEY), so an untouched panel — which defaults to the browser
       voice — borrows it: the server speaks with ElevenLabs and the browser
       voice stays the last resort. A key pasted in KEYS still wins outright. */
    const lead = (cfg.provider === 'browser' && api.providerReady('server')) ? 'server' : cfg.provider;
    const chain = [lead];
    if (cfg.fallback && cfg.fallback !== lead) chain.push(cfg.fallback);
    if (!chain.includes('browser')) chain.push('browser');

    let provider = chain[0];
    let announced = false;

    // streaming wins when it is available: the first words arrive while the rest
    // of the reply is still being synthesised
    if (cfg.stream !== false && chain[0] === 'elevenlabs' && api.providerReady('elevenlabs')) {
      const ok = await streamEleven(clean, cfg, token, overall);
      if (token !== speakToken) return;
      if (ok) { finish(token); return; }
    }

    /* The gap between sentences is what makes her feel slow. Synthesise the
       next clause while the current one is still playing. */
    const preloaded = new Map();
    // the provider that spoke the first clause of this reply; see `order` below
    let voiceLock = '';
    const fetchBuffer = async (prov, shapedClause) => {
      ensureAudio();
      // breath and intensity change how a line lands too — a cache keyed only on
      // pace/pitch replays a whispered close at full strength
      const cacheKey = `${prov}|${prov === 'google' ? googleVoice(cfg) : voiceId()}|${shapedClause.emotion || emotion}|${Number(shapedClause.pace).toFixed(3)}|${Number(shapedClause.pitch).toFixed(3)}|${Number(shapedClause.breath || 0).toFixed(2)}|${Number(shapedClause.intensity || 0).toFixed(2)}|${shapedClause.text}`;
      let buf = cfg.cache ? audioCache.get(cacheKey) : null;
      if (buf) return buf;
      const ab = await fetchAudio(prov, shapedClause.text, shapedClause, cfg);
      buf = await ctx.decodeAudioData(ab.slice(0));
      if (cfg.cache) {
        if (audioCache.size > 60) audioCache.delete(audioCache.keys().next().value);
        audioCache.set(cacheKey, buf);
      }
      return buf;
    };

    for (let i = 0; i < shapedClauses.length; i++) {
      if (token !== speakToken) break;
      const shaped = shapedClauses[i];
      let played = false;

      // a real inhale before a new thought; masking it with a pause is what
      // makes joined sentences sound like one person breathing, not clips
      if (i > 0 && cfg.humanise && shaped.breath > 0.3) playBreath(shaped.breath, token);

      // each clause at its own level; without this a whole reply sits at one flat volume
      if (cfg.humanise) setClauseLevel(shaped.emotion || overall, clauseGain(shaped.text, i, i === shapedClauses.length - 1));

      // captions ride the clause clock: the desk splits this text into words and
      // lights them by wall time, so the read-along matches the audio roughly
      api.clause = {
        text: shaped.text,
        index: i,
        total: shapedClauses.length,
        startedAt: performance.now(),
        duration: Math.max(420, (String(shaped.text).length / (13.5 * (cfg.pace || 1))) * 1000),
      };
      if (api.onClause) { try { api.onClause(api.clause); } catch (e) { /* caption layer must not stop speech */ } }

      // One reply, one voice. Once a provider has spoken the first clause, a
      // failure on clause four drops to the phone's own voice instead of handing
      // the rest of the answer to a different vendor mid-thought.
      const order = voiceLock ? [voiceLock, 'browser'].filter((c, n, a) => a.indexOf(c) === n) : chain;
      for (const candidate of order) {
        if (token !== speakToken) break;
        // never fire a request at a provider that has no key: go straight down the chain
        if (candidate !== 'browser' && !api.providerReady(candidate)) {
          if (api.onError && candidate === cfg.provider) {
            api.onError(candidate, new Error('no key configured'));
          }
          continue;
        }
        try {
          if (candidate === 'browser') {
            if (!announced) { provider = 'browser'; announced = true; }
            await browserSpeak(shaped.text, shaped, cfg, token);
            played = true;
            if (!voiceLock) voiceLock = 'browser';
            break;
          }
          ensureAudio();
          const key = `${i}|${candidate}`;
          const ahead = preloaded.get(key);
          preloaded.delete(key);
          const buffer = ahead ? await ahead : await fetchBuffer(candidate, shaped);
          if (!buffer) throw new Error('no audio');
          if (token !== speakToken) break;
          if (!announced || provider !== candidate) {
            provider = candidate;
            announced = true;
            if (api.onProvider) api.onProvider(candidate);
          }
          // start the next clause now, so it is decoded before this one ends
          if (i + 1 < shapedClauses.length) {
            const nextKey = `${i + 1}|${candidate}`;
            if (!preloaded.has(nextKey)) {
              preloaded.set(nextKey, fetchBuffer(candidate, shapedClauses[i + 1]).catch(() => null));
            }
          }
          startMeter();
          await playBuffer(buffer, token);
          played = true;
          if (!voiceLock) voiceLock = candidate;
          break;
        } catch (err) {
          if (api.onError) api.onError(candidate, err);
          if (candidate === chain[chain.length - 1]) {
            // nothing left: speak nothing rather than hang silently
            if (api.onError) api.onError('chain', new Error('all providers failed'));
          }
        }
      }

      if (!played && token === speakToken) break;
      if (token !== speakToken) break;

      if (cfg.humanise && i < shapedClauses.length - 1) {
        // punctuation sets the breath, and the same line keeps the same rhythm
        const base = pauseAfter(shaped.text, shapedClauses[i + 1].text, emotion);
        await sleep(base + wobble(shaped.text, 'pause') * 40 + 20);
      }
    }

    if (token === speakToken) finish(token);
  }

  function finish(token) {
    if (token !== speakToken) return;
    speaking = false;
    api.state = 'idle';
    stopMeter();
    setBed(0);
    api.clause = null;
    if (api.onClause) { try { api.onClause(null); } catch (e) { /* ignore */ } }
    if (api.onEnd) api.onEnd();
  }

  function stop() {
    speakToken++;
    speaking = false;
    api.state = 'idle';
    api.clause = null;
    if (api.onClause) { try { api.onClause(null); } catch (e) { /* ignore */ } }
    setBed(0);
    if (window.speechSynthesis) {
      try { window.speechSynthesis.cancel(); } catch (e) { /* ignore */ }
    }
    fadeOutAndStop();
    abortables.forEach((c) => { try { c.abort(); } catch (e) { /* ignore */ } });
    abortables.clear();
    stopMeter();
    return true;
  }

  /* ── listening (mic + wake word) ─────────────────────── */
  const rec = {
    supported: !!(window.SpeechRecognition || window.webkitSpeechRecognition),
    instance: null,
    on: false,
    want: false,
    wakeOnly: true,
    engine: 'unknown',      // local | cloud | unsupported
    downloadable: false,
  };

  /* Chrome can run speech recognition on this device (no audio leaves the
     machine) when the language pack is present. Ask before we listen. */
  async function detectEngine() {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { rec.engine = 'unsupported'; if (api.onEngine) api.onEngine(rec.engine); return rec.engine; }
    /* SpeechRecognition.available() asks the browser for its on-device model and
       crashes the renderer in Chromium builds without the speech service
       (headless, some Linux installs). So it only runs when the person asked for
       on-device recognition; everything else reports cloud straight away. */
    if (!settings.localStt || typeof SR.available !== 'function') {
      rec.engine = 'cloud';
      rec.downloadable = false;
      if (api.onEngine) api.onEngine(rec.engine, { downloadable: false });
      return rec.engine;
    }
    try {
      const status = await SR.available({ langs: ['en-US'], processLocally: true });
      if (status === 'available') { rec.engine = 'local'; rec.downloadable = false; }
      else if (status === 'downloadable') { rec.engine = 'local'; rec.downloadable = true; }
      else { rec.engine = 'cloud'; rec.downloadable = false; }
    } catch (e) { rec.engine = 'cloud'; }
    if (api.onEngine) api.onEngine(rec.engine, { downloadable: rec.downloadable });
    return rec.engine;
  }


  function buildRecognition() {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) return null;
    const r = new SR();
    r.lang = settings.lang || 'en-US';
    r.continuous = true;
    r.interimResults = true;
    r.maxAlternatives = 1;
    if (rec.engine === 'local') {
      try { r.processLocally = true; } catch (e) { rec.engine = 'cloud'; }
    }

    r.onresult = (ev) => {
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const result = ev.results[i];
        const transcript = result[0].transcript.trim();
        if (!result.isFinal) {
          if (api.onInterim) api.onInterim(transcript);
          if (settings.bargeIn && api.state === 'speaking') {
            const words = transcript.trim().split(/\s+/).filter(Boolean).length;
            // a single half-word is usually room noise or her own tail, not you
            if (words >= 2 || transcript.length > 10) {
              stop();
              if (api.onBargeIn) api.onBargeIn();
            }
          }
          continue;
        }
        if (!transcript) continue;
        if (rec.wakeOnly) {
          const word = String(settings.wakeWord || 'ella').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
          const m = transcript.match(new RegExp(`\\b(?:hey\\s+)?${word}\\b[,:]?\\s*(.*)`, 'i'));
          if (!m) continue;
          const rest = (m[1] || '').trim();
          if (rest.length > 1) { if (api.onWake) api.onWake(rest); }
          else { if (api.onWake) api.onWake(''); }
        } else if (api.onWake) {
          api.onWake(transcript);
        }
      }
    };

    r.onerror = (ev) => {
      if (ev.error === 'not-allowed' || ev.error === 'service-not-allowed') {
        rec.on = false;
        rec.want = false;
        if (api.onMicState) api.onMicState(false, 'mic blocked — allow mic permission');
        return;
      }
      // a missing on-device language pack must not kill the mic: drop to the cloud engine once
      if (rec.engine === 'local' && (ev.error === 'language-not-supported' || ev.error === 'network')) {
        rec.engine = 'cloud';
        rec.instance = null;
        if (api.onEngine) api.onEngine('cloud', { fellBack: true });
      }
    };

    r.onend = () => {
      rec.on = false;
      if (rec.want) {
        setTimeout(() => { if (rec.want) listenOn(); }, 400);
      } else if (api.onMicState) api.onMicState(false);
    };
    return r;
  }

  /* Chrome throttles timers to once a minute in a hidden tab, so the 400ms
     restart above can stall and the mic stays dead until you come back.
     An audio worklet keeps its own clock: it ticks on the audio thread even
     when the page is hidden, and we restart recognition from that tick. */
  const TICK = `
class Tick extends AudioWorkletProcessor {
  constructor(){ super(); this.n = 0; }
  process(){ this.n++; if (this.n >= 375) { this.n = 0; this.port.postMessage(1); } return true; }
}
registerProcessor('ella-tick', Tick);`;
  let alive = null, aliveNode = null;

  async function keepAlive(on) {
    if (!on) {
      if (aliveNode) { try { aliveNode.port.onmessage = null; aliveNode.disconnect(); } catch (e) { /* ignore */ } aliveNode = null; }
      if (alive) { try { alive.close(); } catch (e) { /* ignore */ } alive = null; }
      return;
    }
    if (alive) return;
    try {
      alive = new AudioContext();
      const url = URL.createObjectURL(new Blob([TICK], { type: 'application/javascript' }));
      await alive.audioWorklet.addModule(url);
      aliveNode = new AudioWorkletNode(alive, 'ella-tick');
      const mute = alive.createGain();
      mute.gain.value = 0;
      aliveNode.connect(mute).connect(alive.destination);
      aliveNode.port.onmessage = () => {
        if (rec.want && !rec.on) listenOn();
      };
    } catch (e) {
      // no worklet: fall back to the timer-only restart that already exists
      alive = null;
    }
  }

  function listenOn(wakeOnly) {
    if (!rec.supported) {
      if (api.onMicState) api.onMicState(false, 'speech recognition needs Chrome or Edge');
      return false;
    }
    if (wakeOnly !== undefined) rec.wakeOnly = wakeOnly;
    rec.want = true;
    keepAlive(true);
    if (!rec.instance) rec.instance = buildRecognition();
    if (!rec.instance) return false;
    try {
      rec.instance.start();
      rec.on = true;
      if (api.onMicState) api.onMicState(true);
      return true;
    } catch (e) {
      // already started
      rec.on = true;
      if (api.onMicState) api.onMicState(true);
      return true;
    }
  }

  function listenOff() {
    rec.want = false;
    keepAlive(false);
    if (rec.instance) { try { rec.instance.stop(); } catch (e) { /* ignore */ } }
    rec.on = false;
    if (api.onMicState) api.onMicState(false);
  }

  function toggleListen(opts) {
    if (rec.on) { listenOff(); return false; }
    return listenOn(opts && opts.wakeOnly !== undefined ? opts.wakeOnly : true);
  }

  /* ── public surface ──────────────────────────────────── */
  const api = {
    state: 'idle',
    amp: 0,
    emotion: DEFAULTS.emotion,
    settings,
    EMOTIONS,
    LABELS,
    DEFAULTS_BY_PROVIDER,
    init() {
      load();
      api.settings = settings;
      if (settings.autoMood !== false) applyCharacter(characterForHour(new Date().getHours()));
      buildVu();
      if (window.speechSynthesis) {
        window.speechSynthesis.onvoiceschanged = () => { /* warm the voice list */ };
        window.speechSynthesis.getVoices();
      }
      // unlock audio on the first gesture
      const unlock = () => { ensureAudio(); window.removeEventListener('pointerdown', unlock); };
      window.addEventListener('pointerdown', unlock, { once: true });
      detectEngine();
      return settings;
    },
    wakeEngine: () => rec.engine,
    detectEngine,
    onEngine: null,
    load,
    save,
    applyCharacter,
    CHARACTERS,
    clausePitchOffset,
    clauseGain,
    pauseAfter,
    intensityArc,
    wobble,
    /* A half-word the moment you stop talking, so the wait never feels dead.
       Real reply interrupts it the same way any other speech does. */
    ack() {
      const line = ['mm?', 'yeah?', 'go on…', 'mm-hm.'][Math.floor(Math.random() * 4)];
      speak(line, {
        provider: 'browser', fallback: 'browser',
        autoEmotion: false, humanise: false, cache: false, bed: false, arc: false,
      });
      return line;
    },
    speak,
    lastLine: '',
    line: null,
    clause: null,
    updateSettings: save,
    setLang(lang) {
      const next = String(lang || 'en-US');
      save({ lang: next, voiceId: '' });
      return next;
    },
    /* 0..1 through the current line, by wall clock — good enough to drive a mouth */
    progress() {
      if (!speaking || !api.line) return 0;
      const d = api.line.duration || 1;
      return Math.max(0, Math.min(1, (performance.now() - api.line.startedAt) / d));
    },
    replay() {
      if (!api.lastLine) return false;
      speak(api.lastLine);
      return true;
    },
    characterForHour,
    gainFor: emotionGain,
    stop,
    isSpeaking: () => speaking,
    providerLabel: (p) => LABELS[p || settings.provider] || p,
    providerReady(p) {
      const prov = p || settings.provider;
      if (prov === 'browser') return true;
      if (prov === 'server') return !!(window.ELLA && window.ELLA.api && window.ELLA.api.online);
      if (prov === 'local') return !!settings.localTts;
      if (settings.proxy) return true;
      if (prov === 'minimax') return !!(settings.keys.minimax && settings.group);
      return !!(settings.keys[prov]);
    },

    /* Real voice lists, straight from the provider — so you pick by name
       instead of hunting for an id. Fails soft: [] means "type it yourself". */
    async listVoices(p) {
      const prov = p || settings.provider;
      const key = (settings.keys && settings.keys[prov]) || '';
      try {
        if (prov === 'google') {
          return GOOGLE_VOICES.map((v) => ({ id: v, name: v }));
        }
        if (prov === 'browser') {
          return browserVoices().map((v) => ({ id: v.name, name: `${v.name} (${v.lang})` }));        }
        if (prov === 'openai') {
          return ['alloy', 'ash', 'ballad', 'coral', 'echo', 'fable', 'nova', 'onyx', 'sage', 'shimmer']
            .map((n) => ({ id: n, name: n }));
        }
        if (prov === 'minimax') {
          return ['English_Graceful_Lady', 'English_CalmWoman', 'English_RadientGirl', 'English_Whispering_girl',
            'English_Trustworth_Man', 'English_Passionne_lady', 'English_ConfidentWoman']
            .map((n) => ({ id: n, name: n.replace(/^English_/, '').replace(/_/g, ' ') }));
        }
        if (prov === 'local') {
          const base = String(settings.localTts || '').replace(/\/$/, '');
          const res = await request(`${base}/audio/voices`, {}, 6000);
          const json = await res.json();
          const list = Array.isArray(json) ? json : json.voices || [];
          return list.map((v) => ({ id: v.id || v.voice_id || v.name, name: v.name || v.id }));
        }
        if (prov === 'elevenlabs') {
          const res = await request('https://api.elevenlabs.io/v1/voices', { headers: { 'xi-api-key': key } }, 9000);
          const json = await res.json();
          return (json.voices || []).map((v) => ({ id: v.voice_id, name: `${v.name} · ${v.labels?.accent || v.category || 'default'}` }));
        }
        if (prov === 'cartesia') {
          const res = await request('https://api.cartesia.ai/voices', {
            headers: { 'X-API-Key': key, 'Cartesia-Version': '2024-06-10' },
          }, 9000);
          const json = await res.json();
          const list = Array.isArray(json) ? json : json.data || [];
          return list.map((v) => ({ id: v.id, name: v.name || v.id }));
        }
      } catch (e) {
        if (api.onError) api.onError(prov, e);
      }
      return [];
    },
    currentVoiceLabel() {
      const p = settings.provider;
      const v = voiceId();
      return v ? `${LABELS[p]} · ${v.length > 18 ? v.slice(0, 16) + '…' : v}` : LABELS[p];
    },
    listenOn,
    listenOff,
    toggleListen,
    stop,
    /* What the panel's own chain is set to, read-only — the KEYS tab uses it to
       copy the pasted provider key into the server's voice slot. */
    settings: () => ({
      provider: settings.provider,
      keys: { ...(settings.keys || {}) },
      group: settings.group,
      localTts: settings.localTts,
      proxy: settings.proxy,
      voice: voiceId(),
    }),
    isSpeaking: () => speaking,
    isListening: () => rec.on,
    recSupported: rec.supported,
    splitSentences,
    spokenText,
    detectEmotion,
    emotionList: () => Object.keys(EMOTIONS),
  };

  window.ELLA = window.ELLA || {};
  window.ELLA.voice = api;
})();
