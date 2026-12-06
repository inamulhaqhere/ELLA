/* ELLA · pc — her hands on this computer, driven by your voice.

   The server owns the action list and the permission rules (server/pc.py); this
   file is only the conversation around them: it turns a spoken sentence into
   an intent, asks before anything that touches your work, and shows a panel
   where every capability can be pressed by hand.

   Rules kept here, matching the server:
   - safe actions just happen;
   - confirm/danger wait for "haan" (voice), Allow (panel) or Always;
   - a pending question never blocks the rest of the app, and it expires.
*/
(function () {
  'use strict';

  const K = 'ella.pc.v1';
  const SHEET_TIMEOUT = 120000;
  const state = {
    base: '',
    online: false,
    caps: null,
    pending: null,      // { id, label, spoken, action }
    sheetTimer: null,
    open: false,
    lastResult: '',
  };

  function base() {
    if (state.base) return state.base;
    try {
      const api = window.ELLA && window.ELLA.api;
      if (api && api.config) {
        const cfg = api.config();
        if (cfg && cfg.base) return (state.base = String(cfg.base).replace(/\/+$/, ''));
      }
    } catch (_) {}
    if (typeof location !== 'undefined' && /^https?:/.test(location.protocol)) return (state.base = location.origin);
    return (state.base = 'http://127.0.0.1:8000');
  }

  function store(patch) {
    let cfg = {};
    try { cfg = JSON.parse(localStorage.getItem(K) || '{}') || {}; } catch (_) { cfg = {}; }
    localStorage.setItem(K, JSON.stringify({ ...cfg, ...patch }));
  }

  async function call(path, body, method) {
    const r = await fetch(base() + path, {
      method: method || (body ? 'POST' : 'GET'),
      headers: { 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined,
      cache: 'no-store',
    });
    if (!r.ok) {
      let detail = 'HTTP ' + r.status;
      try { const j = await r.json(); detail = j.detail || j.error || detail; } catch (_) {}
      throw new Error(detail);
    }
    return r.json();
  }

  async function probe(force) {
    if (!force && state.online) return true;
    try {
      const s = await call('/api/pc/status');
      state.online = !!(s && s.actions);
      state.platform = s.platform;
      return state.online;
    } catch (_) {
      state.online = false;
      return false;
    }
  }

  /* ── speaking + chat lines ───────────────────────────── */
  function speak(text) {
    const v = window.ELLA && window.ELLA.voice;
    if (v && v.speak && text) {
      try { v.speak(text, { style: 'warm' }); return; } catch (_) {}
    }
  }

  function line(who, text) {
    const api = window.ELLA && window.ELLA.chatHost;
    if (api && api.add) { api.add(who, text); return; }
    const host = document.getElementById('chatLog');
    if (!host) return;
    const wrap = document.createElement('div');
    wrap.className = 'msg msg-' + who;
    wrap.innerHTML = '<span class="msg-who">' + (who === 'me' ? 'YOU' : who === 'sys' ? 'SYSTEM' : 'ELLA') +
      '</span><div class="msg-b"></div>';
    wrap.querySelector('.msg-b').textContent = text || '';
    host.appendChild(wrap);
    host.scrollTop = host.scrollHeight;
  }

  function toast(title, text, tone) {
    window.dispatchEvent(new CustomEvent('ella:toast', { detail: { title, text, tone } }));
    const host = document.getElementById('toasts');
    if (!host) return;
    const el = document.createElement('div');
    el.className = 'toast' + (tone ? ' ' + tone : '');
    el.innerHTML = '<i></i><p><b></b><span></span></p>';
    el.querySelector('b').textContent = title;
    el.querySelector('span').textContent = text || '';
    host.appendChild(el);
    setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 260); }, tone === 'amber' ? 6400 : 4200);
  }

  /* ── the approval sheet ──────────────────────────────── */
  function sheetHtml() {
    let host = document.getElementById('pcSheet');
    if (host) return host;
    host = document.createElement('div');
    host.id = 'pcSheet';
    host.className = 'pc-sheet';
    host.setAttribute('role', 'dialog');
    host.setAttribute('aria-modal', 'true');
    host.innerHTML = `
      <div class="pc-sheet-card">
        <span class="pc-sheet-kicker">permission</span>
        <h3 id="pcSheetTitle"></h3>
        <p id="pcSheetText"></p>
        <div class="pc-sheet-actions">
          <button type="button" class="pc-btn primary" data-answer="yes">Allow</button>
          <button type="button" class="pc-btn" data-answer="always">Always allow</button>
          <button type="button" class="pc-btn ghost" data-answer="no">No</button>
        </div>
      </div>`;
    host.addEventListener('click', (ev) => {
      const btn = ev.target.closest('[data-answer]');
      if (!btn) return;
      const answer = btn.dataset.answer;
      answerPending(answer === 'no' ? false : true, answer === 'always');
    });
    document.body.appendChild(host);
    return host;
  }

  function askPermission(pending) {
    state.pending = { id: pending.id || pending.pending, label: pending.label || pending.action,
      spoken: pending.spoken || '', action: pending.action };
    const host = sheetHtml();
    host.querySelector('#pcSheetTitle').textContent = state.pending.label;
    host.querySelector('#pcSheetText').textContent = 'Haan bolo ya Allow dabao — main tab hi karungi.';
    host.classList.add('show');
    speak(state.pending.spoken || state.pending.label + ' — haan bolo');
    clearTimeout(state.sheetTimer);
    state.sheetTimer = setTimeout(() => {
      if (state.pending) {
        state.pending = null;
        host.classList.remove('show');
        line('sys', 'permission request expired — nothing was done');
      }
    }, SHEET_TIMEOUT);
  }

  function hideSheet() {
    clearTimeout(state.sheetTimer);
    const host = document.getElementById('pcSheet');
    if (host) host.classList.remove('show');
  }

  async function answerPending(yes, remember) {
    const p = state.pending;
    if (!p) return null;
    state.pending = null;
    hideSheet();
    if (!yes) {
      try { await call('/api/pc/approve', { id: p.id, allow: false }); } catch (_) {}
      line('ella', 'Theek hai, nahi kiya.');
      speak('Theek hai, nahi kiya.');
      return null;
    }
    try {
      const res = await call('/api/pc/approve', { id: p.id, allow: true, remember: !!remember });
      const said = res.spoken || res.detail || (res.ok ? 'Ho gaya' : 'Nahi ho paya');
      line('ella', said);
      speak(said);
      toast('PC · ' + p.label, res.ok ? 'done' : (res.detail || 'failed'), res.ok ? 'ok' : 'amber');
      return res;
    } catch (err) {
      line('sys', 'permission failed: ' + err.message);
      return null;
    }
  }

  /* ── voice entry ─────────────────────────────────────── */
  const YES = /^(haan|han|ha|yes|yeah|ok|okay|theek|thik|allow|karo|kar do|chalo|sure|bilkul)\b/i;
  const NO = /^(nahi|nahin|na|no|cancel|mat karo|rehne do|stop|ruko)\b/i;

  /**
   * The panel calls this with every utterance before the normal brain.
   * Returns true when the sentence belonged to the computer (handled here),
   * false when the normal chat should answer it.
   */
  async function tryVoice(text) {
    const clean = String(text || '').trim();
    if (!clean) return false;
    if (state.pending) {
      if (YES.test(clean)) { await answerPending(true, /always|hamesha/i.test(clean)); return true; }
      if (NO.test(clean)) { await answerPending(false); return true; }
      // anything else: drop the stale question and carry on with the sentence
      state.pending = null;
      hideSheet();
    }
    if (!(await probe(true))) return false;
    let hit;
    try {
      hit = await call('/api/pc/intent', { text: clean, run: true });
    } catch (err) {
      return false;
    }
    if (!hit || !hit.matched) return false;
    if (hit.pending) {
      askPermission({ id: hit.pending, action: hit.action, label: hit.label, spoken: hit.spoken });
      line('sys', 'computer: ' + (hit.label || hit.action));
      return true;
    }
    const res = hit.result || {};
    const said = hit.spoken || res.spoken || (res.ok ? 'Ho gaya' : 'Nahi ho paya');
    api.lastSaid = said;
    line('ella', said + (res.ok === false && res.detail ? ' — ' + res.detail : ''));
    speak(said);
    if (res.ok === false) toast('PC · ' + (hit.label || hit.action), res.detail || 'failed', 'amber');
    return true;
  }

  /* ── the panel ───────────────────────────────────────── */
  const GROUP_LABEL = {
    sound: 'Sound', display: 'Screen', apps: 'Apps', windows: 'Windows', input: 'Keyboard & mouse',
    files: 'Files', system: 'System', network: 'Network', power: 'Power', workflow: 'Timers & notes', ai: 'Your AIs',
  };

  function ensureStyles() {
    if (document.getElementById('pcStyles')) return;
    const css = document.createElement('style');
    css.id = 'pcStyles';
    css.textContent = `
.pc-fab{position:fixed;right:18px;bottom:96px;z-index:60;display:flex;align-items:center;gap:8px;
  padding:10px 14px;border-radius:999px;border:1px solid var(--line,rgba(255,255,255,.14));
  background:var(--panel-solid,#171512);color:var(--ink,#f3ece2);font:600 12px/1 var(--sans,system-ui);
  letter-spacing:.08em;text-transform:uppercase;cursor:pointer;box-shadow:0 18px 40px rgba(0,0,0,.34)}
.pc-fab:hover{border-color:var(--accent,#d9a05b);color:var(--accent,#d9a05b)}
.pc-fab i{width:7px;height:7px;border-radius:50%;background:var(--accent,#d9a05b)}
.pc-fab[data-state="off"] i{background:#8a8178}
.pc-wrap{position:fixed;inset:0;z-index:70;display:none;background:rgba(12,10,8,.62);backdrop-filter:blur(6px)}
.pc-wrap.show{display:block}
.pc-panel{position:absolute;right:0;top:0;bottom:0;width:min(460px,100%);overflow:auto;
  background:var(--panel-solid,#171512);border-left:1px solid var(--line,rgba(255,255,255,.12));
  color:var(--ink,#f3ece2);padding:22px 20px 40px;font:400 14px/1.5 var(--sans,system-ui)}
.pc-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:18px}
.pc-head h2{margin:0;font:600 20px/1.2 var(--display,var(--sans,system-ui));letter-spacing:-.01em}
.pc-head p{margin:4px 0 0;font-size:12px;color:var(--muted,#a89f93)}
.pc-close{border:0;background:none;color:var(--muted,#a89f93);font-size:22px;cursor:pointer;line-height:1}
.pc-group{margin:0 0 18px}
.pc-group h4{margin:0 0 8px;font:600 11px/1 var(--sans,system-ui);letter-spacing:.14em;
  text-transform:uppercase;color:var(--muted,#a89f93)}
.pc-row{display:flex;align-items:center;gap:10px;padding:8px 0;border-bottom:1px solid var(--line-soft,rgba(255,255,255,.06))}
.pc-row:last-child{border-bottom:0}
.pc-row b{font-weight:500;flex:1}
.pc-row small{font-size:11px;color:var(--muted,#a89f93)}
.pc-row .pc-run{border:1px solid var(--line,rgba(255,255,255,.14));background:transparent;
  color:var(--ink,#f3ece2);border-radius:999px;padding:5px 12px;font:600 11px/1 var(--sans,system-ui);cursor:pointer}
.pc-row .pc-run:hover{border-color:var(--accent,#d9a05b);color:var(--accent,#d9a05b)}
.pc-row[data-off="1"]{opacity:.38}
.pc-tag{font-size:10px;letter-spacing:.1em;text-transform:uppercase;padding:3px 7px;border-radius:999px;
  border:1px solid var(--line,rgba(255,255,255,.14));color:var(--muted,#a89f93)}
.pc-tag.confirm{color:#e0b476;border-color:rgba(224,180,118,.4)}
.pc-tag.danger{color:#e08a76;border-color:rgba(224,138,118,.45)}
.pc-audit{margin-top:10px;font:400 12px/1.5 var(--mono,ui-monospace,monospace);color:var(--muted,#a89f93);
  max-height:180px;overflow:auto}
.pc-audit div{padding:3px 0;border-bottom:1px dashed rgba(255,255,255,.06)}
.pc-sheet{position:fixed;inset:0;z-index:80;display:none;align-items:flex-end;justify-content:center;
  background:rgba(12,10,8,.55);backdrop-filter:blur(4px)}
.pc-sheet.show{display:flex}
.pc-sheet-card{width:min(420px,100%);margin:0 14px 22px;padding:20px;border-radius:18px;
  background:var(--panel-solid,#171512);border:1px solid var(--line,rgba(255,255,255,.14));
  color:var(--ink,#f3ece2);box-shadow:0 24px 70px rgba(0,0,0,.5)}
.pc-sheet-kicker{font:600 10px/1 var(--sans,system-ui);letter-spacing:.16em;text-transform:uppercase;color:var(--accent,#d9a05b)}
.pc-sheet-card h3{margin:8px 0 4px;font:600 18px/1.3 var(--display,var(--sans,system-ui))}
.pc-sheet-card p{margin:0 0 16px;font-size:13px;color:var(--muted,#a89f93)}
.pc-sheet-actions{display:flex;gap:8px;flex-wrap:wrap}
.pc-btn{border:1px solid var(--line,rgba(255,255,255,.16));background:transparent;color:inherit;
  border-radius:999px;padding:9px 16px;font:600 12px/1 var(--sans,system-ui);cursor:pointer}
.pc-btn.primary{background:var(--accent,#d9a05b);border-color:var(--accent,#d9a05b);color:#1a1510}
.pc-btn.ghost{color:var(--muted,#a89f93)}
@media(max-width:700px){.pc-fab{bottom:84px;right:12px;padding:9px 12px;font-size:11px}}
.pc-fab.is-docked{position:static;flex:none;padding:6px 11px;border-radius:999px;
  font-family:var(--mono,ui-monospace,monospace);font-size:9.5px;letter-spacing:.13em;
  background:rgba(9,15,24,.72);color:var(--dim,#8b9bb4);border-color:var(--line,rgba(255,255,255,.14));
  box-shadow:none}
.pc-fab.is-docked:hover{background:rgba(20,30,45,.9)}
@media(max-width:700px){.pc-fab.is-docked{padding:5px 9px;font-size:9px;bottom:auto;right:auto}}
`;
    document.head.appendChild(css);
  }

  async function openPanel() {
    ensureStyles();
    let wrap = document.getElementById('pcWrap');
    if (!wrap) {
      wrap = document.createElement('div');
      wrap.id = 'pcWrap';
      wrap.className = 'pc-wrap';
      wrap.innerHTML = '<div class="pc-panel" role="dialog" aria-label="Computer control"></div>';
      wrap.addEventListener('click', (ev) => { if (ev.target === wrap) closePanel(); });
      document.body.appendChild(wrap);
    }
    wrap.classList.add('show');
    state.open = true;
    const panel = wrap.querySelector('.pc-panel');
    panel.innerHTML = '<div class="pc-head"><div><h2>Computer</h2><p>loading…</p></div>' +
      '<button type="button" class="pc-close" aria-label="Close">×</button></div>';
    panel.querySelector('.pc-close').onclick = closePanel;
    try {
      const caps = await call('/api/pc/capabilities');
      state.caps = caps;
      renderPanel(panel, caps);
    } catch (err) {
      panel.querySelector('p').textContent = 'the local server is not answering — run the ELLA app on this PC';
      panel.insertAdjacentHTML('beforeend', '<p class="pc-audit">' + String(err.message) + '</p>');
    }
  }

  function closePanel() {
    const wrap = document.getElementById('pcWrap');
    if (wrap) wrap.classList.remove('show');
    state.open = false;
  }

  function renderPanel(panel, caps) {
    const byGroup = {};
    (caps.actions || []).forEach((a) => { (byGroup[a.group] = byGroup[a.group] || []).push(a); });
    const head = panel.querySelector('.pc-head p');
    if (head) head.textContent = (caps.actions || []).length + ' capabilities on ' + (caps.platform || 'this machine');
    const body = document.createElement('div');
    Object.keys(byGroup).forEach((g) => {
      const block = document.createElement('div');
      block.className = 'pc-group';
      block.innerHTML = '<h4>' + (GROUP_LABEL[g] || g) + '</h4>';
      byGroup[g].forEach((a) => {
        const row = document.createElement('div');
        row.className = 'pc-row';
        row.dataset.off = a.platform ? '0' : '1';
        row.innerHTML = '<b></b><span class="pc-tag ' + a.tier + '">' + a.tier + '</span>' +
          '<button type="button" class="pc-run">run</button>';
        row.querySelector('b').textContent = a.label;
        row.querySelector('.pc-run').onclick = () => runFromPanel(a, row);
        block.appendChild(row);
      });
      body.appendChild(block);
    });
    panel.appendChild(body);

    const tail = document.createElement('div');
    tail.className = 'pc-group';
    tail.innerHTML = '<h4>Recent</h4><div class="pc-audit" id="pcAudit"></div>';
    panel.appendChild(tail);
    call('/api/pc/audit?limit=12').then((r) => {
      const host = document.getElementById('pcAudit');
      if (!host) return;
      host.innerHTML = '';
      (r.entries || []).forEach((e) => {
        const row = document.createElement('div');
        row.textContent = (e.ok ? '✓ ' : '· ') + (e.action || '') + ' — ' + String(e.detail || '').slice(0, 70);
        host.appendChild(row);
      });
    }).catch(() => {});
  }

  async function runFromPanel(a, row) {
    const ask = a.args && a.args.length ? a.example || a.args.join(', ') : '';
    let args = {};
    if (ask) {
      const given = window.prompt(a.label + '\n' + ask, '');
      if (given === null) return;
      const keys = a.args || [];
      if (keys.length === 1) {
        let value = given;
        const key = keys[0];
        if (/^(level|seconds|amount|minutes|n)$/.test(key)) value = Number(given) || 0;
        if (/^on$/.test(key)) value = !/^(off|band|no|false|0)$/i.test(given);
        args[key] = value;
      } else {
        given.split(',').forEach((part, i) => { if (keys[i]) args[keys[i]] = part.trim(); });
      }
    }
    row.classList.add('busy');
    try {
      const res = await call('/api/pc/run', { action: a.name, args, confirm: false });
      if (res.needsConfirm) {
        askPermission({ id: res.pending, action: a.name, label: a.label, spoken: res.spoken });
        return;
      }
      toast('PC · ' + a.label, res.ok ? (res.spoken || res.detail || 'done') : (res.detail || 'failed'),
        res.ok ? 'ok' : 'amber');
      line('sys', a.label + ' → ' + (res.ok ? (res.detail || 'ok') : (res.detail || 'failed')));
    } catch (err) {
      toast('PC · ' + a.label, err.message, 'amber');
    } finally {
      row.classList.remove('busy');
    }
  }

  function mountFab() {
    ensureStyles();
    if (document.getElementById('pcFab')) return;
    const btn = document.createElement('button');
    btn.id = 'pcFab';
    btn.type = 'button';
    btn.className = 'pc-fab';
    btn.innerHTML = '<i></i><span>Computer</span>';
    btn.onclick = () => (state.open ? closePanel() : openPanel());
    /* Floating over the desk covered card text, so it sits in the command strip. */
    const bar = document.querySelector('.cmdbar');
    if (bar) { btn.classList.add('is-docked'); bar.appendChild(btn); }
    else document.body.appendChild(btn);
    probe().then((ok) => { btn.dataset.state = ok ? 'on' : 'off'; btn.title = ok ? 'she can drive this PC' : 'start the ELLA app on this PC'; });
  }

  function boot() {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mountFab);
    else mountFab();
  }

  const api = {
    probe,
    base,
    tryVoice,
    open: openPanel,
    close: closePanel,
    askPermission,
    answer: answerPending,
    run: (action, args) => call('/api/pc/run', { action, args: args || {}, confirm: false }),
    approve: (id, allow, remember) => call('/api/pc/approve', { id, allow, remember: !!remember }),
    allow: (action, on) => call('/api/pc/allow', { action, on: on !== false }),
    status: () => call('/api/pc/status'),
    capabilities: () => call('/api/pc/capabilities'),
    audit: (n) => call('/api/pc/audit?limit=' + (n || 20)),
    pending: () => state.pending,
    lastSaid: '',
  };

  window.ELLA = window.ELLA || {};
  window.ELLA.pc = api;
  boot();
})();
