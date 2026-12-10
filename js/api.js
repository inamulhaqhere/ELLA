/* ELLA · api — the one client the classic app uses to reach the Python brain.

   Same origin when the app is served by `server/app.py` (npm start), a plain
   static server otherwise, so `probe()` decides: server online → chat, recall,
   voice and state all come from the Python side; offline → the local brain and
   the Node bridge keep working exactly as before. Never throws at load time.
*/
(function () {
  'use strict';
  const K = 'ella.api.v1';
  const DEFAULTS = { base: '', token: '', preferServer: true, sync: true };
  const PROBE_MS = 1500;
  const PROBE_TTL = 20000;

  let cache = null;
  let probedAt = 0;
  let online = false;
  let probing = null;

  function read() {
    try {
      return { ...DEFAULTS, ...(JSON.parse(localStorage.getItem(K) || '{}') || {}) };
    } catch (_) {
      return { ...DEFAULTS };
    }
  }

  function config(patch) {
    const next = { ...read(), ...(patch || {}) };
    try { localStorage.setItem(K, JSON.stringify(next)); } catch (_) {}
    cache = next; probedAt = 0; probing = null;
    return next;
  }

  function base() {
    const c = cache || (cache = read());
    if (c.base) return String(c.base).replace(/\/+$/, '');
    if (typeof location !== 'undefined' && /^https?:/.test(location.protocol)) return location.origin;
    return 'http://127.0.0.1:8000';
  }

  function headers(extra) {
    const c = cache || (cache = read());
    const h = { 'Content-Type': 'application/json', ...(extra || {}) };
    if (c.token) h.Authorization = 'Bearer ' + c.token;
    return h;
  }

  async function probe(force) {
    if (!force && Date.now() - probedAt < PROBE_TTL) return online;
    if (probing) return probing;
    probing = (async () => {
      const ac = typeof AbortController !== 'undefined' ? new AbortController() : null;
      const t = setTimeout(() => ac && ac.abort(), PROBE_MS);
      try {
        const r = await fetch(base() + '/healthz', { method: 'GET', signal: ac && ac.signal, cache: 'no-store' });
        online = r.ok;
      } catch (_) {
        online = false;
      } finally {
        clearTimeout(t);
        probedAt = Date.now();
        probing = null;
      }
      return online;
    })();
    return probing;
  }

  async function call(path, opts) {
    const o = opts || {};
    const ac = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const timer = o.timeout ? setTimeout(() => ac && ac.abort(), o.timeout) : null;
    try {
      const res = await fetch(base() + path, {
        method: o.method || 'GET',
        headers: headers(o.headers),
        body: o.body === undefined ? undefined : JSON.stringify(o.body),
        signal: o.signal || (ac && ac.signal),
        cache: 'no-store',
      });
      const text = await res.text();
      let data = null;
      try { data = text ? JSON.parse(text) : null; } catch (_) { data = { raw: text }; }
      if (!res.ok) {
        const err = new Error((data && (data.error || data.detail)) || (path + ' ' + res.status));
        err.status = res.status;
        err.data = data;
        throw err;
      }
      return data;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  /* One answer, whole. Server does persona, recall, cache, spend, health. */
  async function chat(text, opts) {
    const o = opts || {};
    return call('/api/chat', {
      method: 'POST',
      timeout: o.timeout || 90000,
      signal: o.signal,
      body: {
        text,
        history: o.history || [],
        provider: o.provider || null,
        temperature: o.temperature == null ? 0.6 : o.temperature,
        use_cache: o.useCache !== false,
        use_recall: o.useRecall !== false,
      },
    });
  }

  /* The same turn, streamed. onDelta(piece) as it arrives; resolves with the summary. */
  async function streamChat(text, opts) {
    const o = opts || {};
    const res = await fetch(base() + '/api/chat/stream', {
      method: 'POST',
      headers: headers({ Accept: 'text/event-stream' }),
      body: JSON.stringify({
        text,
        history: o.history || [],
        temperature: o.temperature == null ? 0.6 : o.temperature,
        use_cache: o.useCache !== false,
        use_recall: o.useRecall !== false,
      }),
      signal: o.signal,
    });
    if (!res.ok || !res.body) {
      const detail = await res.text().catch(() => '');
      const err = new Error('stream ' + res.status + ' ' + detail.slice(0, 160));
      err.status = res.status;
      throw err;
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    let full = '';
    let done = {};
    let notice = '';
    for (;;) {
      const { value, done: end } = await reader.read();
      if (end) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split('\n');
      buf = lines.pop();
      for (const line of lines) {
        const s = line.trim();
        if (!s.startsWith('data:')) continue;
        const payload = s.slice(5).trim();
        if (payload === '[DONE]') continue;
        let ev = null;
        try { ev = JSON.parse(payload); } catch (_) { continue; }
        if (ev.error) {
          const err = new Error(ev.error);
          err.data = ev;
          throw err;
        }
        if (ev.notice && !ev.delta && !ev.done) {
          /* Said before the answer: this turn is not starting on the brain that
             just failed. It reaches the ear through onNotice, not the reply. */
          notice = ev.notice;
          if (o.onNotice) o.onNotice(ev.notice);
          continue;
        }
        if (ev.delta) {
          full += ev.delta;
          if (o.onDelta) o.onDelta(ev.delta, full);
        }
        if (ev.provider || ev.cached) done = ev;
      }
    }
    return { text: full, ...done, notice: done.notice || notice };
  }

  /* Honest server numbers: usage measured, remaining only when a vendor sent it. */
  async function status() {
    try {
      return await call('/api/ops/status', { timeout: 6000 });
    } catch (e) {
      return null;
    }
  }

  /* Server-side state: desk layout, settings, memory mirror. */
  async function kvGet(ns, key) {
    try {
      const out = await call('/api/state/' + ns + '/' + encodeURIComponent(key), { timeout: 4000 });
      return out.value;
    } catch (e) {
      return e.status === 404 ? null : undefined;
    }
  }

  async function kvPut(ns, key, value) {
    try {
      await call('/api/state/' + ns + '/' + encodeURIComponent(key), {
        method: 'PUT', body: { value }, timeout: 6000,
      });
      return true;
    } catch (_) {
      return false;
    }
  }

  async function kvAll(ns) {
    try {
      const out = await call('/api/state/' + ns, { timeout: 4000 });
      const keys = {};
      Object.keys(out.keys || {}).forEach((k) => { keys[k] = out.keys[k].value; });
      return keys;
    } catch (_) {
      return null;
    }
  }

  /* Voice from the server's key chain (ElevenLabs → MiniMax), mp3 bytes. */
  /* prosody: per-clause delivery {pace, pitch, intensity, breath, voice} from
     js/voice.js. The server folds it into the mood preset; without it every
     clause of a reply is read in exactly the same tone. */
  async function tts(text, style, prosody) {
    const p = prosody || {};
    const res = await fetch(base() + '/api/tts', {
      method: 'POST',
      headers: headers(),
      body: JSON.stringify({
        text, style: style || 'night',
        pace: Number.isFinite(p.pace) ? p.pace : 1,
        // js/voice.js carries pitch in semitones now (CLAUSE_PITCH, -6..6);
        // the server's Delivery.pitch is read in the same unit, so it goes out
        // as it is. This used to multiply by six for a -1..1 ratio, which turned
        // a question's 1.2-semitone lift into six — a fourth, then clamped.
        pitch: Number.isFinite(p.pitch) ? Math.max(-6, Math.min(6, p.pitch)) : 0,
        intensity: Number.isFinite(p.intensity) ? p.intensity : null,
        breath: Number.isFinite(p.breath) ? p.breath : 0,
        voice: p.voice || '',
        emotion: p.emotion || '',
        previous: String(p.previous || '').slice(0, 600),
        next: String(p.next || '').slice(0, 600),
      }),
    });
    if (!res.ok) throw new Error('tts ' + res.status);
    return { blob: await res.blob(), provider: res.headers.get('X-Ella-Provider') || 'server' };
  }

  async function persona() {
    try { return await call('/api/persona', { timeout: 4000 }); } catch (_) { return null; }
  }

  /* Speech in. Sends the recorded bytes, never a credentials-bearing URL. */
  async function stt(blob, language) {
    const res = await fetch(base() + '/api/stt?language=' + encodeURIComponent(language || ''), {
      method: 'POST',
      headers: { ...headers(), 'content-type': blob.type || 'audio/webm' },
      body: blob,
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail || ('stt ' + res.status));
    }
    return await res.json();
  }

  /* One clause at a time, so the first words are spoken while the rest renders. */
  async function ttsStream(text, style, onClause) {
    const res = await fetch(base() + '/api/tts/stream?text=' + encodeURIComponent(text) +
      '&style=' + encodeURIComponent(style || 'night'), { headers: headers() });
    if (!res.ok) throw new Error('tts stream ' + res.status);
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    const out = [];
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let nl;
      while ((nl = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (!line) continue;
        let item = null;
        try { item = JSON.parse(line); } catch (_) { continue; }
        if (item.audio) {
          const bytes = Uint8Array.from(atob(item.audio), (c) => c.charCodeAt(0));
          const blob = new Blob([bytes], { type: item.mime || 'audio/mpeg' });
          out.push({ blob, provider: item.provider, clause: item.clause });
          if (item.cut) out.cut = true;
          if (onClause) { try { onClause(out[out.length - 1]); } catch (_) {} }
        }
      }
    }
    return out;
  }

  async function pairNew(scopes) {
    return await call('/api/pair/new?scopes=' + encodeURIComponent(scopes || 'read,write'), { method: 'POST' });
  }

  async function pair(code, name) {
    const out = await call('/api/pair', {
      method: 'POST', body: { code, name: name || 'phone' }, timeout: 8000,
    });
    if (out && out.token) config({ token: out.token });
    return out;
  }

  async function sttStatus() { try { return await call('/api/stt/status'); } catch (_) { return null; } }
  async function budget() { try { return await call('/api/ops/budget'); } catch (_) { return null; } }
  async function audit(limit) { try { return await call('/api/audit?limit=' + (limit || 40)); } catch (_) { return null; } }
  async function backup(label) {
    return await call('/api/db/backup?label=' + encodeURIComponent(label || 'manual'), { method: 'POST' });
  }
  async function backups() { return await call('/api/db/backups'); }
  async function branch(history, at, label) {
    return await call('/api/branch', { method: 'POST', body: { session: 'main', history, at, label } });
  }
  async function tools(text, approve) {
    return await call('/api/tools/run', {
      method: 'POST', body: { text, approve: !!approve, session: 'main' }, timeout: 60000,
    });
  }
  async function vecStatus() { try { return await call('/api/vec/status'); } catch (_) { return null; } }

  window.ELLA = window.ELLA || {};
  window.ELLA.api = {
    config, probe, call, chat, streamChat, kvGet, kvPut, kvAll, tts, persona,
    stt, sttStatus, ttsStream, pairNew, pair, budget, audit, backup, backups,
    branch, tools, vecStatus, status,
    base: () => base(),
    get online() { return online; },
  };

  if (typeof window !== 'undefined') {
    setTimeout(() => { probe().catch(() => {}); }, 400);
    window.addEventListener('online', () => probe(true).catch(() => {}));
  }
})();
