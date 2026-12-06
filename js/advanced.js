/* ELLA · advanced — one panel over the fifty capabilities in server/advanced.py.
   The catalogue comes from /api/adv; each card says its own argument shape and
   the panel shows the real answer or the server's own refusal, never a guess. */
(function () {
  'use strict';

  const ELLA = (window.ELLA = window.ELLA || {});
  const GROUP_LABEL = {
    text: 'Text', code: 'Code & data', time: 'Time, money, numbers',
    files: 'Files', ops: 'Safety & ops', plan: 'Planning',
  };
  const state = { open: false, caps: [], groups: {}, busy: false, filter: '' };

  function base() {
    if (ELLA.api && typeof ELLA.api.base === 'function') return ELLA.api.base();
    if (ELLA.api && ELLA.api.base) return String(ELLA.api.base);
    return '';
  }

  async function call(path, body) {
    // ELLA.api.call carries the pairing token and parses the JSON; the raw path
    // is only for a page where api.js has not loaded.
    if (ELLA.api && typeof ELLA.api.call === 'function') {
      return ELLA.api.call(path, body
        ? { method: 'POST', body: body, timeout: 25000 }
        : { method: 'GET', timeout: 15000 });
    }
    const url = base() + path;
    const opt = body
      ? { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }
      : { method: 'GET' };
    const res = await fetch(url, opt);
    const text = await res.text();
    let data;
    try { data = text ? JSON.parse(text) : {}; } catch (_) { data = { detail: text.slice(0, 300) }; }
    if (!res.ok) {
      const why = (data && (data.detail || data.error)) || ('HTTP ' + res.status);
      throw new Error(typeof why === 'string' ? why : JSON.stringify(why));
    }
    return data;
  }

  function ensureStyles() {
    if (document.getElementById('advStyles')) return;
    const css = document.createElement('style');
    css.id = 'advStyles';
    css.textContent = `
.adv-fab{position:fixed;left:18px;bottom:96px;z-index:60;display:flex;align-items:center;gap:8px;
  padding:10px 14px;border-radius:999px;border:1px solid var(--line,rgba(255,255,255,.14));
  background:var(--panel-solid,#171512);color:var(--ink,#f3ece2);font:600 12px/1 var(--sans,system-ui);
  letter-spacing:.08em;text-transform:uppercase;cursor:pointer;box-shadow:0 18px 40px rgba(0,0,0,.34)}
.adv-fab:hover{border-color:var(--accent,#d9a05b);color:var(--accent,#d9a05b)}
.adv-fab i{width:7px;height:7px;border-radius:50%;background:var(--accent,#d9a05b)}
.adv-wrap{position:fixed;inset:0;z-index:70;display:none;background:rgba(12,10,8,.62);backdrop-filter:blur(6px)}
.adv-wrap.show{display:block}
.adv-panel{position:absolute;left:0;top:0;bottom:0;width:min(520px,100%);overflow:auto;
  background:var(--panel-solid,#171512);border-right:1px solid var(--line,rgba(255,255,255,.12));
  color:var(--ink,#f3ece2);padding:22px 20px 48px;font:400 14px/1.5 var(--sans,system-ui)}
.adv-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:14px}
.adv-head h2{margin:0;font:600 20px/1.2 var(--display,var(--sans,system-ui))}
.adv-head p{margin:4px 0 0;font-size:12px;color:var(--muted,#a89f93)}
.adv-close{border:0;background:none;color:var(--muted,#a89f93);font-size:22px;cursor:pointer;line-height:1}
.adv-search{width:100%;box-sizing:border-box;margin:0 0 16px;padding:9px 12px;border-radius:10px;
  border:1px solid var(--line,rgba(255,255,255,.14));background:rgba(255,255,255,.04);
  color:inherit;font:400 13px/1.3 var(--sans,system-ui)}
.adv-group{margin:0 0 16px}
.adv-group h4{margin:0 0 8px;font:600 11px/1 var(--sans,system-ui);letter-spacing:.14em;
  text-transform:uppercase;color:var(--muted,#a89f93)}
.adv-row{display:flex;align-items:baseline;gap:10px;width:100%;text-align:left;padding:8px 0;
  border:0;border-bottom:1px solid var(--line-soft,rgba(255,255,255,.06));background:none;
  color:inherit;font:inherit;cursor:pointer}
.adv-row:hover b{color:var(--accent,#d9a05b)}
.adv-row b{font-weight:600}
.adv-row span{font-size:11.5px;color:var(--muted,#a89f93);font-family:ui-monospace,monospace}
.adv-form{margin:6px 0 18px;padding:14px;border-radius:12px;border:1px solid var(--line,rgba(255,255,255,.14));
  background:rgba(255,255,255,.03)}
.adv-form h3{margin:0 0 2px;font:600 15px/1.3 var(--sans,system-ui)}
.adv-form .adv-shape{margin:0 0 10px;font:400 11.5px/1.4 ui-monospace,monospace;color:var(--muted,#a89f93)}
.adv-form textarea{width:100%;box-sizing:border-box;min-height:84px;padding:9px 11px;border-radius:9px;
  border:1px solid var(--line,rgba(255,255,255,.14));background:rgba(0,0,0,.28);color:inherit;
  font:400 12.5px/1.45 ui-monospace,monospace;resize:vertical}
.adv-actions{display:flex;gap:8px;align-items:center;margin-top:8px}
.adv-run{padding:8px 14px;border-radius:9px;border:1px solid var(--accent,#d9a05b);
  background:var(--accent,#d9a05b);color:#1a1410;font:600 12px/1 var(--sans,system-ui);cursor:pointer}
.adv-run[disabled]{opacity:.5;cursor:progress}
.adv-ghost{padding:8px 12px;border-radius:9px;border:1px solid var(--line,rgba(255,255,255,.14));
  background:none;color:inherit;font:600 12px/1 var(--sans,system-ui);cursor:pointer}
.adv-out{margin-top:10px;max-height:280px;overflow:auto;padding:10px;border-radius:9px;
  background:rgba(0,0,0,.3);font:400 12px/1.45 ui-monospace,monospace;white-space:pre-wrap;word-break:break-word}
.adv-out.bad{color:#f0a48a}
.adv-empty{color:var(--muted,#a89f93);font-size:13px}
@media (max-width:760px){.adv-fab{bottom:78px;left:14px;padding:9px 12px}}
.adv-fab.is-docked{position:static;flex:none;padding:6px 11px;border-radius:999px;
  font-family:var(--mono,ui-monospace,monospace);font-size:9.5px;letter-spacing:.13em;
  background:rgba(9,15,24,.72);color:var(--dim,#8b9bb4);border-color:var(--line,rgba(255,255,255,.14));
  box-shadow:none}
.adv-fab.is-docked:hover{background:rgba(20,30,45,.9)}
@media (max-width:760px){.adv-fab.is-docked{padding:5px 9px;font-size:9px;bottom:auto;left:auto}}
`;
    document.head.appendChild(css);
  }

  function mountFab() {
    ensureStyles();
    if (document.getElementById('advFab')) return;
    const btn = document.createElement('button');
    btn.id = 'advFab';
    btn.type = 'button';
    btn.className = 'adv-fab';
    btn.innerHTML = '<i></i><span>Tools</span>';
    btn.setAttribute('aria-label', 'Advanced tools');
    btn.onclick = () => (state.open ? closePanel() : openPanel());
    dock(btn);
  }

  /* A floating button ends up sitting on a card on small screens, so it lives in
   * the command strip with the other pills; it only floats if that strip is gone. */
  function dock(btn) {
    const bar = document.querySelector('.cmdbar');
    if (!bar) { document.body.appendChild(btn); return; }
    btn.classList.add('is-docked');
    bar.appendChild(btn);
  }

  function closePanel() {
    const wrap = document.getElementById('advWrap');
    if (wrap) wrap.classList.remove('show');
    state.open = false;
  }

  async function openPanel() {
    ensureStyles();
    let wrap = document.getElementById('advWrap');
    if (!wrap) {
      wrap = document.createElement('div');
      wrap.id = 'advWrap';
      wrap.className = 'adv-wrap';
      wrap.innerHTML = '<div class="adv-panel" role="dialog" aria-label="Advanced tools"></div>';
      wrap.addEventListener('click', (ev) => { if (ev.target === wrap) closePanel(); });
      document.body.appendChild(wrap);
    }
    wrap.classList.add('show');
    state.open = true;
    const panel = wrap.querySelector('.adv-panel');
    panel.innerHTML = '<div class="adv-head"><div><h2>Tools</h2><p>loading…</p></div>' +
      '<button type="button" class="adv-close" aria-label="Close">×</button></div>';
    panel.querySelector('.adv-close').onclick = closePanel;
    try {
      const data = await call('/api/adv');
      state.caps = data.capabilities || [];
      state.groups = data.groups || {};
      render(panel);
    } catch (err) {
      panel.querySelector('p').textContent = 'the local server is not answering — run the ELLA app on this PC';
      panel.insertAdjacentHTML('beforeend',
        '<p class="adv-empty">' + escapeHtml(err.message) + '</p>');
    }
  }

  function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function filterCaps() {
    const needle = state.filter.trim().toLowerCase();
    if (!needle) return state.caps;
    return state.caps.filter((c) => (c.name + ' ' + c.title + ' ' + c.args + ' ' + c.group)
      .toLowerCase().indexOf(needle) !== -1);
  }

  function render(panel) {
    panel.querySelector('.adv-head p').textContent =
      state.caps.length + ' capabilities · English, Hinglish, files and sums';

    let list = document.getElementById('advList');
    if (!list) {
      list = document.createElement('div');
      list.id = 'advList';
      panel.appendChild(list);
      const search = document.createElement('input');
      search.className = 'adv-search';
      search.type = 'search';
      search.placeholder = 'search tools…';
      search.setAttribute('aria-label', 'Search tools');
      search.oninput = () => { state.filter = search.value; fillList(list); };
      panel.insertBefore(search, list);
    }
    fillList(list);
  }

  function fillList(list) {
    const shown = filterCaps();
    if (!shown.length) {
      list.innerHTML = '<p class="adv-empty">nothing matches that search</p>';
      return;
    }
    const byGroup = {};
    shown.forEach((c) => { (byGroup[c.group] = byGroup[c.group] || []).push(c); });
    list.innerHTML = Object.keys(byGroup).map((group) => {
      const rows = byGroup[group].map((c) =>
        '<button type="button" class="adv-row" data-cap="' + escapeHtml(c.name) + '">' +
        '<b>' + escapeHtml(c.title) + '</b><span>' + escapeHtml(c.args) + '</span></button>').join('');
      return '<div class="adv-group"><h4>' + escapeHtml(GROUP_LABEL[group] || group) + '</h4>' + rows + '</div>';
    }).join('');
    list.querySelectorAll('.adv-row').forEach((row) => {
      row.onclick = () => openForm(list, row.dataset.cap);
    });
  }

  function openForm(list, name) {
    const cap = state.caps.find((c) => c.name === name);
    if (!cap) return;
    const old = document.getElementById('advForm');
    if (old) old.remove();
    const form = document.createElement('div');
    form.id = 'advForm';
    form.className = 'adv-form';
    form.innerHTML = '<h3>' + escapeHtml(cap.title) + '</h3>' +
      '<p class="adv-shape">' + escapeHtml(cap.args) + ' · <code>' + escapeHtml(cap.name) + '</code></p>' +
      '<textarea aria-label="Arguments as JSON" spellcheck="false">{}</textarea>' +
      '<div class="adv-actions"><button type="button" class="adv-run">Run</button>' +
      '<button type="button" class="adv-ghost">Close</button></div>' +
      '<div class="adv-out" hidden></div>';
    list.parentNode.insertBefore(form, list);
    const area = form.querySelector('textarea');
    const out = form.querySelector('.adv-out');
    const runBtn = form.querySelector('.adv-run');
    form.querySelector('.adv-ghost').onclick = () => form.remove();
    runBtn.onclick = () => runCap(cap, area, out, runBtn);
    area.focus();
  }

  async function runCap(cap, area, out, runBtn) {
    if (state.busy) return;
    let args;
    try {
      args = JSON.parse(area.value || '{}');
    } catch (err) {
      out.hidden = false;
      out.className = 'adv-out bad';
      out.textContent = 'that is not JSON: ' + err.message;
      return;
    }
    if (!args || typeof args !== 'object' || Array.isArray(args)) {
      out.hidden = false;
      out.className = 'adv-out bad';
      out.textContent = 'arguments must be a JSON object, like {"text": "hello"}';
      return;
    }
    state.busy = true;
    runBtn.disabled = true;
    out.hidden = false;
    out.className = 'adv-out';
    out.textContent = 'running…';
    try {
      const data = await call('/api/adv/' + encodeURIComponent(cap.name), { args });
      out.textContent = JSON.stringify(data.result, null, 2) + '\n· ' + data.ms + ' ms';
    } catch (err) {
      out.className = 'adv-out bad';
      out.textContent = err.message;
    } finally {
      state.busy = false;
      runBtn.disabled = false;
    }
  }

  const api = { open: openPanel, close: closePanel, catalog: () => state.caps, run: (name, args) => call('/api/adv/' + encodeURIComponent(name), { args: args || {} }) };

  ELLA.adv = api;

  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && state.open) closePanel();
  });

  function boot() {
    const start = () => mountFab();
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
  }

  boot();
})();
