/* ELLA · brain — router, memory, presence, guardrails, ambient awareness, handoff. */
(function () {
  'use strict';

  const K = {
    mem: 'ella.memory.v1',
    audit: 'ella.audit.v1',
    brain: 'ella.brain.v1',
    guard: 'ella.guard.v1',
    nudges: 'ella.nudges.v1',
    session: 'ella.session.v1',
    handoff: 'ella.handoff.v1',
  };

  /* ── tiny store ──────────────────────────────────────── */
  const store = {
    get(key, fallback) {
      try {
        const raw = localStorage.getItem(key);
        return raw === null ? fallback : JSON.parse(raw);
      } catch (e) { return fallback; }
    },
    set(key, value) {
      try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* full or blocked */ }
      return value;
    },
    del(key) { try { localStorage.removeItem(key); } catch (e) { /* ignore */ } },
  };

  /* ── memory ──────────────────────────────────────────── */
  const mem = {
    all() { return store.get(K.mem, []); },
    add(text, opts) {
      const clean = String(text || '').trim();
      if (!clean) return null;
      const list = mem.all();
      const dupe = list.find((m) => m.text.toLowerCase() === clean.toLowerCase());
      if (dupe) return dupe;
      const entry = {
        id: `m${Date.now().toString(36)}`,
        text: clean.slice(0, 400),
        at: Date.now(),
        pinned: !!(opts && opts.pinned),
        source: (opts && opts.source) || 'said',
        confidence: opts && opts.confidence != null ? opts.confidence : 1,
      };
      list.unshift(entry);
      store.set(K.mem, list.slice(0, 400));
      mem.mirror();
      if (api.onMemory) api.onMemory();
      return entry;
    },
    remove(id) {
      const list = mem.all().filter((m) => m.id !== id);
      store.set(K.mem, list);
      mem.mirror();
      if (api.onMemory) api.onMemory();
    },
    clear() { store.set(K.mem, []); mem.mirror(); if (api.onMemory) api.onMemory(); },
    /* The facts you teach her live on the server too, so the phone and the PC
       remember the same person after a cache clear. */
    mirror() {
      const A = window.ELLA && window.ELLA.api;
      if (A && A.online) A.kvPut('memory', 'brain', mem.all()).catch(() => {});
    },
    async hydrate() {
      const A = window.ELLA && window.ELLA.api;
      if (!A) return;
      try {
        if (!(await A.probe())) return;
        const remote = await A.kvAll('memory');
        if (Array.isArray(remote && remote.brain) && remote.brain.length && !mem.all().length) {
          store.set(K.mem, remote.brain.slice(0, 400));
          if (api.onMemory) api.onMemory();
        }
      } catch (e) { /* fresh install */ }
    },
    pinned() { return mem.all().find((m) => m.pinned) || mem.all()[0] || null; },
    search(query, limit) {
      const q = tokenise(query);
      if (!q.length) return [];
      const qv = embed(query);
      return mem.all()
        .map((m) => {
          const t = tokenise(m.text);
          let hit = 0;
          for (const w of q) if (t.includes(w)) hit += w.length > 4 ? 2 : 1;
          // embeddings catch what exact words miss: plurals, endings, reordered phrasing
          const sim = cosine(qv, embed(m.text));
          const sem = sim > 0.12 ? sim * 3 : 0;
          return { m, score: hit + sem, sem };
        })
        .filter((x) => x.score > 0)
        .sort((a, b) => b.score - a.score)
        .slice(0, limit || 4)
        .map((x) => x.m);
    },
    /* deterministic, local, no network: hashed word + character-trigram vectors.
       Good at morphology and word order, not at true paraphrase — swap in a
       neural embedder later without touching callers. */
    embed,
    similar(query, limit) {
      const qv = embed(query);
      return mem.all()
        .map((m) => ({ m, score: cosine(qv, embed(m.text)) }))
        .filter((x) => x.score > 0.1)
        .sort((a, b) => b.score - a.score)
        .slice(0, limit || 5);
    },
  };

  const EMBED_DIM = 96;
  const embedCache = new Map();

  function embed(text) {
    const key = String(text || '').slice(0, 400);
    const cached = embedCache.get(key);
    if (cached) return cached;
    const v = new Float32Array(EMBED_DIM);
    const bump = (gram, weight) => {
      let h = 2166136261;
      for (let i = 0; i < gram.length; i++) { h ^= gram.charCodeAt(i); h = Math.imul(h, 16777619); }
      const idx = (h >>> 0) % EMBED_DIM;
      v[idx] += ((h >>> 8) & 1 ? 1 : -1) * weight;
    };
    for (const w of tokenise(key)) {
      bump(`w:${w}`, 1);
      const padded = `^${w}$`;
      for (let i = 0; i + 3 <= padded.length; i++) bump(`c:${padded.slice(i, i + 3)}`, 0.45);
      if (w.length > 4) bump(`s:${w.slice(0, 4)}`, 0.3);
    }
    let norm = 0;
    for (let i = 0; i < EMBED_DIM; i++) norm += v[i] * v[i];
    norm = Math.sqrt(norm) || 1;
    for (let i = 0; i < EMBED_DIM; i++) v[i] /= norm;
    if (embedCache.size > 2000) embedCache.clear();
    embedCache.set(key, v);
    return v;
  }

  function cosine(a, b) {
    let s = 0;
    for (let i = 0; i < a.length; i++) s += a[i] * b[i];
    return s;
  }

  const STOP = new Set(['the', 'a', 'an', 'and', 'or', 'to', 'of', 'for', 'in', 'on', 'is', 'it', 'me', 'my', 'i', 'you', 'that', 'this', 'with', 'was', 'be', 'are']);
  function tokenise(text) {
    return String(text || '').toLowerCase()
      .replace(/[^a-z0-9\s']/g, ' ')
      .split(/\s+/)
      .filter((w) => w.length > 2 && !STOP.has(w));
  }

  /* ── audit ───────────────────────────────────────────── */
  const audit = {
    all() { return store.get(K.audit, []); },
    log(action, detail, opts) {
      const list = audit.all();
      list.unshift({
        at: Date.now(),
        action,
        detail: String(detail || '').slice(0, 160),
        ok: !(opts && opts.deny === true),
      });
      store.set(K.audit, list.slice(0, 200));
      if (api.onAudit) api.onAudit();
    },
    clear() { store.set(K.audit, []); if (api.onAudit) api.onAudit(); },
  };

  /* ── guardrails ──────────────────────────────────────── */
  const guardDefaults = { read: true, write: true, shell: true, confirm: true, nudge: false, killed: false };
  const guard = {
    get() { return { ...guardDefaults, ...store.get(K.guard, {}) }; },
    set(patch) {
      const next = { ...guard.get(), ...patch };
      store.set(K.guard, next);
      audit.log('guard.policy', Object.entries(next).map(([k, v]) => `${k}=${v}`).join(' '));
      return next;
    },
  };

  /* ── brain settings ──────────────────────────────────── */
  const brainDefaults = {
    localUrl: 'http://localhost:11434',
    localModel: 'qwen2.5:7b',
    cloudUrl: '',
    cloudKey: '',
    cloudModel: '',
    threshold: 40,
    temperature: 0.7,
    preferServer: true,
  };
  const bset = {
    get() { return { ...brainDefaults, ...store.get(K.brain, {}) }; },
    set(patch) {
      const next = { ...bset.get(), ...patch };
      store.set(K.brain, next);
      return next;
    },
  };

  /* ── presence machine ────────────────────────────────── */
  const PRESENCE = ['idle', 'attentive', 'listening', 'thinking', 'speaking'];
  let presence = 'idle';
  function setPresence(next) {
    if (!PRESENCE.includes(next) || next === presence) return;
    presence = next;
    if (window.ELLA.core) window.ELLA.core.setMode(next);
    if (api.onPresence) api.onPresence(next);
  }

  /* ── router ──────────────────────────────────────────── */
  const HEAVY = [
    'refactor', 'debug', 'stack trace', 'traceback', 'implement', 'architecture', 'migrate',
    'function', 'class', 'regex', 'sql', 'query', 'kubernetes', 'docker', 'typescript',
    'python', 'react', 'algorithm', 'optimi', 'explain', 'why', 'compare', 'design',
    'write a', 'build me', 'test case', 'unit test', 'api', 'schema',
  ];

  function route(text) {
    const words = String(text).trim().split(/\s+/).length;
    const lower = String(text).toLowerCase();
    const heavyHit = HEAVY.some((h) => lower.includes(h));
    const cfg = bset.get();
    if (heavyHit) return 'cloud';
    if (words > cfg.threshold) return 'cloud';
    if (/^(open|close|show|hide|switch|go|set|mute|stop|keep|remember|note|read|what time|status|screenshot)/.test(lower)) return 'local';
    return words > 14 ? 'cloud' : 'local';
  }

  /* ── person ──────────────────────────────────────────── */
  function systemPrompt() {
    const facts = mem.search('who is the user preference likes name', 5).map((m) => `- ${m.text}`).join('\n');
    const pinned = mem.pinned();
    return [
      'You are ELLA, a personal intelligence living on the user\'s machine.',
      'You speak out loud: keep replies short, human and specific — two or three sentences unless asked for more.',
      'Voice: warm, low, a little playful, unhurried. You never open with "As an AI" and never pad.',
      'When you are unsure, say so plainly in one clause and offer the next step.',
      'You can control the desk HUD (tabs, voice, memory, screen vision) when asked.',
      facts ? `What you know about them:\n${facts}` : '',
      pinned && !facts.includes(pinned.text) ? `Pinned: ${pinned.text}` : '',
      'Never invent facts about their files or machine; if you cannot see it, ask or say you cannot.',
    ].filter(Boolean).join('\n');
  }

  /* ── model calls ─────────────────────────────────────── */
  let abortCurrent = null;

  /* A request that never answers is the same to her as no request at all: the
     turn hangs with the message sitting in the log and no error. Every model
     call carries a deadline so the router can move on and say why. */
  const REQUEST_TIMEOUT_MS = 45000;

  function deadline(controller, ms) {
    const timer = setTimeout(() => {
      try { controller.abort(new Error('timeout')); } catch (e) { controller.abort(); }
    }, ms || REQUEST_TIMEOUT_MS);
    return () => clearTimeout(timer);
  }

  async function streamOllama(url, model, messages, onToken, signal) {
    const res = await fetch(`${url.replace(/\/$/, '')}/api/chat`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ model, messages, stream: true, options: { temperature: bset.get().temperature } }),
      signal,
    });
    if (!res.ok) throw new Error(`ollama ${res.status}`);
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    let full = '';
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split('\n');
      buf = lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        try {
          const json = JSON.parse(line);
          const piece = json.message?.content || '';
          if (piece) { full += piece; onToken(piece); }
        } catch (e) { /* partial line */ }
      }
    }
    return full;
  }

  /* Google AI Studio answers the OpenAI shape only under /v1beta/openai; the
     bare host returns 404 for /chat/completions, which reads as "cannot reach
     it" even though the key is good. */
  function isGoogleAI(url) {
    try { return /(^|\.)generativelanguage\.googleapis\.com$/i.test(new URL(String(url)).host); }
    catch (e) { return false; }
  }

  /* A model a free AI Studio key can actually reach: gemini-flash-lite-latest is
     the lightest current name; a retired or paid-only one answers 404/429. */
  const GOOGLE_MODEL = 'gemini-flash-lite-latest';

  function cloudModel(url, model) {
    const m = String(model || '').trim();
    if (isGoogleAI(url)) {
      if (!m || /^gpt-|^o[134]-|^claude|^deepseek|^llama|^mixtral|^mistral/i.test(m)) return GOOGLE_MODEL;
      return m;
    }
    return m || 'gpt-4o-mini';
  }

  /* A bare host such as https://openrouter.ai is missing the API prefix that
     every OpenAI-compatible service puts in the path; without it
     /chat/completions is answered with the website's HTML and the browser
     rejects it as a cross-origin failure. */
  function cloudBase(url) {
    const clean = String(url || '').replace(/\/+$/, '');
    if (!clean) return '';
    try {
      const u = new URL(clean);
      if (isGoogleAI(clean)) {
        const path = u.pathname.replace(/\/+$/, '');
        if (/\/openai$/.test(path)) return `${u.origin}${path}`;
        if (/\/v1beta$/.test(path) || /\/v1$/.test(path)) return `${u.origin}${path}/openai`;
        return `${u.origin}/v1beta/openai`;
      }
      if (u.pathname === '' || u.pathname === '/') return `${clean}/api/v1`;
    } catch (e) { /* leave whatever was typed */ }
    return clean;
  }

  /* First token or nothing: a provider that has not started speaking in
     FIRST_TOKEN_MS is treated as down, so the router moves on instead of
     leaving the owner waiting on a silent connection. */
  const FIRST_TOKEN_MS = 12000;

  async function streamOpenAI(url, key, model, messages, onToken, signal) {
    const cfg = bset.get();
    const ac = typeof AbortController !== 'undefined' ? new AbortController() : null;
    let firstAt = 0;
    let watchdog = setTimeout(() => {
      if (!firstAt && ac) { try { ac.abort(new Error('no first token')); } catch (e) { ac.abort(); } }
    }, FIRST_TOKEN_MS);
    if (signal && ac) {
      if (signal.aborted) ac.abort();
      else signal.addEventListener('abort', () => ac.abort(), { once: true });
    }
    let res;
    try {
      res = await fetch(`${cloudBase(url)}/chat/completions`, {
        method: 'POST',
        headers: { 'content-type': 'application/json', authorization: `Bearer ${key}` },
        body: JSON.stringify({
          model: cloudModel(url, model), messages, stream: true,
          temperature: cfg.temperature,
          // A spoken answer is short. Capping it ends the stream sooner, which is
          // most of the wait on a cloud turn.
          max_tokens: cfg.cloudMaxTokens || 700,
        }),
        signal: ac ? ac.signal : signal,
      });
    } catch (err) {
      clearTimeout(watchdog);
      if (!firstAt && /abort/i.test(String(err && err.name))) throw new Error('cloud silent for 12s (no first token)');
      throw err;
    }
    if (!res.ok) {
      clearTimeout(watchdog);
      const detail = (await res.text()).slice(0, 180);
      throw new Error(`cloud ${res.status} ${detail}`);
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    let full = '';
    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const lines = buf.split('\n');
        buf = lines.pop();
        for (const line of lines) {
          const s = line.trim();
          if (!s.startsWith('data:')) continue;
          const payload = s.slice(5).trim();
          if (payload === '[DONE]') continue;
          try {
            const json = JSON.parse(payload);
            const piece = json.choices?.[0]?.delta?.content || '';
            if (piece) {
              if (!firstAt) { firstAt = Date.now(); clearTimeout(watchdog); }
              full += piece;
              onToken(piece);
            }
          } catch (e) { /* ignore */ }
        }
      }
    } finally {
      clearTimeout(watchdog);
    }
    return full;
  }

  /* Image (screen vision) — same endpoints, multimodal payload. */
  async function askImage(dataUrl, question, onToken) {
    const cfg = bset.get();
    const messages = [
      { role: 'system', content: systemPrompt() },
      {
        role: 'user',
        content: [
          { type: 'text', text: question || 'What am I looking at? Read any error text and tell me the fix, in two sentences.' },
          { type: 'image_url', image_url: { url: dataUrl } },
        ],
      },
    ];
    if (cfg.cloudKey && cfg.cloudUrl) {
      const res = await fetch(`${cloudBase(cfg.cloudUrl)}/chat/completions`, {
        method: 'POST',
        headers: { 'content-type': 'application/json', authorization: `Bearer ${cfg.cloudKey}` },
        body: JSON.stringify({ model: cloudModel(cfg.cloudUrl, cfg.cloudModel), messages, max_tokens: 400 }),
      });
      if (!res.ok) throw new Error(`cloud ${res.status}`);
      const json = await res.json();
      const text = json.choices?.[0]?.message?.content || '';
      if (text && onToken) onToken(text);
      return text;
    }
    if (cfg.localModel) {
      const res = await fetch(`${cfg.localUrl.replace(/\/$/, '')}/api/chat`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ model: cfg.localModel, messages, stream: false }),
      });
      if (!res.ok) throw new Error(`local ${res.status}`);
      const json = await res.json();
      const text = json.message?.content || '';
      if (text && onToken) onToken(text);
      return text;
    }
    throw new Error('no vision model — add a cloud key in the brain panel');
  }

  /* ── offline intents ─────────────────────────────────── */
  const INTENTS = [
    {
      test: /^(what time is it|time\?|what's the time)/i,
      run: () => `It's ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}.`,
    },
    {
      test: /^(remember|keep|note|save)( that| this)?[:,]?\s+(.+)/i,
      run: (m) => {
        const fact = m[3].trim();
        mem.add(fact);
        audit.log('memory.add', fact);
        return `Kept: ${fact}`;
      },
    },
    {
      test: /^(open|show|go to)\s+(home|eyes|talk|ask|the eyes|the chat)/i,
      run: (m) => {
        const map = { home: 'home', eyes: 'eyes', talk: 'talk', ask: 'ask', 'the eyes': 'eyes', 'the chat': 'talk' };
        api.intent({ type: 'tab', value: map[m[2].toLowerCase()] || 'home' });
        return `Opening ${m[2].toLowerCase()}.`;
      },
    },
    {
      test: /^(stop|quiet|shut up|silence)$/i,
      run: () => {
        if (window.ELLA.voice) window.ELLA.voice.stop();
        return 'Going quiet.';
      },
    },
    {
      test: /^(mute|unmute)\b/i,
      run: (m) => {
        api.intent({ type: 'mute', value: m[1].toLowerCase() === 'mute' });
        return m[1].toLowerCase() === 'mute' ? 'Muted.' : 'Back on.';
      },
    },
    {
      test: /^(status|system status|how are you|report)$/i,
      run: () => api.statusLine(),
    },
    {
      test: /^(help|what can you do)\b/i,
      run: () => 'I can hold a conversation, drive this desk, keep facts you give me, read a shared window, and speak in any of five voices. Say "open the chat", "remember…", or "read my screen".',
    },
  ];

  /* ── ambient loop ────────────────────────────────────── */
  const ambient = {
    battery: null,
    online: navigator.onLine,
    lastRun: 0,
  };

  async function readBattery() {
    if (!navigator.getBattery) return null;
    try {
      const b = await navigator.getBattery();
      ambient.battery = { level: Math.round(b.level * 100), charging: b.charging };
      return ambient.battery;
    } catch (e) { return null; }
  }

  let nudgeTimer = 0;
  function maybeNudgeBattery() {
    const b = ambient.battery;
    if (!b || b.charging || b.level > 15) return;
    const today = new Date().toISOString().slice(0, 10);
    const log = store.get(K.nudges, { day: today, count: 0, seen: [] });
    if (log.day !== today) { log.day = today; log.count = 0; log.seen = []; }
    if (log.seen.includes('battery-low')) return;
    if (!nudge('Battery at ' + b.level + '%, on your lap. Plug in before the next build run.')) return;
    log.seen.push('battery-low');
    log.count += 1;
    store.set(K.nudges, log);
  }

  function nudge(text, opts) {
    const g = guard.get();
    if (g.killed || !g.nudge) return false;
    const today = new Date().toISOString().slice(0, 10);
    const log = store.get(K.nudges, { day: today, count: 0, seen: [] });
    if (log.day !== today) { log.day = today; log.count = 0; log.seen = []; }
    const cap = 3;
    if (log.count >= cap && !(opts && opts.force)) return false;
    log.count += 1;
    store.set(K.nudges, log);
    if (api.onNudge) api.onNudge(text);
    return true;
  }

  function startAmbient() {
    const tick = async () => {
      ambient.online = navigator.onLine;
      await readBattery();
      maybeNudgeBattery();
      if (api.onAmbient) api.onAmbient(ambient);
    };
    tick();
    setInterval(tick, 45000);
    window.addEventListener('online', tick);
    window.addEventListener('offline', tick);
  }

  /* ── session + handoff ───────────────────────────────── */
  let session = store.get(K.session, { id: `s${Date.now().toString(36)}`, messages: [], startedAt: Date.now() });

  function saveSession() { store.set(K.session, session); }

  function pushMessage(role, text) {
    session.messages.push({ role, text, at: Date.now() });
    if (session.messages.length > 60) session.messages = session.messages.slice(-60);
    saveSession();
  }

  function handoffPayload() {
    return {
      at: Date.now(),
      session,
      memory: mem.all().slice(0, 30),
      presence,
    };
  }

  let channel = null;
  function initChannel() {
    try {
      channel = new BroadcastChannel('ella.session');
      channel.onmessage = (ev) => {
        const msg = ev.data || {};
        if (msg.type === 'handoff' && api.onHandoff) api.onHandoff(msg.payload);
        if (msg.type === 'message' && api.onRemoteMessage) api.onRemoteMessage(msg);
      };
    } catch (e) { channel = null; }
  }

  function handoff() {
    const payload = handoffPayload();
    store.set(K.handoff, payload);
    if (channel) channel.postMessage({ type: 'handoff', payload });
    audit.log('session.handoff', `${session.messages.length} messages`);
    return payload;
  }

  function resumeIfFresh() {
    const h = store.get(K.handoff, null);
    if (!h || !h.at) return null;
    if (Date.now() - h.at > 1000 * 60 * 30) return null;
    return h;
  }

  /* ── public ──────────────────────────────────────────── */
  const api = {
    store, mem, audit, guard, settings: bset,
    presence: () => presence,
    route,
    nudge,
    ambient,
    session: () => session,
    pushMessage,
    handoff,
    resumeIfFresh,
    intent: null,

    init() {
      initChannel();
      mem.hydrate();
      startAmbient();
      if (!guard.get().killed) setPresence('idle');
      return api;
    },

    async ask(text, handlers) {
      const h = handlers || {};
      const cfg = bset.get();
      const chosen = route(text);
      if (h.onRoute) h.onRoute(chosen);
      setPresence('thinking');

      // Latency: six turns is enough continuity, and very long messages are
      // clipped — every extra token is paid for before the first word arrives.
      const history = session.messages.slice(-6).filter((m) => m && m.text).map((m) => ({
        role: m.role === 'me' ? 'user' : 'assistant',
        content: String(m.text).slice(0, 1200),
      }));

      const facts = mem.search(text, 4).map((m) => `- ${m.text}`);

      // live internet: only when the sentence asks for something fresh, or the
      // WEB switch is on ALWAYS. A failed lookup never blocks the turn.
      let webNote = '';
      const W = window.ELLA && window.ELLA.web;
      if (W && !guard.get().killed && W.shouldSearch(text)) {
        try {
          const deep = /(search|google|look\s*up|read\s*(the\s*)?(page|site|link))/i.test(String(text));
          const pack = await W.brief(text, { deep });
          if (pack.context) {
            webNote = '\n\n' + pack.context;
            audit.log('web.search', `${pack.results.length} sources · ${pack.ms}ms`);
            if (h.onWeb) h.onWeb(pack);
          } else {
            audit.log('web.search', 'no result: ' + String(pack.reason || '').slice(0, 90), { deny: true });
          }
        } catch (e) { /* internet is a bonus; the turn runs without it */ }
      }

      const messages = [
        {
          role: 'system',
          content: systemPrompt() +
            (facts.length ? `\nRelevant memories for this turn:\n${facts.join('\n')}` : '') + webNote,
        },
        ...history,
        { role: 'user', content: text },
      ];

      // offline intents run first — they are instant and always true
      for (const intent of INTENTS) {
        const m = String(text).match(intent.test);
        if (!m) continue;
        let reply;
        try { reply = intent.run(m); } catch (e) { reply = null; }
        if (reply) {
          setPresence('idle');
          if (h.onToken) h.onToken(reply);
          if (h.onDone) h.onDone({ text: reply, route: 'local', provider: 'intent' });
          return { text: reply, route: 'local', provider: 'intent' };
        }
      }

      // the Python brain first when its server is up: persona, recall, cache,
      // spend and provider fallback all live there
      const A = window.ELLA && window.ELLA.api;
      let serverWhy = '';
      if (A && cfg.preferServer !== false && (await A.probe())) {
        const controller = new AbortController();
        abortCurrent = controller;
        const stopClock = deadline(controller);
        const s0 = performance.now();
        try {
          let chars = 0;
          const out = await A.streamChat(text, {
            history,
            signal: controller.signal,
            onDelta: (piece, all) => {
              chars = (all || '').length;
              if (h.onToken) h.onToken(piece, all);
            },
            /* The server names a brain it had to skip — say it, do not swallow it. */
            onNotice: (line) => {
              if (h.onNotice) h.onNotice(line);
            },
          });
          if (out && out.text) {
            setPresence('idle');
            audit.log('chat', `server:${out.provider || 'chain'} · ${String(text).slice(0, 60)}`);
            const T = window.ELLA && window.ELLA.telemetry;
            if (T) {
              T.record({
                kind: 'llm',
                provider: 'server:' + (out.provider || 'chain'),
                model: out.model || '',
                ms: Math.round(performance.now() - s0),
                tokensIn: T.estimateTokens(text),
                tokensOut: T.estimateTokens(out.text),
                ok: true,
              });
            }
            if (h.onDone) h.onDone({ text: out.text, route: 'server', provider: out.provider || 'chain' });
            if (abortCurrent === controller) abortCurrent = null;
            return { text: out.text, route: 'server', provider: out.provider || 'chain', chars };
          }
        } catch (err) {
          // server said no (no key, network) — the local router below still answers
          serverWhy = String((err && err.message) || err).slice(0, 160);
          if (window.ELLA && window.ELLA.telemetry) {
            window.ELLA.telemetry.record({ kind: 'llm', provider: 'server', ok: false, error: String(err.message || err).slice(0, 120) });
          }
        }
        stopClock();
        if (abortCurrent === controller) abortCurrent = null;
      }

      const tryLocal = chosen === 'local' && cfg.localUrl && cfg.localModel;
      const tryCloud = chosen === 'cloud' && cfg.cloudUrl && cfg.cloudKey && cfg.cloudModel;

      const controller = new AbortController();
      abortCurrent = controller;
      const stopClock = deadline(controller);

      const run = async (which) => {
        if (which === 'local') {
          return streamOllama(cfg.localUrl, cfg.localModel, messages, h.onToken, controller.signal);
        }
        return streamOpenAI(cfg.cloudUrl, cfg.cloudKey, cfg.cloudModel, messages, h.onToken, controller.signal);
      };

      let full = '';
      let usedRoute = chosen;
      let usedProvider = null;
      let lastErr = null;
      const t0 = performance.now();

      try {
        if (tryLocal) { usedProvider = 'local'; full = await run('local'); }
        else if (tryCloud) { usedProvider = 'cloud'; full = await run('cloud'); }
      } catch (err) {
        lastErr = err;
        if (h.onError) h.onError(err);
        // fall through to the other side of the router once
        try {
          if (usedProvider === 'local' && cfg.cloudUrl && cfg.cloudKey) {
            usedProvider = 'cloud'; usedRoute = 'cloud';
            full = await run('cloud');
          } else if (usedProvider === 'cloud' && cfg.localUrl && cfg.localModel) {
            usedProvider = 'local'; usedRoute = 'local';
            full = await run('local');
          }
        } catch (err2) {
          lastErr = err2;
          if (h.onError) h.onError(err2);
          full = '';
        }
      }

      if (!full) {
        const anyModel = (cfg.localUrl && cfg.localModel) || (cfg.cloudUrl && cfg.cloudKey);
        // A reached server answered with a reason (bad key, model gone, no key at
        // all). That reason is what the person needs; the generic hint hides it.
        const refused = !!serverWhy
          && !/failed to fetch|load failed|network ?error|aborterror|timeout|timed out|offline/i.test(serverWhy);
        if (refused) {
          const said = serverWhy.replace(/\s+/g, ' ').replace(/[.\s]+$/, '').slice(0, 220);
          full = `My brain refused this turn: ${said}. `
            + 'Open the gear → KEYS, press Test on that key and check the model name is one your key can actually use.';
        } else if (!anyModel) {
          full = 'No model is connected yet, so I am running on intent rules only. '
            + (serverWhy ? `The server said: ${serverWhy}. ` : '')
            + 'Open the gear → KEYS and paste a brain key (Claude, OpenAI or Gemini) — it is saved on this machine and works at once.';
        } else if (usedRoute === 'cloud') {
          const why = lastErr ? ` (${String(lastErr.message || lastErr).slice(0, 90)})` : '';
          full = `My cloud endpoint (${cloudBase(cfg.cloudUrl)}) did not answer${why} — check the key and model name in the brain panel.`;
        } else {
          const why = lastErr ? ` (${String(lastErr.message || lastErr).slice(0, 90)})` : '';
          full = `Nothing answered at ${cfg.localUrl}${why} — is Ollama running, ${cfg.localModel} pulled, and OLLAMA_ORIGINS allowing ${location.origin}?`;
        }
        usedProvider = 'offline';
        if (h.onToken) h.onToken(full);
      }

      setPresence('idle');
      audit.log('chat', `${usedProvider || 'none'} · ${String(text).slice(0, 60)}`);
      const T = window.ELLA && window.ELLA.telemetry;
      if (T) {
        T.record({
          kind: 'llm',
          provider: usedProvider === 'local' ? 'ollama' : (usedProvider || 'none'),
          model: usedRoute === 'local' ? cfg.localModel : cloudModel(cfg.cloudUrl, cfg.cloudModel),
          ms: Math.round(performance.now() - t0),
          tokensIn: T.estimateTokens(messages.map((m) => (typeof m.content === 'string' ? m.content : '')).join(' ')),
          tokensOut: T.estimateTokens(full),
          ok: usedProvider !== 'offline',
        });
      }
      if (h.onDone) h.onDone({ text: full, route: usedRoute, provider: usedProvider });
      stopClock();
      if (abortCurrent === controller) abortCurrent = null;
      return { text: full, route: usedRoute, provider: usedProvider };
    },

    stop() {
      if (abortCurrent) { try { abortCurrent.abort(); } catch (e) { /* ignore */ } abortCurrent = null; }
    },

    askImage,
    setPresence,

    async test() {
      const cfg = bset.get();
      const out = { local: 'not configured', cloud: 'not configured' };
      if (cfg.localUrl) {
        try {
          const res = await fetch(`${cfg.localUrl.replace(/\/$/, '')}/api/tags`, { signal: AbortSignal.timeout(3500) });
          if (res.ok) {
            const json = await res.json();
            const names = (json.models || []).map((m) => m.name);
            out.local = names.length
              ? `up · ${names.length} models${names.includes(cfg.localModel) ? ` · ${cfg.localModel} ready` : ` · ${cfg.localModel} not pulled`}`
              : 'up · no models pulled';
          } else out.local = `error ${res.status}`;
        } catch (e) { out.local = 'unreachable'; }
      }
      if (cfg.cloudUrl && cfg.cloudKey) {
        try {
          const res = await fetch(`${cloudBase(cfg.cloudUrl)}/models`, {
            headers: { authorization: `Bearer ${cfg.cloudKey}` },
            signal: AbortSignal.timeout(6000),
          });
          out.cloud = res.ok ? 'reachable · key accepted' : `error ${res.status}`;
        } catch (e) { out.cloud = 'unreachable'; }
      }
      return out;
    },

    statusLine() {
      const b = ambient.battery;
      const v = window.ELLA.voice;
      const bits = [
        `presence ${presence}`,
        v ? `voice ${v.providerLabel(v.settings.provider)}` : null,
        b ? `battery ${b.level}%${b.charging ? ' charging' : ''}` : null,
        ambient.online ? 'online' : 'offline',
        `${mem.all().length} memories`,
      ].filter(Boolean);
      return bits.join(' · ') + '.';
    },

    memoryContext(text) { return mem.search(text, 4); },

    /* send a message to other open tabs (phone / second window) */
    broadcast(text) {
      if (!channel) return false;
      channel.postMessage({ type: 'message', text, at: Date.now() });
      return true;
    },
  };

  window.ELLA = window.ELLA || {};
  window.ELLA.brain = api;
  window.ELLA.store = store;
})();
