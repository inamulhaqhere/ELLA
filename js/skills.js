/* ELLA · skills — the parts of your real life she can touch: calendar, GitHub,
   Spotify, and mail. Read-first; anything that writes asks you first. */
(function () {
  'use strict';

  const K = 'ella.skills.v1';

  function cfg() {
    try { return Object.assign({ ghRepo: '', ghToken: '', ics: '', spotify: '' }, JSON.parse(localStorage.getItem(K)) || {}); }
    catch (e) { return { ghRepo: '', ghToken: '', ics: '', spotify: '' }; }
  }
  function save(patch) {
    try { localStorage.setItem(K, JSON.stringify(Object.assign(cfg(), patch))); } catch (e) { /* ignore */ }
  }

  const withTimeout = (p, ms) => Promise.race([p, new Promise((_, rej) => setTimeout(() => rej(new Error('timeout')), ms))]);

  /* ── calendar: an .ics feed, nothing invented ─────────── */
  function unfold(ics) {
    return String(ics || '').replace(/\r\n[ \t]/g, '').replace(/\n[ \t]/g, '');
  }

  function parseIcs(text, from) {
    const body = unfold(text);
    const blocks = body.split('BEGIN:VEVENT').slice(1);
    const now = from || Date.now();
    const out = [];
    for (const b of blocks) {
      const get = (k) => {
        const m = b.match(new RegExp(`^${k}[^:\\r\\n]*:(.+)$`, 'm'));
        return m ? m[1].trim() : '';
      };
      const summary = get('SUMMARY').replace(/\\,/g, ',').replace(/\\n/g, ' ');
      const dt = get('DTSTART');
      const end = get('DTEND');
      let at = parseIcsDate(dt);
      if (!summary || !at) continue;
      if (at > now) out.push({ summary, at, end: parseIcsDate(end) });
    }
    return out.sort((a, b) => a.at - b.at);
  }

  function parseIcsDate(v) {
    if (!v) return 0;
    const m = String(v).match(/^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})(Z)?)?$/);
    if (!m) return 0;
    const [, y, mo, d, h = '00', mi = '00', s = '00', z] = m;
    if (!h && !m[4]) return new Date(+y, +mo - 1, +d, 0, 0, 0).getTime();
    if (z) return Date.UTC(+y, +mo - 1, +d, +h, +mi, +s);
    return new Date(+y, +mo - 1, +d, +h, +mi, +s).getTime();
  }

  async function calendar(limit) {
    const c = cfg();
    if (!c.ics) return { ok: false, error: 'Add your calendar .ics link in SKILLS.' };
    try {
      const res = await withTimeout(fetch(c.ics, { cache: 'no-store' }), 9000);
      if (!res.ok) throw new Error(`calendar ${res.status}`);
      const text = await res.text();
      const events = parseIcs(text).slice(0, limit || 5);
      if (!events.length) return { ok: true, text: 'Nothing on your calendar ahead.', events: [] };
      const lines = events.map((e) => `${when(e.at)} — ${e.summary}`);
      return { ok: true, text: `Next up: ${lines.join('; ')}.`, events };
    } catch (err) {
      return { ok: false, error: `Calendar fetch failed: ${err.message || err}` };
    }
  }

  function when(ts) {
    const d = new Date(ts), n = new Date();
    const sameDay = d.toDateString() === n.toDateString();
    const tomorrow = new Date(n.getTime() + 864e5).toDateString() === d.toDateString();
    const time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    if (sameDay) return `today ${time}`;
    if (tomorrow) return `tomorrow ${time}`;
    return `${d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' })} ${time}`;
  }

  /* ── github: read-only, a token with repo scope ───────── */
  async function github() {
    const c = cfg();
    if (!c.ghToken || !c.ghRepo) return { ok: false, error: 'Add a GitHub token and repo (owner/name) in SKILLS.' };
    const headers = { Authorization: `Bearer ${c.ghToken}`, Accept: 'application/vnd.github+json' };
    try {
      const [prs, issues] = await Promise.all([
        withTimeout(fetch(`https://api.github.com/repos/${c.ghRepo}/pulls?state=open&per_page=5`, { headers }), 9000),
        withTimeout(fetch(`https://api.github.com/repos/${c.ghRepo}/issues?state=open&per_page=5`, { headers }), 9000),
      ]);
      if (!prs.ok) throw new Error(`github ${prs.status}`);
      const p = await prs.json();
      const i = issues.ok ? (await issues.json()).filter((x) => !x.pull_request) : [];
      const bits = [];
      if (p.length) bits.push(`${p.length} open pull request${p.length === 1 ? '' : 's'}: ${p.map((x) => `#${x.number} ${x.title}`).join('; ')}`);
      if (i.length) bits.push(`${i.length} open issue${i.length === 1 ? '' : 's'}: ${i.map((x) => `#${x.number} ${x.title}`).join('; ')}`);
      return { ok: true, text: bits.join('. ') + (bits.length ? '.' : `Nothing open on ${c.ghRepo}.`), prs: p, issues: i };
    } catch (err) {
      return { ok: false, error: `GitHub failed: ${err.message || err}` };
    }
  }

  /* ── spotify: needs a user token for playback ─────────── */
  async function spotify(action) {
    const c = cfg();
    if (!c.spotify) return { ok: false, error: 'Paste a Spotify access token in SKILLS.' };
    const headers = { Authorization: `Bearer ${c.spotify}` };
    try {
      if (action === 'play' || action === 'pause') {
        const res = await withTimeout(fetch(`https://api.spotify.com/v1/me/player/${action}`, { method: 'PUT', headers }), 9000);
        if (res.status === 401) throw new Error('token expired — paste a fresh one');
        return { ok: true, text: action === 'play' ? 'Playing.' : 'Paused.' };
      }
      const res = await withTimeout(fetch('https://api.spotify.com/v1/me/player/currently-playing', { headers }), 9000);
      if (res.status === 204) return { ok: true, text: 'Nothing playing right now.' };
      if (!res.ok) throw new Error(res.status === 401 ? 'token expired — paste a fresh one' : `spotify ${res.status}`);
      const j = await res.json();
      if (!j || !j.item) return { ok: true, text: 'Nothing playing right now.' };
      const artist = (j.item.artists || []).map((a) => a.name).join(', ');
      return { ok: true, text: `Playing ${j.item.name} by ${artist}.` };
    } catch (err) {
      return { ok: false, error: `Spotify failed: ${err.message || err}` };
    }
  }

  /* ── mail: compose, never send by itself ─────────────── */
  function email(to, subject) {
    const url = `mailto:${encodeURIComponent(to || '')}?subject=${encodeURIComponent(subject || '')}`;
    window.location.href = url;
    return { ok: true, text: 'Opened a draft in your mail app. I never send it for you.' };
  }

  /* ── voice/text intent: only when the words are clearly about a skill ── */
  async function answer(text) {
    const t = String(text || '').toLowerCase();
    if (/\b(calendar|schedule|meeting|meetings|appointment)\b/.test(t) && /\b(what|when|next|today|tomorrow|any)\b/.test(t)) {
      return (await calendar()).text || (await calendar()).error;
    }
    if (/\b(pull request|pull requests|prs?|github|issues?)\b/.test(t) && /\b(open|waiting|review|any|status)\b/.test(t)) {
      const r = await github();
      return r.text || r.error;
    }
    if (/\b(spotify|what.{0,12}playing|pause the music|resume the music)\b/.test(t)) {
      if (/\bpause\b/.test(t)) return (await spotify('pause')).text;
      if (/\b(play|resume)\b/.test(t)) return (await spotify('play')).text;
      const r = await spotify();
      return r.text || r.error;
    }
    return null;
  }

  window.ELLA = window.ELLA || {};
  window.ELLA.skills = { cfg, save, calendar, github, spotify, email, answer, parseIcs };
})();
