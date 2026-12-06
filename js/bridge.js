/* ELLA · bridge — the browser end of the hands. Talks to bridge/ella-bridge.js,
   applies the same guardrails as the HUD, and writes every action to the audit. */
(function () {
  'use strict';

  const KEY = 'ella.bridge.v1';
  const DEFAULTS = { url: 'http://127.0.0.1:7842', token: '', hostname: '', auto: true };

  const read = () => {
    try {
      const raw = localStorage.getItem(KEY);
      const saved = raw ? JSON.parse(raw) : {};
      return { ...DEFAULTS, ...saved };
    } catch (e) { return { ...DEFAULTS }; }
  };

  let settings = read();
  let state = 'off';          // off | linking | linked | error
  let info = null;            // /health payload
  let lastError = '';
  let lastUndo = '';          // undo id of the latest write

  const B = () => window.ELLA.brain;
  const audit = (action, detail, deny) => {
    const brain = B();
    if (brain && brain.audit) brain.audit.log(action, detail, { deny: !!deny });
  };

  const save = (patch) => {
    settings = { ...settings, ...patch };
    try { localStorage.setItem(KEY, JSON.stringify(settings)); } catch (e) { /* storage blocked */ }
    if (api.onSettings) api.onSettings(settings);
    return settings;
  };

  function setState(next, err) {
    state = next;
    if (err !== undefined) lastError = String(err || '');
    if (api.onState) api.onState(state, lastError, info);
    return state;
  }

  /* The guard is the same object the HUD shows: a disabled capability blocks
     the call before it ever reaches the bridge. */
  function allowed(action, args) {
    const brain = B();
    if (!brain || !brain.guard) return { ok: true };
    const g = brain.guard.get();
    if (g.killed) return { ok: false, why: 'kill switch is on' };
    const act = String((args || {}).act || '');
    const need = action === 'read' || action === 'list' || action === 'web' || action === 'ocr' ? 'read'
      : action === 'write' || action === 'undo' || action === 'patch' || action === 'repo' ? 'write'
        : action === 'shell' || action === 'apps' ? 'shell'
          : action === 'find' || action === 'clipboard'
            ? (act === 'write' ? 'write' : 'read')
            : action === 'whatsapp' || action === 'gmail'
              ? (act === 'send' || act === 'draft' ? 'write' : 'read')
              : action === 'form' ? 'write'
                : action === 'ax' ? (act === 'click' ? 'write' : 'read')
                  : action === 'browser'
                    ? (['click', 'type', 'key'].includes(act || 'tabs') ? 'write' : 'read')
                    : action === 'open' || action === 'notify' || action === 'screenshot' ? 'read' : null;
    if (need && g[need] === false) return { ok: false, why: `${need} is off in the guardrails` };
    return { ok: true };
  }

  async function call(path, body, timeoutMs) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs || 15000);
    try {
      const res = await fetch(settings.url.replace(/\/$/, '') + path, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(body),
        signal: ctrl.signal,
      });
      const json = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(json.error || `bridge ${res.status}`);
      return json;
    } finally {
      clearTimeout(timer);
    }
  }

  async function ping() {
    setState('linking');
    try {
      const res = await fetch(settings.url.replace(/\/$/, '') + '/health', { method: 'GET' });
      if (!res.ok) throw new Error(`bridge ${res.status}`);
      info = await res.json();
      if (!settings.token) { setState('off', 'not paired'); return false; }
      const r = await call('/action', { token: settings.token, action: 'status' }, 8000);
      info = { ...info, host: r.result.host, root: r.result.root, capabilities: r.result.capabilities };
      setState('linked');
      return true;
    } catch (e) {
      const msg = /Failed to fetch|NetworkError|aborted/.test(e.message)
        ? 'cannot reach the bridge — is it running? (https pages cannot call http://127.0.0.1)'
        : e.message;
      setState(settings.token ? 'error' : 'off', msg);
      return false;
    }
  }

  async function pair(code) {
    setState('linking');
    try {
      const r = await call('/pair', { code: String(code || '').trim() }, 9000);
      save({ token: r.token, hostname: r.host || '' });
      audit('bridge.pair', `${r.host || settings.url}`);
      await ping();
      return true;
    } catch (e) {
      setState('error', e.message);
      audit('bridge.pair', e.message, true);
      return false;
    }
  }

  /* act() is the single door every action goes through: guard, bridge, audit. */
  async function act(action, args) {
    const gate = allowed(action, args);
    if (!gate.ok) {
      audit(`bridge.${action}`, gate.why, true);
      return { ok: false, error: gate.why, blocked: true };
    }
    if (!settings.token) {
      audit(`bridge.${action}`, 'not paired', true);
      return { ok: false, error: 'not paired' };
    }
    try {
      const slow = action === 'shell' ? 25000 : action === 'whatsapp' || action === 'gmail' || action === 'repo' ? 45000 : 15000;
      const r = await call('/action', { token: settings.token, action, args: args || {} }, slow);
      const detail = describe(action, args, r.result);
      audit(`bridge.${action}`, detail, false);
      if (r.result && r.result.undoId) lastUndo = r.result.undoId;
      return { ok: true, result: r.result };
    } catch (e) {
      audit(`bridge.${action}`, e.message, true);
      if (/not paired/i.test(e.message)) save({ token: '' });
      setState('error', e.message);
      return { ok: false, error: e.message };
    }
  }

  function describe(action, args, result) {
    const a = args || {};
    if (action === 'shell') return `$ ${String(a.command || '').slice(0, 80)}${result ? ` → ${result.code}` : ''}`;
    if (action === 'write') return String(a.path || '').slice(0, 120);
    if (action === 'read' || action === 'list') return String(a.path || '').slice(0, 120);
    if (action === 'open') return String(a.target || '').slice(0, 120);
    if (action === 'web') return `${a.act || 'search'} ${String(a.q || a.url || '').slice(0, 100)}`;
    if (action === 'browser') return `${a.act || 'tabs'} ${String(a.url || a.selector || '').slice(0, 100)}`;
    if (action === 'patch') return `${a.act || 'preview'} ${String(a.path || '').slice(0, 100)}`;
    return String(JSON.stringify(a)).slice(0, 120);
  }

  async function undo() {
    if (!lastUndo) return { ok: false, error: 'nothing to undo' };
    return act('undo', { id: lastUndo });
  }

  async function status() {
    return act('status', {});
  }

  /* Anything a plan step needs, in one place. */
  const shortcuts = {
    ls: (p) => act('list', { path: p || '~' }),
    read: (p) => act('read', { path: p }),
    write: (p, text) => act('write', { path: p, text }),
    run: (cmd) => act('shell', { command: cmd }),
    /* internet: read only, the bridge refuses private addresses */
    search: (q, limit) => act('web', { act: 'search', q, limit }),
    fetch: (url) => act('web', { act: 'fetch', url }),
    /* the user's own Chrome */
    tabs: () => act('browser', { act: 'tabs' }),
    goto: (url) => act('browser', { act: 'goto', url }),
    pageText: (limit) => act('browser', { act: 'read', limit }),
    click: (selector) => act('browser', { act: 'click', selector }),
    typeInto: (selector, text, submit) => act('browser', { act: 'type', selector, text, submit: !!submit }),
    key: (name) => act('browser', { act: 'key', key: name }),
    shot: (full) => act('browser', { act: 'shot', full: !!full }),
    /* her own source: preview first, then apply */
    preview: (p, find, replace) => act('patch', { path: p, find, replace }),
    patchFile: (p, find, replace) => act('patch', { path: p, find, replace, act: 'apply' }),
    open: (target) => act('open', { target }),
    screenshot: () => act('screenshot', {}),
    notify: (title, body) => act('notify', { title, body }),
    undo,
  };

  const api = {
    state: () => state,
    error: () => lastError,
    info: () => info,
    settings: () => settings,
    save,
    ping,
    pair,
    act,
    undo,
    status,
    lastUndoId: () => lastUndo,
    shortcuts,
    linked: () => state === 'linked',
    onState: null,
    onSettings: null,
    init() {
      if (settings.auto && settings.token) ping();
      return settings;
    },
  };

  window.ELLA = window.ELLA || {};
  window.ELLA.bridge = api;
})();
