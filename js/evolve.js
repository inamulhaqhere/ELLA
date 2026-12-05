/* ELLA · evolve — the client half of the ops layer.

   Everything here is additive and defensive: if a module is missing the feature
   turns itself off instead of throwing. Nothing in this file is required for the
   HUD to boot.

   What it adds to the page
   ------------------------
   tts cache       identical clauses are played from the Cache API, not re-bought
   barge-in        start talking and she stops mid-sentence, then listens again
   secret guard    a pasted key is caught before it reaches a model
   offline queue   a bridge action that fails offline is replayed when the link is back
   doc drop        drag a pdf/docx onto the page, it is indexed and summarised
   ops panel       digest, spend, provider health, entities (Ctrl+Shift+O)
   rtl             Urdu/Arabic/Hebrew captions switch direction instead of breaking
   a11y            live region for answers, skip link, visible focus, keyboard palace
   pwa             install prompt and a "new version" prompt
   helpers         regen, translate, citations, shell explain, review, action items,
                   triage rules, mcp registry, undo points, per-app voice profile
*/
(function () {
  'use strict';

  const ELLA = (window.ELLA = window.ELLA || {});
  const LS = {
    get(k, d) { try { const v = localStorage.getItem(k); return v ? JSON.parse(v) : d; } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* full or blocked */ } },
  };

  /* ── toast (self-contained; the app's own toast is private to app.js) ─── */
  function toast(title, text, tone) {
    let host = document.getElementById('evolve-toasts');
    if (!host) {
      host = document.createElement('div');
      host.id = 'evolve-toasts';
      host.setAttribute('role', 'status');
      host.setAttribute('aria-live', 'polite');
      host.style.cssText = 'position:fixed;right:14px;bottom:14px;display:flex;flex-direction:column;gap:8px;z-index:9999;max-width:320px';
      document.body.appendChild(host);
    }
    const el = document.createElement('div');
    el.style.cssText = 'background:rgba(10,14,22,.94);border:1px solid rgba(120,200,255,.28);border-radius:12px;'
      + 'padding:10px 12px;color:#dfefff;font:13px/1.35 system-ui,sans-serif;box-shadow:0 8px 24px rgba(0,0,0,.4)';
    if (tone === 'bad') el.style.borderColor = 'rgba(255,110,110,.5)';
    if (tone === 'good') el.style.borderColor = 'rgba(110,255,170,.45)';
    el.innerHTML = `<strong style="display:block;font-size:12px;letter-spacing:.06em;opacity:.85">${title}</strong>`
      + (text ? `<span>${text}</span>` : '');
    host.appendChild(el);
    setTimeout(() => el.remove(), 5200);
  }

  async function api(path, body, method) {
    const r = await fetch(path, {
      method: method || (body ? 'POST' : 'GET'),
      headers: body ? { 'content-type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!r.ok) throw new Error(`${path} ${r.status}`);
    return r.json();
  }

  /* ── TTS cache ───────────────────────────────────────────────────────── */
  const ttsCache = {
    enabled: 'caches' in window,
    hits: 0,
    misses: 0,
    async key(body) {
      const raw = new TextEncoder().encode(body);
      const buf = await crypto.subtle.digest('SHA-256', raw);
      return '/__ellatts/' + [...new Uint8Array(buf)].slice(0, 16).map((b) => b.toString(16).padStart(2, '0')).join('');
    },
    async install() {
      if (!this.enabled) return;
      const real = window.fetch.bind(window);
      const self = this;
      window.fetch = async function (input, init) {
        const url = typeof input === 'string' ? input : (input && input.url) || '';
        const isTts = /\/api\/tts(\?|$)/.test(url) && (init && init.method || 'GET').toUpperCase() === 'POST';
        if (!isTts || !(init && init.body)) return real(input, init);
        try {
          const cache = await caches.open('ella-tts-v1');
          const key = await self.key(String(init.body));
          const hit = await cache.match(key);
          if (hit) {
            self.hits += 1;
            return new Response(hit.body, { status: 200, headers: hit.headers });
          }
          const res = await real(input, init);
          if (res.ok) {
            self.misses += 1;
            const copy = res.clone();
            const buf = await copy.arrayBuffer();
            await cache.put(key, new Response(buf, { headers: res.headers }));
          }
          return res;
        } catch (e) {
          return real(input, init);
        }
      };
    },
    async stats() {
      if (!this.enabled) return { enabled: false };
      const cache = await caches.open('ella-tts-v1');
      const keys = await cache.keys();
      return { enabled: true, entries: keys.length, hits: this.hits, misses: this.misses };
    },
    async clear() {
      if (!this.enabled) return false;
      await caches.delete('ella-tts-v1');
      this.hits = this.misses = 0;
      return true;
    },
  };

  /* ── barge-in ────────────────────────────────────────────────────────── */
  const barge = {
    on: LS.get('ella.evolve.barge', true),
    ctx: null,
    stream: null,
    raf: 0,
    level: 0,
    threshold: 0.06,
    async start() {
      if (!this.on || this.stream) return false;
      try {
        this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      } catch (e) {
        return false;
      }
      const AC = window.AudioContext || window.webkitAudioContext;
      this.ctx = this.ctx || new AC();
      if (this.ctx.state === 'suspended') { try { await this.ctx.resume(); } catch (e) { /* ignore */ } }
      const src = this.ctx.createMediaStreamSource(this.stream);
      const an = this.ctx.createAnalyser();
      an.fftSize = 1024;
      src.connect(an);
      const buf = new Float32Array(an.fftSize);
      let hot = 0;
      const tick = () => {
        an.getFloatTimeDomainData(buf);
        let sum = 0;
        for (let i = 0; i < buf.length; i += 1) sum += buf[i] * buf[i];
        this.level = Math.sqrt(sum / buf.length);
        const v = ELLA.voice;
        if (v && v.isSpeaking && v.isSpeaking() && this.level > this.threshold) {
          hot += 1;
          if (hot > 6) {
            hot = 0;
            v.stop();
            if (ELLA.evolve.onBarge) { try { ELLA.evolve.onBarge(); } catch (e) { /* ignore */ } }
          }
        } else {
          hot = Math.max(0, hot - 1);
        }
        this.raf = requestAnimationFrame(tick);
      };
      tick();
      return true;
    },
    stop() {
      cancelAnimationFrame(this.raf);
      if (this.stream) this.stream.getTracks().forEach((t) => t.stop());
      this.stream = null;
      this.raf = 0;
    },
    toggle() {
      this.on = !this.on;
      LS.set('ella.evolve.barge', this.on);
      if (this.on) this.start(); else this.stop();
      return this.on;
    },
  };

  /* ── secret guard ────────────────────────────────────────────────────── */
  const SECRET_RX = [
    /\bsk-[A-Za-z0-9_-]{16,}\b/,
    /\b(?:ghp|gho|ghs|ghu)_[A-Za-z0-9]{20,}\b/,
    /\bgithub_pat_[A-Za-z0-9_]{20,}\b/,
    /\bAIza[0-9A-Za-z_-]{30,}\b/,
    /\bxox[baprs]-[A-Za-z0-9-]{10,}\b/,
    /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/,
    /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/,
  ];
  function scanSecrets(text) {
    const out = [];
    for (const rx of SECRET_RX) {
      const m = String(text || '').match(rx);
      if (m) out.push(m[0].slice(0, 4) + '…' + m[0].slice(-3));
    }
    return out;
  }
  function redact(text) {
    let out = String(text || '');
    for (const rx of SECRET_RX) out = out.replace(rx, (m) => m.slice(0, 4) + '…redacted');
    return out;
  }
  const guard = {
    armed: true,
    lastBlocked: null,
    check(el) {
      const text = el && typeof el.value === 'string' ? el.value : '';
      const hits = scanSecrets(text);
      if (!hits.length) return true;
      this.lastBlocked = { el, hits };
      toast('SECRET CAUGHT', `Us key ko bhejne se roka: ${hits.join(', ')}. Vault me rakho, chat me nahi.`, 'bad');
      return false;
    },
    redactNow() {
      if (!this.lastBlocked) return false;
      const { el } = this.lastBlocked;
      if (el) el.value = redact(el.value);
      this.lastBlocked = null;
      return true;
    },
    install() {
      document.addEventListener('submit', (e) => {
        if (!this.armed) return;
        const el = e.target.querySelector('textarea, input[type=text]');
        if (el && !this.check(el)) { e.preventDefault(); e.stopPropagation(); }
      }, true);
      document.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter' || e.shiftKey) return;
        const el = e.target;
        if (!el || el.tagName !== 'TEXTAREA' || !this.armed) return;
        if (!this.check(el)) { e.preventDefault(); e.stopPropagation(); }
      }, true);
      document.addEventListener('paste', (e) => {
        const el = e.target;
        /* A password field (the brain's own CLOUD KEY) is the one place a key belongs. */
        if (el && (el.type === 'password' || (el.closest && el.closest('[data-secret-ok]')))) return;
        const text = (e.clipboardData && e.clipboardData.getData('text')) || '';
        if (scanSecrets(text).length) {
          toast('SECRET IN CLIPBOARD', 'Paste roka gaya. Vault me save karo, warna chat me chala jayega.', 'bad');
          e.preventDefault();
        }
      }, true);
    },
  };

  /* ── offline queue for bridge actions ────────────────────────────────── */
  const queue = {
    key: 'ella.evolve.queue.v1',
    list() { return LS.get(this.key, []); },
    save(items) { LS.set(this.key, items.slice(0, 50)); },
    push(action, args) {
      const items = this.list();
      items.push({ action, args, at: Date.now(), tries: 0 });
      this.save(items);
      return items.length;
    },
    async replay() {
      const items = this.list();
      if (!items.length || !navigator.onLine) return 0;
      const B = ELLA.bridge;
      if (!B || !B.act) return 0;
      const left = [];
      let done = 0;
      for (const it of items) {
        try {
          const r = await B.act(it.action, it.args);
          if (r && (r.ok || r.blocked)) done += 1; else left.push({ ...it, tries: (it.tries || 0) + 1 });
        } catch (e) {
          left.push({ ...it, tries: (it.tries || 0) + 1 });
        }
        if (done > 20) break;
      }
      this.save(left.filter((i) => (i.tries || 0) < 5));
      if (done) toast('QUEUE REPLAYED', `${done} queued action${done > 1 ? 's' : ''} ran.`, 'good');
      return done;
    },
    install() {
      const B = ELLA.bridge;
      if (!B || !B.act || B.act.__queued) return;
      const real = B.act.bind(B);
      const self = this;
      B.act = async function (action, args) {
        try {
          return await real(action, args);
        } catch (e) {
          const offline = !navigator.onLine || /fetch|network|failed/i.test(String(e && e.message));
          if (!offline) throw e;
          const n = self.push(action, args);
          toast('OFFLINE', `"${action}" queue me hai (${n}). Link aane par chalega.`);
          return { ok: false, queued: true, error: 'offline' };
        }
      };
      B.act.__queued = true;
      window.addEventListener('online', () => self.replay());
      setInterval(() => self.replay(), 45000);
    },
  };

  /* ── document drop ───────────────────────────────────────────────────── */
  async function ingestFile(file) {
    const buf = await file.arrayBuffer();
    const b64 = btoa(String.fromCharCode(...new Uint8Array(buf)));
    const res = await api('/api/docs/ingest', { name: file.name, b64 });
    toast('INDEXED', `${res.title || file.name} · ${res.chunks || 0} chunks. ${res.outline && res.outline[0] ? res.outline[0] : ''}`, 'good');
    return res;
  }
  function installDrop() {
    window.addEventListener('dragover', (e) => {
      if (e.dataTransfer && [...e.dataTransfer.types].includes('Files')) e.preventDefault();
    });
    window.addEventListener('drop', async (e) => {
      if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
      e.preventDefault();
      for (const f of [...e.dataTransfer.files].slice(0, 3)) {
        try { await ingestFile(f); } catch (err) { toast('INGEST FAILED', `${f.name}: ${err.message}`, 'bad'); }
      }
    });
  }

  /* ── rtl captions ────────────────────────────────────────────────────── */
  const RTL = /[\u0590-\u05FF\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]/;
  function directionOf(text) {
    const s = String(text || '');
    const rtl = (s.match(new RegExp(RTL.source, 'g')) || []).length;
    return rtl > Math.max(3, s.length * 0.2) ? 'rtl' : 'ltr';
  }
  function installRtl() {
    const v = ELLA.voice;
    if (!v || v.onClause && v.onClause.__rtl) return;
    const real = v.onClause;
    v.onClause = function (clause) {
      const cap = document.querySelector('.caption, #captions, [data-captions]');
      if (cap && clause && clause.text) {
        cap.setAttribute('dir', directionOf(clause.text));
        cap.style.textAlign = directionOf(clause.text) === 'rtl' ? 'right' : 'center';
      }
      if (real) return real(clause);
      return undefined;
    };
    v.onClause.__rtl = true;
  }

  /* ── accessibility ───────────────────────────────────────────────────── */
  function installA11y() {
    if (!document.getElementById('evolve-live')) {
      const live = document.createElement('div');
      live.id = 'evolve-live';
      live.setAttribute('aria-live', 'polite');
      live.setAttribute('aria-atomic', 'true');
      live.style.cssText = 'position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap';
      document.body.appendChild(live);
      const v = ELLA.voice;
      if (v) {
        const real = v.onClause;
        v.onClause = function (clause) {
          if (clause && clause.text) live.textContent = clause.text;
          if (real) return real(clause);
          return undefined;
        };
      }
    }
    if (!document.getElementById('evolve-skip')) {
      const a = document.createElement('a');
      a.id = 'evolve-skip';
      a.href = '#main, main, [role=main]';
      a.textContent = 'Skip to content';
      a.style.cssText = 'position:absolute;left:-999px;top:8px;z-index:10000;background:#0b1220;color:#cfeaff;padding:8px 12px;border-radius:8px';
      a.addEventListener('focus', () => { a.style.left = '8px'; });
      a.addEventListener('blur', () => { a.style.left = '-999px'; });
      document.body.prepend(a);
    }
    const style = document.createElement('style');
    style.textContent = ':focus-visible{outline:2px solid #7fd3ff;outline-offset:2px}';
    document.head.appendChild(style);
  }

  /* ── pwa ─────────────────────────────────────────────────────────────── */
  const pwa = { installEvent: null };
  function installPwa() {
    window.addEventListener('beforeinstallprompt', (e) => {
      e.preventDefault();
      pwa.installEvent = e;
      toast('INSTALL ELLA', 'Tap to add her to the home screen.', 'good');
    });
    window.addEventListener('appinstalled', () => { pwa.installEvent = null; });
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.addEventListener('message', (e) => {
        if (e.data && e.data.type === 'push-pending') {
          api('/api/push/pending').then((d) => (d.items || []).forEach((n) => toast(n.title, n.body))).catch(() => {});
        }
      });
    }
  }
  async function install() {
    if (pwa.installEvent) {
      pwa.installEvent.prompt();
      const choice = await pwa.installEvent.userChoice;
      pwa.installEvent = null;
      return choice && choice.outcome;
    }
    return null;
  }

  /* ── ops panel ───────────────────────────────────────────────────────── */
  let panel = null;
  function paintPanel(host, data) {
    const { digest, spend, health, entities } = data;
    const row = (k, v) => `<div style="display:flex;justify-content:space-between;gap:10px;padding:3px 0"><span style="opacity:.7">${k}</span><span>${v}</span></div>`;
    const bad = (health || []).filter((h) => !h.ok);
    host.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
        <strong style="letter-spacing:.14em;font-size:11px">ELLA · OPS</strong>
        <button id="evolve-close" style="background:none;border:0;color:#9fd8ff;cursor:pointer;font-size:15px">×</button>
      </div>
      <div style="font-size:12px;opacity:.85;margin-bottom:8px">${digest ? digest.line : 'digest unavailable'}</div>
      ${spend ? row('today', `$${(spend.total || 0).toFixed(4)}`) + row('forecast/mo', `$${(spend.forecast || 0).toFixed(2)}`) : ''}
      ${bad.length ? row('brains down', bad.map((b) => b.provider).join(', ')) : row('brains', 'all ok')}
      ${entities && entities.length ? row('top', entities.slice(0, 3).map((e) => e.name).join(' · ')) : ''}
      <div style="margin-top:8px;display:flex;gap:6px;flex-wrap:wrap">
        <button data-act="digest" style="font-size:11px">say digest</button>
        <button data-act="citations" style="font-size:11px">check links</button>
        <button data-act="tts" style="font-size:11px">voice cache</button>
      </div>`;
    host.querySelector('#evolve-close').onclick = () => host.remove();
    host.querySelectorAll('[data-act]').forEach((b) => {
      b.onclick = async () => {
        const act = b.dataset.act;
        try {
          if (act === 'digest' && digest && ELLA.voice) ELLA.voice.say(digest.line);
          if (act === 'citations') {
            const urls = [...document.querySelectorAll('a[href^="http"]')].map((a) => a.href).slice(0, 8);
            const r = await api('/api/ops/citations', { urls });
            toast('CITATIONS', `${r.results.filter((x) => x.ok).length}/${r.results.length} links alive`, 'good');
          }
          if (act === 'tts') {
            const s = await ttsCache.stats();
            toast('VOICE CACHE', `${s.entries || 0} clips · ${s.hits || 0} reused`);
          }
        } catch (e) { toast('OPS', e.message, 'bad'); }
      };
    });
  }
  async function openPanel() {
    if (panel) { panel.remove(); panel = null; return; }
    panel = document.createElement('div');
    panel.style.cssText = 'position:fixed;right:14px;top:64px;width:290px;z-index:9998;background:rgba(8,12,20,.96);'
      + 'border:1px solid rgba(120,200,255,.25);border-radius:14px;padding:12px 14px;color:#dceeff;'
      + 'font:12px/1.4 system-ui,sans-serif;box-shadow:0 12px 40px rgba(0,0,0,.5);backdrop-filter:blur(8px)';
    panel.textContent = 'loading…';
    document.body.appendChild(panel);
    try {
      const [digest, spend, health, entities] = await Promise.all([
        api('/api/ops/digest').catch(() => null),
        api('/api/ops/spend').catch(() => null),
        api('/api/ops/health').catch(() => []),
        api('/api/ops/entities').catch(() => []),
      ]);
      paintPanel(panel, {
        digest,
        spend: spend ? { total: spend.total, forecast: spend.forecast && spend.forecast.per_month } : null,
        health: health.providers || health,
        entities: entities.entities || entities,
      });
    } catch (e) {
      panel.textContent = 'ops backend not reachable';
    }
  }

  /* ── helper verbs ────────────────────────────────────────────────────── */
  const evolve = {
    toast,
    ttsCache,
    barge,
    guard,
    queue,
    directionOf,
    scanSecrets,
    redact,
    install,
    openPanel,
    async ingest(file) { return ingestFile(file); },

    async regen(question, opts) {
      // Same question, another brain: the honest way to compare answers.
      return api('/api/chat', { text: question, provider: (opts && opts.provider) || '', temp: 0.4 });
    },
    async translate(text, lang) {
      const r = await api('/api/chat', { text: `Translate to ${lang || 'Urdu'}. Reply with the translation only:\n\n${text}` });
      return r.text || r.answer || '';
    },
    async checkCitations(urls) { return api('/api/ops/citations', { urls: urls || [] }); },
    async explain(command) {
      return api('/api/chat', {
        text: `Explain what this shell command does, risk level, and whether it deletes anything. Do not run it.\n\n${command}`,
      });
    },
    async review(diff) {
      return api('/api/helpers/run', { agent: 'coder', task: `Review this diff, list real bugs with file and line:\n\n${diff}` });
    },
    async actionItems(transcript) {
      return api('/api/helpers/run', {
        agent: 'meet',
        task: `Pull the action items out of this meeting transcript, one line each, owner if named:\n\n${transcript}`,
      });
    },
    rules: {
      key: 'ella.evolve.rules.v1',
      all() { return LS.get(this.key, []); },
      add(rule) { const r = this.all(); r.push(rule); LS.set(this.key, r.slice(0, 40)); return r.length; },
      remove(i) { const r = this.all(); r.splice(i, 1); LS.set(this.key, r); return r.length; },
      apply(msg) {
        const text = String(msg || '').toLowerCase();
        for (const r of this.all()) {
          if (!r || !r.match) continue;
          if (text.includes(String(r.match).toLowerCase())) return r;
        }
        return null;
      },
    },
    mcp: {
      key: 'ella.evolve.mcp.v1',
      list() { return LS.get(this.key, []); },
      add(name, url) { const l = this.list(); l.push({ name, url, at: Date.now() }); LS.set(this.key, l); return l.length; },
      remove(name) { const l = this.list().filter((m) => m.name !== name); LS.set(this.key, l); return l.length; },
      async call(name, tool, args) {
        const entry = this.list().find((m) => m.name === name);
        if (!entry) throw new Error(`no MCP server called ${name}`);
        if (!ELLA.bridge || !ELLA.bridge.act) throw new Error('bridge not loaded');
        return ELLA.bridge.act('mcp', { server: entry.url, tool, args: args || {} });
      },
    },
    undo: {
      key: 'ella.evolve.undo.v1',
      all() { return LS.get(this.key, []); },
      note(id, label, at) {
        const l = this.all();
        l.unshift({ id, label, at: at || Date.now() });
        LS.set(this.key, l.slice(0, 20));
        return l.length;
      },
      async back(i) {
        const item = this.all()[i || 0];
        if (!item) return false;
        if (ELLA.bridge && ELLA.bridge.undo) return ELLA.bridge.undo(item.id);
        return false;
      },
    },
    voiceProfile: {
      key: 'ella.evolve.profile.v1',
      all() { return LS.get(this.key, {}); },
      set(app, level) { const a = this.all(); a[app] = level; LS.set(this.key, a); return a; },
      for(app) { return this.all()[app] || 1; },
      /* Calls and screen shares should not be narrated at full volume. */
      current() {
        const t = (document.title || '').toLowerCase();
        if (/meet|zoom|teams|call/.test(t)) return this.for('call') || 0.4;
        return 1;
      },
    },
    onBarge: null,
  };

  /* ── boot ────────────────────────────────────────────────────────────── */
  function boot() {
    ttsCache.install().catch(() => {});
    guard.install();
    installA11y();
    installPwa();
    installDrop();
    installRtl();
    queue.install();
    if (barge.on) {
      // The mic is only opened the first time she speaks, so an idle page costs nothing.
      const v = ELLA.voice;
      if (v) {
        const real = v.onClause;
        v.onClause = function (clause) {
          if (clause && barge.on && !barge.stream) barge.start();
          if (real) return real(clause);
          return undefined;
        };
      }
    }
    document.addEventListener('keydown', (e) => {
      if (e.ctrlKey && e.shiftKey && (e.key === 'o' || e.key === 'O')) { e.preventDefault(); openPanel(); }
      if (e.ctrlKey && e.shiftKey && (e.key === 'z' || e.key === 'Z')) { evolve.undo.back(0); }
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();

  ELLA.evolve = evolve;
})();
