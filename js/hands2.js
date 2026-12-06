/* ELLA · hands2 — the client half of the second pair of hands.

   bridge/extra.js can send a WhatsApp message, draft a mail, fill a form, open an
   app, search files, read the clipboard, OCR a screenshot, click a button by its
   words, and push her own source as a pull request. This module is the part that
   decides *whether* she may, records what she did, and puts it on screen:

     rules     per-action policy — auto, ask, deny (yours, remembered)
     undo      the stack of everything reversible, with a button each
     cost      a daily spend ceiling, checked before a cloud call
     schedule  a message or a brief queued for a time
     meeting   a transcript that ends in notes and action items
     digest    "what happened today", from the audit she already keeps

   Every call still goes through ELLA.bridge.act, so the guardrails, the audit
   and the kill switch keep working: this module adds policy on top, it does not
   go around the door. */
(function () {
  'use strict';
  const ELLA = window.ELLA = window.ELLA || {};

  const K = {
    rules: 'ella.rules.v1',
    undo: 'ella.undo.v1',
    cost: 'ella.cost.v1',
    sched: 'ella.sched.v1',
    contacts: 'ella.contacts.v1',
    meeting: 'ella.meeting.v1',
  };

  const DEFAULTS = {
    read: 'auto',
    shell: 'ask',
    clipboard: 'ask',
    whatsapp: 'auto',
    'whatsapp.send': 'ask',
    gmail: 'auto',
    'gmail.draft': 'ask',
    browser: 'auto',
    form: 'ask',
    find: 'auto',
    apps: 'auto',
    'apps.close': 'ask',
    ocr: 'auto',
    calendar: 'ask',
    repo: 'ask',
    ax: 'auto',
  };

  function load(key, def) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : def;
    } catch (e) { return def; }
  }
  function save(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* full disk, not our problem now */ }
    return value;
  }

  const rules = load(K.rules, {});
  const undoStack = load(K.undo, []);
  const costBook = load(K.cost, { day: '', usd: 0, cap: 2 });
  const queue = load(K.sched, []);
  const contacts = load(K.contacts, {});

  let say = (t) => console.log('[hands2]', t);
  let toast = () => {};
  let refresh = () => {};

  /* ── policy ─────────────────────────────────────────── */
  function ruleKey(action, args) {
    const a = String((args || {}).act || '');
    const exact = a ? `${action}.${a}` : action;
    if (rules[exact]) return exact;
    if (rules[action]) return action;
    return exact;
  }

  function decision(action, args) {
    const key = ruleKey(action, args);
    const policy = rules[key] || DEFAULTS[key] || DEFAULTS[action] || 'ask';
    return { key, policy };
  }

  async function act(action, args) {
    const d = decision(action, args);
    if (d.policy === 'deny') return { ok: false, error: `your rule for ${d.key} is deny` };
    if (d.policy === 'ask') {
      const what = describe(action, args);
      const yes = typeof window.confirm === 'function'
        ? window.confirm(`ELLA wants to: ${what}\n\nAllow this once?`)
        : false;
      if (!yes) return { ok: false, error: 'you said no', asked: true };
    }
    const bridge = ELLA.bridge;
    if (!bridge) return { ok: false, error: 'bridge module not loaded' };
    const r = await bridge.act(action, args);
    if (r.ok && r.result && r.result.undoId) pushUndo(r.result.undoId, action, describe(action, args));
    if (r.ok && (action === 'whatsapp' || action === 'gmail' || action === 'form' || action === 'repo')) {
      const res = r.result || {};
      if (res.sent) say(`sent to ${res.with}`);
      else if (res.drafted) say(`draft ready for ${res.to}`);
      else if (res.needsConfirm) say(res.note || 'waiting for you to confirm');
      else if (res.pr) say(`pull request ${res.number}: ${res.pr}`);
      else if (res.submitted) say(`submitted (${res.button})`);
    }
    refresh();
    return r;
  }

  function describe(action, args) {
    const a = args || {};
    if (action === 'whatsapp') return a.act === 'send' ? `message ${a.to} on WhatsApp` : `read WhatsApp${a.to ? ` (${a.to})` : ''}`;
    if (action === 'gmail') return a.act === 'draft' ? `draft a mail to ${a.to}` : `read Gmail`;
    if (action === 'form') return `fill a form${a.submit ? ' and submit it' : ''}`;
    if (action === 'apps') return `${a.act || 'list'} ${a.name || ''}`.trim();
    if (action === 'find') return `search files for "${a.q}"`;
    if (action === 'clipboard') return a.act === 'write' ? 'write to the clipboard' : 'read the clipboard';
    if (action === 'ocr') return `read text from ${a.path}`;
    if (action === 'ax') return `${a.act || 'find'} "${a.text}" in Chrome`;
    if (action === 'repo') return `${a.act || 'status'} in her repository`;
    return `${action} ${JSON.stringify(a).slice(0, 60)}`;
  }

  function setRule(key, policy) {
    rules[key] = policy;
    save(K.rules, rules);
    refresh();
  }

  /* ── undo ───────────────────────────────────────────── */
  function pushUndo(id, action, detail) {
    undoStack.unshift({ id, action, detail, at: Date.now() });
    while (undoStack.length > 30) undoStack.pop();
    save(K.undo, undoStack);
    refresh();
  }

  async function revert(id) {
    const bridge = ELLA.bridge;
    if (!bridge) return { ok: false, error: 'bridge module not loaded' };
    const r = await bridge.act('undo', { id });
    if (r.ok) {
      const i = undoStack.findIndex((u) => u.id === id);
      if (i >= 0) undoStack.splice(i, 1);
      save(K.undo, undoStack);
      say('reverted');
      refresh();
    }
    return r;
  }

  /* ── cost guard ─────────────────────────────────────── */
  const today = () => new Date().toISOString().slice(0, 10);

  /* A token count is not visible from here, so this is an estimate from the
     characters that went in and came back, priced for a mid-tier model. It is a
     ceiling, not an invoice — the labels say so. */
  function estimate(chars) {
    return (Number(chars) || 0) * 0.0000009;
  }

  function charge(chars) {
    if (costBook.day !== today()) { costBook.day = today(); costBook.usd = 0; }
    costBook.usd = Math.round((costBook.usd + estimate(chars)) * 1e5) / 1e5;
    save(K.cost, costBook);
    refresh();
    return costBook.usd;
  }

  function afford(chars) {
    if (costBook.day !== today()) return { ok: true, spent: 0, cap: costBook.cap };
    const next = costBook.usd + estimate(chars);
    if (next > costBook.cap) {
      return { ok: false, spent: costBook.usd, cap: costBook.cap, why: `today's ceiling is $${costBook.cap.toFixed(2)} and you are at $${costBook.usd.toFixed(2)}` };
    }
    return { ok: true, spent: costBook.usd, cap: costBook.cap };
  }

  function setCap(usd) {
    costBook.cap = Math.max(0, Number(usd) || 0);
    if (costBook.day !== today()) { costBook.day = today(); costBook.usd = 0; }
    save(K.cost, costBook);
    refresh();
  }

  /* ── scheduled messages and briefs ──────────────────── */
  function schedule(kind, atMs, args) {
    const item = { id: 's' + Date.now().toString(36), kind, at: Number(atMs), args: args || {}, done: false };
    queue.push(item);
    queue.sort((a, b) => a.at - b.at);
    save(K.sched, queue);
    refresh();
    return item;
  }

  function cancelSchedule(id) {
    const i = queue.findIndex((q) => q.id === id);
    if (i >= 0) queue.splice(i, 1);
    save(K.sched, queue);
    refresh();
  }

  let timer = 0;
  function tickSchedule() {
    const now = Date.now();
    let changed = false;
    for (const q of queue) {
      if (q.done || q.at > now) continue;
      q.done = true;
      changed = true;
      runScheduled(q).catch((e) => say(`scheduled ${q.kind} failed: ${e.message}`));
    }
    if (changed) save(K.sched, queue);
  }

  async function runScheduled(q) {
    if (q.kind === 'whatsapp') {
      const r = await act('whatsapp', { act: 'send', to: q.args.to, text: q.args.text, confirm: 'send' });
      if (!r.ok) say(`WhatsApp to ${q.args.to} did not go: ${r.error}`);
      return;
    }
    if (q.kind === 'gmail') {
      const r = await act('gmail', { act: 'draft', to: q.args.to, subject: q.args.subject, body: q.args.body });
      if (!r.ok) say(`Gmail draft did not open: ${r.error}`);
      return;
    }
    if (q.kind === 'brief') {
      const text = await digest();
      say(text);
      if (ELLA.voice && ELLA.voice.say) ELLA.voice.say(text, { tag: 'brief' });
    }
  }

  /* ── the day, told back to you ──────────────────────── */
  function auditLog() {
    const raw = load('ella.audit.v1', []);
    return Array.isArray(raw) ? raw : [];
  }

  function summariseDay() {
    const log = auditLog();
    const start = new Date();
    start.setHours(0, 0, 0, 0);
    const mine = log.filter((e) => {
      const t = typeof e.at === 'number' ? e.at : Date.parse(e.at || e.time || 0);
      return t >= start.getTime();
    });
    const failed = mine.filter((e) => e.ok === false || e.error);
    const kinds = {};
    for (const e of mine) {
      const k = String(e.action || e.tag || 'event').split('.').slice(0, 2).join('.');
      kinds[k] = (kinds[k] || 0) + 1;
    }
    return { count: mine.length, failed: failed.length, kinds };
  }

  async function digest() {
    const s = summariseDay();
    const mem = load('ella.memory.v1', []);
    const facts = Array.isArray(mem) ? mem.length : 0;
    const spend = costBook.day === today() ? costBook.usd : 0;
    const parts = [`Aaj ${s.count} cheezein hui.`];
    const top = Object.entries(s.kinds).sort((a, b) => b[1] - a[1]).slice(0, 4);
    if (top.length) parts.push(top.map(([k, n]) => `${k} ×${n}`).join(', ') + '.');
    if (s.failed) parts.push(`${s.failed} fail hui — audit khol ke dekho.`);
    parts.push(`Memory me ${facts} facts, kharcha ~$${spend.toFixed(3)}.`);
    const due = queue.filter((q) => !q.done);
    if (due.length) parts.push(`${due.length} cheezein schedule me hain.`);
    return parts.join(' ');
  }

  /* ── meeting mode ───────────────────────────────────── */
  const meeting = load(K.meeting, { on: false, lines: [], startedAt: 0 });

  function meetingStart() {
    meeting.on = true;
    meeting.lines = [];
    meeting.startedAt = Date.now();
    save(K.meeting, meeting);
    refresh();
    return 'meeting mode on — I am keeping the notes';
  }

  function meetingNote(who, text) {
    if (!meeting.on) return;
    const t = String(text || '').trim();
    if (!t) return;
    meeting.lines.push({ who: who || 'ella', text: t, at: Date.now() });
    if (meeting.lines.length > 400) meeting.lines.shift();
    save(K.meeting, meeting);
  }

  function actionItems(lines) {
    const out = [];
    const re = /\b(i will|i'll|we will|we'll|need to|should|must|next step|action item|karunga|karna hai|krna hai|karenge|bhejna hai|call karna)\b/i;
    for (const l of lines) {
      if (re.test(l.text)) out.push(l.text.slice(0, 200));
    }
    return out.slice(0, 12);
  }

  function meetingStop() {
    meeting.on = false;
    save(K.meeting, meeting);
    const items = actionItems(meeting.lines);
    const mins = Math.max(1, Math.round((Date.now() - meeting.startedAt) / 60000));
    const notes = [`Meeting notes — ${mins} min, ${meeting.lines.length} lines.`];
    if (items.length) notes.push('Action items:\n- ' + items.join('\n- '));
    else notes.push('No action items were said out loud.');
    refresh();
    return notes.join('\n');
  }

  /* ── voice per contact ──────────────────────────────── */
  function setContact(name, character) {
    contacts[String(name).toLowerCase()] = character;
    save(K.contacts, contacts);
    refresh();
  }

  function characterFor(name) {
    const key = String(name || '').toLowerCase();
    const hit = Object.keys(contacts).find((c) => key.includes(c));
    return hit ? contacts[hit] : null;
  }

  /* ── memory that forgets ────────────────────────────── */
  function sweepMemory() {
    const raw = load('ella.memory.v1', null);
    if (!Array.isArray(raw)) return 0;
    const now = Date.now();
    const kept = raw.filter((m) => !m.expiresAt || m.expiresAt > now);
    const gone = raw.length - kept.length;
    if (gone) save('ella.memory.v1', kept);
    return gone;
  }

  /* ── research with the sources still attached ───────── */
  async function research(q) {
    const r = await act('web', { act: 'search', q });
    if (!r.ok) return { ok: false, error: r.error || 'search refused' };
    const hits = (r.result && (r.result.results || r.result.hits)) || [];
    return { ok: true, query: q, results: hits.slice(0, 5) };
  }

  /* ── the page, in three lines ───────────────────────── */
  function extractive(text, n) {
    const clean = String(text || '').replace(/\s+/g, ' ').trim();
    if (!clean) return '';
    const sentences = clean.split(/(?<=[.!?])\s+/).filter((s) => s.length > 40);
    if (sentences.length <= n) return sentences.join(' ') || clean.slice(0, 400);
    const freq = {};
    for (const w of clean.toLowerCase().match(/[a-z']{4,}/g) || []) freq[w] = (freq[w] || 0) + 1;
    const score = (s) => (s.toLowerCase().match(/[a-z']{4,}/g) || [])
      .reduce((acc, w) => acc + (freq[w] || 0) / Math.max(1, w.length), 0) / Math.sqrt(s.length);
    return sentences.map((s, i) => ({ s, i, v: score(s) }))
      .sort((a, b) => b.v - a.v).slice(0, n).sort((a, b) => a.i - b.i)
      .map((x) => x.s.trim()).join(' ');
  }

  async function pageSummary() {
    const r = await act('browser', { act: 'read' });
    if (!r.ok) return { ok: false, error: r.error || 'could not read the page' };
    const text = (r.result && (r.result.text || r.result.content)) || '';
    return { ok: true, summary: extractive(text, 3), chars: text.length };
  }

  /* ── her own code, changed safely ───────────────────── */
  async function selfEdit(path, next, test) {
    const preview = await act('patch', { act: 'preview', path, text: next });
    if (!preview.ok) return preview;
    const applied = await act('patch', { act: 'apply', path, text: next, test: test || '' });
    if (!applied.ok) return { ok: false, error: applied.error, preview: preview.result };
    const branch = await act('repo', { act: 'branch' });
    const commit = await act('repo', { act: 'commit', message: `ella: edit ${path.split('/').pop()}` });
    return { ok: true, preview: preview.result, applied: applied.result, branch: branch.result, commit: commit.result };
  }

  /* ── intents: the phrases you actually say ──────────── */
  function intent(text) {
    const s = String(text || '').trim();
    const lower = s.toLowerCase();
    if (!s) return null;

    let m = /^(?:chrome\s*(?:me|mein|pe)?\s*)(.+?)\s*(?:kholo|khol|open)/i.exec(s)
      || /^open\s+(.+?)\s+in\s+chrome/i.exec(s);
    if (m) {
      const what = m[1].trim();
      const url = /^https?:\/\//i.test(what) ? what : /\.[a-z]{2,}(\/|$)/i.test(what) ? `https://${what}` : null;
      return { hand: 'chrome', args: url ? { act: 'goto', url } : { act: 'search', q: what }, say: url ? `Opening ${url}` : `Searching ${what}` };
    }

    m = /^whatsapp\s*(?:pe|par|pr)?\s*(.+?)\s*(?:ko|se)\s*(?:bolo|likho|bhejo|message|msg)\s*[:\-]?\s*(.+)$/i.exec(s)
      || /^send\s+(.+?)\s+to\s+(.+?)\s+on\s+whatsapp/i.exec(s);
    if (m) {
      const first = m[1].trim();
      const second = m[2].trim();
      const looksSwapped = /^send\s+/i.test(s);
      const to = looksSwapped ? second : first;
      const body = looksSwapped ? first : second;
      return { hand: 'whatsapp', args: { act: 'send', to, text: body }, say: `Drafting for ${to}` };
    }

    m = /^whatsapp\s*(?:pe|par)?\s*(.+?)\s*(?:ke messages|ki chat|padho|read)/i.exec(s);
    if (m) return { hand: 'whatsapp', args: { act: 'read', to: m[1].trim() }, say: `Reading ${m[1].trim()}` };
    if (/whatsapp.*(chats?|inbox|messages list)/i.test(lower)) return { hand: 'whatsapp', args: { act: 'chats' }, say: 'Reading the chat list' };

    m = /^(?:gmail\s*(?:pe|par)?\s*)?(.+?)\s*(?:ko)\s*mail\s*(?:draft|likho|banao)/i.exec(s);
    if (m) return { hand: 'gmail', args: { act: 'draft', to: m[1].trim(), subject: 'From ELLA', body: '' }, say: `Drafting for ${m[1].trim()}` };
    if (/^(?:gmail|inbox|mail)\s*(?:padho|read|kholo|list)?$/i.test(s)) return { hand: 'gmail', args: { act: 'list' }, say: 'Reading the inbox' };

    m = /^(?:pc|computer|machine)?\s*(?:me|mein|par)?\s*(.+?)\s+file\s*(?:dhundo|dhoondo|find|search karo)/i.exec(s)
      || /^(?:find|dhundo|dhoondo)\s+(?:file\s+)?(.+)$/i.exec(s);
    if (m) return { hand: 'find', args: { q: m[1].trim() }, say: `Searching files for ${m[1].trim()}` };

    /* Web research: "… search karo", "research …", "… ke baare me dhundo". */
    m = /^(.{3,80}?)\s*(?:search karo|research karo|ke baare me (?:dhundo|batao)|look up)$/i.exec(s)
      || /^(?:research|search for|google)\s+(.{3,80})$/i.exec(s);
    if (m) return { hand: 'research', args: { q: m[1].trim() }, say: `Looking up ${m[1].trim()}` };

    if (/^(clipboard|clip)\s*(padho|read)/i.test(s)) return { hand: 'clipboard', args: { act: 'read' }, say: 'Reading the clipboard' };
    m = /^(?:clipboard|clip)\s*(?:me|mein)?\s*(?:likho|write)\s*[:\-]?\s*(.+)$/i.exec(s);
    if (m) return { hand: 'clipboard', args: { act: 'write', text: m[1].trim() }, say: 'Copying it' };

    m = /^(?:ocr|screenshot se text|screen se text)\s*[:\-]?\s*(.+)?$/i.exec(s);
    if (m) return { hand: 'ocr', args: m[1] ? { path: m[1].trim() } : {}, say: 'Reading the words in it' };

    m = /^(.*?)\s*(?:pe|par)?\s*(?:click|dabao|daba do)/i.exec(s);
    if (m && m[1].trim().length < 60) return { hand: 'ax', args: { act: 'click', text: m[1].trim() }, say: `Clicking ${m[1].trim()}` };

    if (/^(meeting mode|meeting)\s*(start|shuru|chalu)/i.test(s)) return { hand: 'meeting', args: { act: 'start' }, say: meetingStart() };
    if (/^(meeting mode|meeting)\s*(stop|band|khatam)/i.test(s)) return { hand: 'meeting', args: { act: 'stop' }, say: 'Notes ready' };

    if (/^(kya hua aaj|aaj kya hua|digest|daily digest)/i.test(s)) return { hand: 'digest', args: {}, say: 'Aaj ka hisaab' };
    if (/^(is page|page)\s*(ka)?\s*summary|^summari[sz]e this page/i.test(s)) return { hand: 'summary', args: {}, say: 'Summarising the page' };

    m = /^(?:open|kholo|launch)\s+(.+)$/i.exec(s);
    if (m && /^(chrome|code|vs ?code|spotify|terminal|finder)$/i.test(m[1].trim())) {
      const name = m[1].trim().toLowerCase().replace('vs code', 'code');
      return { hand: 'apps', args: { act: 'open', name }, say: `Opening ${name}` };
    }

    return null;
  }

  async function runIntent(hit) {
    if (!hit) return null;
    try {
      if (hit.hand === 'chrome') return await act('browser', hit.args);
      if (hit.hand === 'summary') {
        const s = await pageSummary();
        return s.ok ? { ok: true, text: s.summary } : s;
      }
      if (hit.hand === 'digest') return { ok: true, text: await digest() };
      if (hit.hand === 'research') {
        const r = await research(hit.args.q);
        if (!r.ok) return r;
        const lines = r.results.map((h, i) => `${i + 1}. ${h.title || h.url || 'source'} — ${h.url || ''}`.trim());
        return { ok: true, text: lines.join('\n') || `"${hit.args.q}" ke liye kuch sources nahi mile.` };
      }
      if (hit.hand === 'meeting') {
        return { ok: true, text: hit.args.act === 'start' ? meetingStart() : meetingStop() };
      }
      return await act(hit.hand, hit.args);
    } catch (e) {
      return { ok: false, error: e.message };
    }
  }

  /* ── the panel ──────────────────────────────────────── */
  const HANDS = [
    ['wa-chats', 'WHATSAPP · CHATS', () => act('whatsapp', { act: 'chats' })],
    ['wa-send', 'WHATSAPP · SEND', () => {
      const to = prompt('Contact name?'); if (!to) return null;
      const text = prompt('Message?'); if (!text) return null;
      return act('whatsapp', { act: 'send', to, text, confirm: 'send' });
    }],
    ['mail', 'GMAIL · INBOX', () => act('gmail', { act: 'list' })],
    ['draft', 'GMAIL · DRAFT', () => {
      const to = prompt('To?'); if (!to) return null;
      const subject = prompt('Subject?'); if (!subject) return null;
      const body = prompt('Body?') || '';
      return act('gmail', { act: 'draft', to, subject, body });
    }],
    ['find', 'FILES · SEARCH', () => {
      const q = prompt('File name contains?'); if (!q) return null;
      return act('find', { q });
    }],
    ['clip', 'CLIPBOARD', async () => {
      const r = await act('clipboard', { act: 'read' });
      return r;
    }],
    ['ocr', 'SCREENSHOT · OCR', async () => {
      const shot = await act('screenshot', {});
      if (!shot.ok) return shot;
      const p = (shot.result && (shot.result.path || shot.result.file)) || '';
      if (!p) return { ok: false, error: 'the screenshot did not come back with a path' };
      return act('ocr', { path: p });
    }],
    ['click', 'CHROME · CLICK TEXT', () => {
      const text = prompt('Click the thing that says…'); if (!text) return null;
      return act('ax', { act: 'click', text });
    }],
    ['repo', 'SELF · BRANCH + COMMIT', () => act('repo', { act: 'commit', message: 'ella: checkpoint' })],
    ['pr', 'SELF · OPEN PR', async () => {
      await act('repo', { act: 'branch' });
      await act('repo', { act: 'commit', message: 'ella: changes' });
      await act('repo', { act: 'push' });
      return act('repo', { act: 'pr', title: 'ELLA changes' });
    }],
    ['research', 'RESEARCH · SOURCES', async () => {
      const q = prompt('Research what?'); if (!q) return null;
      const r = await research(q);
      if (!r.ok) return r;
      return { ok: true, text: r.results.map((h, i) => `${i + 1}. ${h.title || h.url} — ${h.url}`).join('\n') || 'no results came back' };
    }],
    ['brief', 'SCHEDULE · MORNING BRIEF', () => {
      const at = prompt('Brief at (HH:MM, 24h)?', '07:00'); if (!at) return null;
      const m = /^(\d{1,2}):(\d{2})$/.exec(at.trim());
      if (!m) return { ok: false, error: 'time should look like 07:00' };
      const when = new Date();
      when.setHours(Number(m[1]), Number(m[2]), 0, 0);
      if (when.getTime() < Date.now()) when.setDate(when.getDate() + 1);
      const item = schedule('brief', when.getTime(), {});
      return { ok: true, text: `brief queued for ${when.toLocaleString()}` , item};
    }],
    ['wa-later', 'SCHEDULE · WHATSAPP', () => {
      const to = prompt('Contact?'); if (!to) return null;
      const text = prompt('Message?'); if (!text) return null;
      const at = prompt('When (HH:MM)?', '09:00'); if (!at) return null;
      const m = /^(\d{1,2}):(\d{2})$/.exec(at.trim());
      if (!m) return { ok: false, error: 'time should look like 09:00' };
      const when = new Date();
      when.setHours(Number(m[1]), Number(m[2]), 0, 0);
      if (when.getTime() < Date.now()) when.setDate(when.getDate() + 1);
      schedule('whatsapp', when.getTime(), { to, text });
      return { ok: true, text: `message to ${to} queued for ${when.toLocaleString()}` };
    }],
    ['book', 'CALENDAR · BOOK', () => {
      const title = prompt('What is it?'); if (!title) return null;
      const start = prompt('Start (YYYY-MM-DDTHH:MM)?'); if (!start) return null;
      const minutes = Number(prompt('Minutes?', '30')) || 30;
      return act('calendar', { act: 'book', title, start, minutes });
    }],
    ['meet', 'MEETING · NOTES', () => {
      const on = meeting.on;
      return { ok: true, text: on ? meetingStop() : meetingStart() };
    }],
    ['digest', 'DAY · DIGEST', async () => ({ ok: true, text: await digest() })],
  ];

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function mount() {
    const host = document.getElementById('handsPanel');
    if (!host || host.dataset.built) { refresh(); return; }
    host.dataset.built = '1';

    host.innerHTML = '';
    const grid = el('div', 'core-actions hands-grid');
    for (const [id, label, run] of HANDS) {
      const b = el('button', 'btn btn-sm btn-ghost', label);
      b.dataset.hand = id;
      b.addEventListener('click', async () => {
        b.disabled = true;
        try {
          const r = await run();
          if (r) show(JSON.stringify(r.ok ? (r.result || r) : { error: r.error }, null, 1));
        } finally { b.disabled = false; }
      });
      grid.appendChild(b);
    }
    host.appendChild(grid);

    const outBox = el('pre', 'bridge-out', '');
    outBox.id = 'handsOut';
    outBox.hidden = true;
    host.appendChild(outBox);

    host.appendChild(el('h3', 'd-sub', 'APPROVAL RULES'));
    const rulesBox = el('div', 'rules');
    rulesBox.id = 'ruleList';
    host.appendChild(rulesBox);

    host.appendChild(el('h3', 'd-sub', 'UNDO STACK'));
    const undoBox = el('ol', 'plan-list');
    undoBox.id = 'undoList';
    host.appendChild(undoBox);

    host.appendChild(el('h3', 'd-sub', 'SCHEDULE'));
    const schBox = el('ol', 'plan-list');
    schBox.id = 'schedList';
    host.appendChild(schBox);

    refresh();
  }

  function show(text) {
    const box = document.getElementById('handsOut');
    if (!box) return;
    box.hidden = false;
    box.textContent = String(text).slice(0, 4000);
  }

  function renderRules() {
    const box = document.getElementById('ruleList');
    if (!box) return;
    const keys = Object.keys(DEFAULTS);
    box.innerHTML = '';
    for (const k of keys) {
      const row = el('div', 'rule-row');
      row.appendChild(el('span', 'rule-key', k));
      const sel = el('select', 'rule-sel');
      for (const p of ['auto', 'ask', 'deny']) {
        const o = el('option', null, p);
        o.value = p;
        if ((rules[k] || DEFAULTS[k]) === p) o.selected = true;
        sel.appendChild(o);
      }
      sel.addEventListener('change', () => setRule(k, sel.value));
      row.appendChild(sel);
      box.appendChild(row);
    }
  }

  function renderUndo() {
    const box = document.getElementById('undoList');
    if (!box) return;
    box.innerHTML = '';
    if (!undoStack.length) { box.appendChild(el('li', 'd-note', 'nothing to undo right now')); return; }
    for (const u of undoStack.slice(0, 8)) {
      const li = el('li', 'undo-row');
      li.appendChild(el('span', null, `${new Date(u.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} · ${u.detail}`));
      const b = el('button', 'btn btn-sm btn-ghost', 'UNDO');
      b.addEventListener('click', () => revert(u.id));
      li.appendChild(b);
      box.appendChild(li);
    }
  }

  function renderSched() {
    const box = document.getElementById('schedList');
    if (!box) return;
    box.innerHTML = '';
    const live = queue.filter((q) => !q.done);
    if (!live.length) { box.appendChild(el('li', 'd-note', 'nothing queued')); return; }
    for (const q of live.slice(0, 8)) {
      const li = el('li', 'undo-row');
      const when = new Date(q.at).toLocaleString([], { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
      li.appendChild(el('span', null, `${when} · ${q.kind} ${q.args.to || q.args.subject || ''}`));
      const b = el('button', 'btn btn-sm btn-ghost', 'CANCEL');
      b.addEventListener('click', () => cancelSchedule(q.id));
      li.appendChild(b);
      box.appendChild(li);
    }
  }

  function render() {
    renderRules();
    renderUndo();
    renderSched();
  }

  function init(opts) {
    const o = opts || {};
    if (o.say) say = o.say;
    if (o.toast) toast = o.toast;
    if (o.refresh) refresh = o.refresh;
    refresh = () => {
      if (o.refresh) o.refresh();
      render();
    };
    const gone = sweepMemory();
    if (gone) say(`forgot ${gone} old ${gone === 1 ? 'fact' : 'facts'}`);
    if (!timer) timer = setInterval(tickSchedule, 20000);
    mount();
    window.addEventListener('storage', (e) => {
      if (e.key === K.sched || e.key === K.undo) render();
    });
    return api;
  }

  /* What she says after a hand has run: the result in one sentence, not JSON. */
  function describeResult(hit, r) {
    const res = (r && r.result) || {};
    const list = (a) => (a || []).slice(0, 3).map((x) => (typeof x === 'string' ? x : x.name || x.title || x.text || '')).filter(Boolean);
    if (!r || !r.ok) return `Nahi ho paya: ${(r && r.error) || 'unknown error'}`;
    switch (hit.hand) {
      case 'chrome':
        return res.url ? `Khol diya: ${res.url}` : (res.results ? `Search ho gaya. ${list(res.results).join(' · ')}` : 'Chrome me kar diya.');
      case 'whatsapp': {
        if (res.chats) return `Chats: ${list(res.chats.map((c) => c.name)).join(', ')}.`;
        if (res.messages) return `${res.with}: ${res.messages.slice(-3).map((m) => `${m.dir === 'me' ? 'you' : 'them'} — ${m.text}`).join(' | ')}`;
        if (res.sent) return `Bhej diya ${res.with} ko.`;
        if (res.needsConfirm) return `Draft ready: “${res.draft}”. Bolo "send" to ${res.with}.`;
        return 'WhatsApp ho gaya.';
      }
      case 'gmail': {
        if (res.mails) return `Inbox: ${list(res.mails).join(' · ')}`;
        if (res.drafted) return `Draft ready for ${res.to} — compose window khula hai.`;
        if (res.text) return extractive(res.text, 2);
        return 'Gmail ho gaya.';
      }
      case 'find':
        return res.count ? `${res.count} files: ${list(res.files).join(', ')}` : `"${res.query}" ke naam se kuch nahi mila.`;
      case 'clipboard':
        return res.text ? `Clipboard: ${String(res.text).slice(0, 300)}` : `Clipboard me ${res.wrote} characters likh diye.`;
      case 'ocr':
        return res.text ? extractive(res.text, 2) : 'Us picture me koi text nahi mila.';
      case 'ax':
        return res.clicked ? `"${res.clicked}" pe click kar diya.` : `Options: ${list((res.candidates || []).map((c) => c.text)).join(', ')}`;
      case 'repo':
        return res.committed ? `Commit ho gaya ${String(res.committed).slice(0, 7)}.` : (res.pr ? `PR #${res.number} bana: ${res.pr}` : 'Repository update ho gayi.');
      case 'apps':
        return res.opened ? `${res.opened} khul gaya.` : (res.apps ? `Apps: ${res.apps.join(', ')}` : 'App ho gaya.');
      case 'summary':
        return res.summary || 'Page khaali lagta hai.';
      default:
        return typeof res.text === 'string' ? res.text : 'Ho gaya.';
    }
  }

  const api = {
    init,
    act,
    intent,
    runIntent,
    ruleKey,
    decision,
    setRule,
    rules: () => Object.assign({}, DEFAULTS, rules),
    undoStack: () => undoStack.slice(),
    revert,
    pushUndo,
    cost: { charge, afford, setCap, book: () => Object.assign({}, costBook), estimate },
    schedule,
    cancelSchedule,
    queue: () => queue.slice(),
    digest,
    summariseDay,
    meeting: {
      start: meetingStart,
      note: meetingNote,
      stop: meetingStop,
      state: () => ({ on: meeting.on, lines: meeting.lines.length }),
      actionItems: () => actionItems(meeting.lines),
    },
    contacts: { set: setContact, get: characterFor, all: () => Object.assign({}, contacts) },
    sweepMemory,
    research,
    pageSummary,
    selfEdit,
    extractive,
    describeResult,
    mount,
    render,
    show,
    HANDS,
  };

  ELLA.hands2 = api;
})();
