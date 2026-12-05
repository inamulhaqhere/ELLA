/* ELLA · web — live internet from the browser: search, read a page, and a
   briefing block the brain injects into the prompt.

   Both sources are CORS-open with no key (Wikipedia `origin=*`, DuckDuckGo
   instant answers), so this works on the deployed static app where the Python
   server is not present. Page reading tries the page itself and falls back to
   the r.jina.ai reader, which answers with CORS headers.

   Nothing here throws: every call resolves to { ok, ... } or { ok:false, reason }.
*/
(function () {
  'use strict';
  const K = 'ella.web.v1';
  const DEFAULTS = { mode: 'auto', results: 4, timeout: 7000, readChars: 3500 };
  const CACHE_MS = 5 * 60 * 1000;

  function store() {
    try {
      return localStorage.getItem(K) ? JSON.parse(localStorage.getItem(K)) : {};
    } catch (_) {
      return {};
    }
  }

  let cfg = { ...DEFAULTS, ...store() };

  function settings(patch) {
    cfg = { ...cfg, ...(patch || {}) };
    try { localStorage.setItem(K, JSON.stringify(cfg)); } catch (_) {}
    return cfg;
  }

  const memo = new Map();
  function memoGet(key) {
    const hit = memo.get(key);
    if (!hit || Date.now() - hit.at > CACHE_MS) return null;
    return hit.value;
  }
  function memoPut(key, value) { memo.set(key, { at: Date.now(), value }); return value; }

  async function timed(url, ms) {
    const ac = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const t = setTimeout(() => ac && ac.abort(), ms || cfg.timeout);
    try {
      const res = await fetch(url, { signal: ac && ac.signal, cache: 'no-store' });
      if (!res.ok) throw new Error('http ' + res.status);
      return await res.json();
    } finally {
      clearTimeout(t);
    }
  }

  /* ── search ─────────────────────────────────────────────── */
  function wiki(query) {
    const u = 'https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch=' +
      encodeURIComponent(query) + '&srlimit=' + cfg.results + '&format=json&origin=*';
    return timed(u).then((j) => {
      const rows = (j && j.query && j.query.search) || [];
      return rows.map((r) => ({
        title: r.title,
        url: 'https://en.wikipedia.org/wiki/' + encodeURIComponent(String(r.title).replace(/ /g, '_')),
        snippet: String(r.snippet || '').replace(/<[^>]+>/g, '').slice(0, 240),
        source: 'wikipedia',
      }));
    });
  }

  function ddg(query) {
    const u = 'https://api.duckduckgo.com/?q=' + encodeURIComponent(query) +
      '&format=json&no_html=1&skip_disambig=1';
    return timed(u).then((j) => {
      const out = [];
      if (j && j.AbstractText) {
        out.push({
          title: j.Heading || 'answer',
          url: j.AbstractURL || ('https://duckduckgo.com/?q=' + encodeURIComponent(query)),
          snippet: String(j.AbstractText).slice(0, 400),
          source: 'duckduckgo',
        });
      }
      const walk = (list) => {
        for (const t of list || []) {
          if (t.Text && t.FirstURL) out.push({ title: t.Text.slice(0, 80), url: t.FirstURL, snippet: t.Text.slice(0, 240), source: 'duckduckgo' });
          if (t.Topics) walk(t.Topics);
        }
      };
      walk(j && j.RelatedTopics);
      return out;
    });
  }

  async function search(query, opts) {
    const q = String(query || '').trim().slice(0, 300);
    if (!q) return { ok: false, reason: 'empty query', results: [] };
    const o = { ...cfg, ...(opts || {}) };
    const key = 'q:' + q.toLowerCase();
    const cached = memoGet(key);
    if (cached) return cached;
    const t0 = Date.now();
    const settled = await Promise.allSettled([wiki(q), ddg(q)]);
    const rows = [];
    for (const s of settled) if (s.status === 'fulfilled') rows.push(...s.value);
    const seen = new Set();
    const results = [];
    for (const r of rows) {
      const id = (r.url || '').toLowerCase();
      if (!id || seen.has(id)) continue;
      seen.add(id);
      results.push(r);
      if (results.length >= o.results) break;
    }
    const value = { ok: results.length > 0, query: q, results, ms: Date.now() - t0 };
    if (!value.ok) value.reason = settled.every((s) => s.status === 'rejected')
      ? 'search unreachable: ' + String(settled[0].reason && settled[0].reason.message).slice(0, 120)
      : 'nothing found';
    return memoPut(key, value);
  }

  /* ── read one page as text ──────────────────────────────── */
  function tags(raw) {
    return String(raw || '')
      .replace(/<(script|style|noscript|template|svg)[\s\S]*?<\/\1>/gi, ' ')
      .replace(/<[^>]+>/g, ' ')
      .replace(/&nbsp;/g, ' ')
      .replace(/&amp;/g, '&')
      .replace(/&lt;/g, '<')
      .replace(/&gt;/g, '>')
      .replace(/&quot;/g, '"')
      .replace(/&#39;/g, "'")
      .replace(/\s+/g, ' ')
      .trim();
  }

  async function read(url, opts) {
    const target = String(url || '');
    if (!/^https?:\/\//i.test(target)) return { ok: false, reason: 'only http(s) URLs' };
    const o = { ...cfg, ...(opts || {}) };
    const key = 'u:' + target;
    const cached = memoGet(key);
    if (cached) return cached;
    const t0 = Date.now();
    let note = '';
    try {
      const ac = new AbortController();
      const t = setTimeout(() => ac.abort(), o.timeout);
      let res;
      try {
        res = await fetch(target, { signal: ac.signal, cache: 'no-store' });
      } finally {
        clearTimeout(t);
      }
      if (!res.ok) throw new Error('http ' + res.status);
      const text = tags(await res.text()).slice(0, o.readChars);
      if (text.length > 200) return memoPut(key, { ok: true, url: target, text, ms: Date.now() - t0 });
      note = 'thin page';
    } catch (err) {
      note = 'direct read blocked (' + String(err.message || err).slice(0, 60) + '), used reader';
    }
    try {
      const ac = new AbortController();
      const t = setTimeout(() => ac.abort(), o.timeout + 4000);
      let res;
      try {
        res = await fetch('https://r.jina.ai/' + target, { signal: ac.signal, cache: 'no-store' });
      } finally {
        clearTimeout(t);
      }
      if (!res.ok) throw new Error('reader http ' + res.status);
      const text = String(await res.text()).replace(/\s+/g, ' ').trim().slice(0, o.readChars);
      return memoPut(key, { ok: text.length > 0, url: target, text, note, ms: Date.now() - t0 });
    } catch (err2) {
      return { ok: false, url: target, reason: note + '; reader ' + String(err2.message || err2).slice(0, 80) };
    }
  }

  /* ── the block the brain pastes into the prompt ─────────── */
  function asContext(pack) {
    if (!pack || !pack.ok) return '';
    const lines = pack.results.map((r, i) => `[${i + 1}] ${r.title} — ${r.url}\n${r.snippet}`);
    return 'Live web results for the owner\'s question (cite as [1], [2] … and say when they are thin):\n' +
      lines.join('\n') + (pack.read ? `\n\nPage read [1]: ${pack.read.slice(0, 1500)}` : '');
  }

  async function brief(query, opts) {
    const o = { ...cfg, ...(opts || {}) };
    const pack = await search(query, o);
    if (!pack.ok) return { ...pack, context: '' };
    let read = '';
    if (o.deep && pack.results[0]) {
      const page = await read(pack.results[0].url, { readChars: 2500 });
      if (page.ok) read = page.text;
    }
    const out = { ...pack, read };
    out.context = asContext(out);
    return out;
  }

  /* ── does this turn need the internet? ──────────────────── */
  const FRESH = /(search|google|look\s*up|internet|web\s*(search|page)|latest|newest|today|tomorrow|yesterday|tonight|news|current|right\s*now|just\s*now|price|rate|score|weather|stock|release|launch|update|version|who\s*(is|was)|what\s*is|how\s*much|how\s*many|tell\s*me\s*about|kitna|kitne|kaun|kya\s*hai|abhi|taza|aaj|khabar|bhav)/i;
  function needs(text) {
    const t = String(text || '');
    if (t.length < 4) return false;
    if (/^(hi|hey|hello|salam|thanks|thank you|ok|okay|yes|no|haan|nahi)\b/i.test(t.trim())) return false;
    return FRESH.test(t);
  }

  function shouldSearch(text) {
    if (cfg.mode === 'off') return false;
    if (cfg.mode === 'always') return true;
    return needs(text);
  }

  window.ELLA = window.ELLA || {};
  window.ELLA.web = {
    settings: () => ({ ...cfg }),
    save: settings,
    needs,
    shouldSearch,
    search,
    read,
    brief,
    asContext,
  };
})();
