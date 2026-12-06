/* ELLA · desk — free-form glass cards, word-by-word captions, command bar.
   ROSÉ-style layout: mono-titled cards with corner brackets, the reactor emblem,
   and a pill bar that actually drives voice, camera, hands and view state. */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const KEY = 'ella.desk.v1';
  const NS = 'http://www.w3.org/2000/svg';
  const phone = () => window.matchMedia('(max-width:760px)').matches;

  /* ── emblem: ticks + roman numerals (ROSE-style ring) ───── */
  (function emblem() {
    const g = $('emblemTicks');
    if (!g) return;
    const numerals = ['XII', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X', 'XI'];
    for (let i = 0; i < 72; i++) {
      const a = (i / 72) * Math.PI * 2 - Math.PI / 2;
      const long = i % 6 === 0;
      const r1 = long ? 112 : 124;
      const line = document.createElementNS(NS, 'line');
      line.setAttribute('x1', (200 + Math.cos(a) * r1).toFixed(2));
      line.setAttribute('y1', (200 + Math.sin(a) * r1).toFixed(2));
      line.setAttribute('x2', (200 + Math.cos(a) * 132).toFixed(2));
      line.setAttribute('y2', (200 + Math.sin(a) * 132).toFixed(2));
      line.setAttribute('stroke', long ? 'rgba(255,95,158,.75)' : 'rgba(255,95,158,.26)');
      line.setAttribute('stroke-width', long ? '1.4' : '.7');
      g.appendChild(line);
    }
    numerals.forEach((n, i) => {
      const a = (i / 12) * Math.PI * 2 - Math.PI / 2;
      const t = document.createElementNS(NS, 'text');
      t.setAttribute('x', (200 + Math.cos(a) * 100).toFixed(2));
      t.setAttribute('y', (200 + Math.sin(a) * 100 + 3).toFixed(2));
      t.setAttribute('text-anchor', 'middle');
      t.setAttribute('font-family', 'JetBrains Mono, monospace');
      t.setAttribute('font-size', '7');
      t.setAttribute('letter-spacing', '.12em');
      t.setAttribute('fill', 'rgba(255,214,230,.55)');
      t.textContent = n;
      g.appendChild(t);
    });
  })();

  /* ── persisted layout ──────────────────────────────────── */
  function loadLayout() {
    try {
      const raw = JSON.parse(localStorage.getItem(KEY) || '{}');
      return raw && Array.isArray(raw.order) ? raw : null;
    } catch (e) { return null; }
  }
  let pushTimer = null;
  function pushLayout(layout) {
    const A = window.ELLA && ELLA.api;
    if (!A || !A.online) return;
    clearTimeout(pushTimer);
    pushTimer = setTimeout(() => { A.kvPut('desk', 'layout', layout).catch(() => {}); }, 800);
  }

  /* A phone with a cleared cache should still open the desk you arranged on the PC. */
  async function hydrateLayout() {
    if (loadLayout()) return;
    const A = window.ELLA && ELLA.api;
    if (!A) return;
    try {
      if (!(await A.probe())) return;
      const remote = await A.kvAll('desk');
      if (remote && remote.layout && Array.isArray(remote.layout.order)) {
        localStorage.setItem(KEY, JSON.stringify(remote.layout));
      }
    } catch (e) { /* first run, no desk on the server yet */ }
  }

  function saveLayout() {
    const layout = { order: [], pos: {} };
    document.querySelectorAll('#deskStage .dcard').forEach((el) => {
      const type = el.dataset.type;
      layout.order.push(type);
      layout.pos[type] = {
        x: parseInt(el.style.left, 10) || 0,
        y: parseInt(el.style.top, 10) || 0,
        w: parseInt(el.style.width, 10) || 220,
        h: parseInt(el.style.height, 10) || 120,
      };
    });
    try { localStorage.setItem(KEY, JSON.stringify(layout)); } catch (e) { /* private mode */ }
    pushLayout(layout);
  }

  function hhmm(d) {
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => (
      { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
    ));
  }
  function clamp(n, a, b) { return Math.max(a, Math.min(b, n)); }

  /* ── card registry: every card reads real state, none fakes ── */
  const CARDS = {
    clock: {
      name: 'CLOCK · SESSION', w: 210, h: 120,
      mount(b) {
        b.innerHTML = '<div class="d-num" data-t>--:--</div>'
          + '<div class="d-k" data-d>—</div>'
          + '<div class="d-row" style="margin-top:6px"><span class="d-k">UPTIME</span><b data-u>0m</b></div>'
          + '<div class="d-row"><span class="d-k">PRESENCE</span><b data-p>IDLE</b></div>';
      },
      tick(b) {
        const now = new Date();
        const q = (s) => b.querySelector(s);
        q('[data-t]').textContent = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        q('[data-d]').textContent = now.toLocaleDateString([], { weekday: 'short', day: '2-digit', month: 'short' });
        const up = Math.floor((performance.now() - (window.__ellaBoot || performance.now())) / 60000);
        q('[data-u]').textContent = up > 59 ? `${Math.floor(up / 60)}h ${up % 60}m` : `${up}m`;
        const pres = $('presenceText');
        q('[data-p]').textContent = pres ? pres.textContent : 'IDLE';
      },
    },

    device: {
      name: 'DEVICE · HEALTH', w: 240, h: 168,
      mount(b) {
        b.innerHTML = '<div class="d-row"><span class="d-k">BATTERY</span><b data-bat>—</b></div>'
          + '<div class="d-bar"><i data-batbar style="width:0%"></i></div>'
          + '<div class="d-row"><span class="d-k">NETWORK</span><b data-net>—</b></div>'
          + '<div class="d-row"><span class="d-k">JS HEAP</span><b data-heap>—</b></div>'
          + '<div class="d-row"><span class="d-k">FPS</span><b data-fps>—</b></div>';
        this.frames = 0; this.last = performance.now();
      },
      tick(b) {
        const q = (s) => b.querySelector(s);
        if (navigator.getBattery) {
          navigator.getBattery().then((bat) => {
            if (!b.isConnected) return;
            const pct = Math.round(bat.level * 100);
            q('[data-bat]').textContent = `${pct}%${bat.charging ? ' ⚡' : ''}`;
            q('[data-batbar]').style.width = pct + '%';
          }).catch(() => {});
        } else {
          q('[data-bat]').textContent = 'n/a';
        }
        const c = navigator.connection;
        q('[data-net]').textContent = c ? `${c.effectiveType || '—'}${c.downlink ? ' · ' + c.downlink + 'Mb' : ''}` : 'n/a';
        const m = performance.memory;
        q('[data-heap]').textContent = m ? `${Math.round(m.usedJSHeapSize / 1048576)}MB` : 'n/a';
        this.frames += 1;
        const now = performance.now();
        if (now - this.last > 1000) {
          q('[data-fps]').textContent = Math.round((this.frames * 1000) / (now - this.last));
          this.frames = 0; this.last = now;
        }
      },
    },

    voice: {
      name: 'VOICE · CHAIN', w: 260, h: 196,
      mount(b) {
        const v = window.ELLA && ELLA.voice;
        const s = v ? v.settings : {};
        const emo = v && v.emotionList ? v.emotionList() : [];
        b.innerHTML = '<div class="d-num" style="font-size:18px">' + esc(v ? v.currentVoiceLabel() : 'offline') + '</div>'
          + '<div class="d-row"><span class="d-k">EMOTION</span><b data-e>' + esc(s.emotion || 'warm') + '</b></div>'
          + '<div class="d-row"><span class="d-k">INTENSITY</span><b>' + Math.round((s.intensity || 0) * 100) + '%</b></div>'
          + '<div style="display:flex;flex-wrap:wrap;gap:4px;margin-top:7px" data-emo></div>';
        const host = b.querySelector('[data-emo]');
        emo.forEach((e) => {
          const btn = document.createElement('button');
          btn.className = 'd-btn' + (e === s.emotion ? ' is-on' : '');
          btn.type = 'button';
          btn.textContent = e;
          btn.addEventListener('click', () => {
            if (!window.ELLA || !ELLA.voice) return;
            ELLA.voice.updateSettings({ emotion: e });
            host.querySelectorAll('button').forEach((x) => x.classList.toggle('is-on', x === btn));
            b.querySelector('[data-e]').textContent = e;
          });
          host.appendChild(btn);
        });
      },
      tick(b) {
        const v = window.ELLA && ELLA.voice;
        if (!v) return;
        const label = b.querySelector('.d-num');
        if (label) label.textContent = v.currentVoiceLabel();
      },
    },

    spectrum: {
      name: 'VOICE · SPECTRUM', w: 300, h: 150,
      mount(b) {
        b.innerHTML = '<canvas></canvas>';
      },
      tick(b) {
        const c = b.querySelector('canvas');
        if (!c) return;
        const dpr = Math.min(2, window.devicePixelRatio || 1);
        const w = c.clientWidth || 240;
        const h = c.clientHeight || 80;
        if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
          c.width = Math.round(w * dpr);
          c.height = Math.round(h * dpr);
        }
        const g = c.getContext('2d');
        g.setTransform(dpr, 0, 0, dpr, 0, 0);
        g.clearRect(0, 0, w, h);
        const bins = (window.ELLA && ELLA.voice && ELLA.voice.bins) || new Uint8Array(64);
        const n = Math.min(48, bins.length);
        const bw = w / n;
        for (let i = 0; i < n; i++) {
          const v = (bins[i] || 0) / 255;
          const bh = Math.max(1, v * (h - 4));
          const grd = g.createLinearGradient(0, h, 0, h - bh);
          grd.addColorStop(0, 'rgba(111,240,255,.85)');
          grd.addColorStop(1, 'rgba(255,95,158,.9)');
          g.fillStyle = grd;
          g.fillRect(i * bw + 1, h - bh, Math.max(1, bw - 3), bh);
        }
        g.strokeStyle = 'rgba(120,180,215,.18)';
        g.lineWidth = 1;
        g.beginPath(); g.moveTo(0, h - 0.5); g.lineTo(w, h - 0.5); g.stroke();
      },
    },

    memory: {
      name: 'MEMORY · STORE', w: 280, h: 168,
      mount(b) { b.innerHTML = '<div data-body>—</div>'; },
      tick(b) {
        const brain = window.ELLA && ELLA.brain;
        const host = b.querySelector('[data-body]');
        if (!brain || !host) return;
        const all = brain.mem.all();
        const rows = all.slice(0, 3).map((m) => `<li><b>${esc((m.kind || 'fact'))}</b> · ${esc(m.text).slice(0, 70)}</li>`).join('');
        host.innerHTML = `<div class="d-row"><span class="d-k">ENTRIES</span><b>${all.length}</b></div>`
          + `<ul class="d-list">${rows || '<li>nothing saved yet</li>'}</ul>`;
      },
    },

    missions: {
      name: 'MISSIONS · PLAN', w: 280, h: 170,
      mount(b) { b.innerHTML = '<div data-body>—</div>'; },
      tick(b) {
        const host = b.querySelector('[data-body]');
        const h2 = window.ELLA && ELLA.hands2;
        if (!host) return;
        const plan = (() => {
          try {
            if (ELLA.tasks && ELLA.tasks.plan) return ELLA.tasks.plan() || null;
            if (h2 && h2.missions) return h2.missions() || null;
          } catch (e) { /* not ready */ }
          return null;
        })();
        const steps = plan && plan.steps ? plan.steps : [];
        if (!steps.length) {
          host.innerHTML = '<div class="d-k">no plan yet</div><p style="margin:6px 0 0;color:var(--dim)">ask her for an outcome and the steps land here.</p>';
          return;
        }
        host.innerHTML = `<div class="d-row"><span class="d-k">GOAL</span><b>${esc(String(plan.goal || '').slice(0, 40))}</b></div>`
          + '<ol class="d-list" style="padding-left:14px">'
          + steps.slice(0, 4).map((s) => `<li>${esc(`${s.kind || 'step'}${s.status ? ' · ' + s.status : ''}`)}</li>`).join('')
          + '</ol>';
      },
    },

    cost: {
      name: 'COST · LATENCY', w: 250, h: 160,
      mount(b) { b.innerHTML = '<div data-body>—</div>'; },
      tick(b) {
        const host = b.querySelector('[data-body]');
        const tel = window.ELLA && ELLA.telemetry;
        if (!host || !tel) return;
        const s = tel.summary();
        host.innerHTML = `<div class="d-num" style="font-size:22px">$${(s.cost || 0).toFixed(s.cost < 0.1 ? 4 : 2)}<small> TODAY</small></div>`
          + `<div class="d-row"><span class="d-k">CALLS</span><b>${s.calls}</b></div>`
          + `<div class="d-row"><span class="d-k">SUCCESS</span><b>${(s.success * 100).toFixed(0)}%</b></div>`
          + `<div class="d-row"><span class="d-k">P95</span><b>${s.p95 || '—'}ms</b></div>`;
      },
    },

    bridge: {
      name: 'HANDS · BRIDGE', w: 250, h: 150,
      mount(b) { b.innerHTML = '<div data-body>—</div>'; },
      tick(b) {
        const host = b.querySelector('[data-body]');
        const chip = $('bridgeChip');
        if (!host) return;
        const state = chip ? (chip.dataset.state || 'off') : 'off';
        const audit = (window.ELLA && ELLA.brain && ELLA.brain.audit) ? ELLA.brain.audit.all() : [];
        host.innerHTML = `<div class="d-row"><span class="d-k">LINK</span><b style="color:${state === 'on' ? 'var(--cyan)' : 'var(--dim)'}">${state.toUpperCase()}</b></div>`
          + `<div class="d-row"><span class="d-k">AUDIT</span><b>${audit.length}</b></div>`
          + `<button class="d-btn" type="button" data-pair style="margin-top:8px">PAIR A DEVICE</button>`;
        host.querySelector('[data-pair]').addEventListener('click', () => {
          const btn = document.querySelector('[data-act="drawer"][data-tab="hands"]');
          if (btn) btn.click();
          else if (window.ELLA && ELLA.pair && ELLA.pair.open) ELLA.pair.open();
        });
      },
    },

    camera: {
      name: 'EYES · CAMERA', w: 300, h: 210,
      mount(b, el) {
        b.innerHTML = '<video class="dcam" playsinline muted></video>'
          + '<div style="display:flex;gap:6px;margin-top:6px"><button class="d-btn" type="button" data-on>START</button>'
          + '<button class="d-btn" type="button" data-off>STOP</button></div>';
        const video = b.querySelector('video');
        const on = b.querySelector('[data-on]');
        const off = b.querySelector('[data-off]');
        let stream = null;
        const stop = () => {
          if (stream) stream.getTracks().forEach((t) => t.stop());
          stream = null; video.srcObject = null;
          on.classList.remove('is-on');
        };
        on.addEventListener('click', async () => {
          if (stream) return;
          if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            b.querySelector('.d-k') || (video.replaceWith(Object.assign(document.createElement('p'), { textContent: 'no camera here' })));
            return;
          }
          try {
            stream = await navigator.mediaDevices.getUserMedia({ video: { width: 480, facingMode: 'user' }, audio: false });
            video.srcObject = stream;
            await video.play().catch(() => {});
            on.classList.add('is-on');
          } catch (e) {
            video.replaceWith(Object.assign(document.createElement('p'), { className: 'd-k', textContent: 'camera refused: ' + e.message }));
          }
        });
        off.addEventListener('click', stop);
        el.addEventListener('remove', stop);
        const obs = new MutationObserver(() => {
          if (!el.isConnected) { stop(); obs.disconnect(); }
        });
        obs.observe(document.body, { childList: true, subtree: true });
      },
    },

    notes: {
      name: 'CAPTURE · NOTE', w: 280, h: 190,
      mount(b) {
        b.innerHTML = '<textarea class="dnote" placeholder="type · ctrl+enter saves to memory"></textarea>'
          + '<div style="display:flex;gap:6px;margin-top:6px;align-items:center">'
          + '<button class="d-btn" type="button" data-save>REMEMBER</button><span class="d-k" data-msg></span></div>';
        const ta = b.querySelector('textarea');
        const msg = b.querySelector('[data-msg]');
        const save = () => {
          const text = ta.value.trim();
          if (!text) return;
          if (window.ELLA && ELLA.brain && ELLA.brain.mem) ELLA.brain.mem.add(text);
          ta.value = '';
          msg.textContent = 'saved · ' + hhmm(new Date());
        };
        b.querySelector('[data-save]').addEventListener('click', save);
        ta.addEventListener('keydown', (e) => {
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); }
        });
      },
    },

    focus: {
      name: 'FOCUS · 25/5', w: 220, h: 170,
      mount(b) {
        b.innerHTML = '<div class="d-num" data-t>25:00</div>'
          + '<div class="d-k" data-phase>ready</div>'
          + '<div class="d-bar"><i data-bar style="width:0%"></i></div>'
          + '<div style="display:flex;gap:5px;margin-top:7px">'
          + '<button class="d-btn" type="button" data-run>START</button>'
          + '<button class="d-btn" type="button" data-reset>RESET</button></div>';
        const state = { left: 25 * 60000, run: false, work: true, tick: null };
        const render = () => {
          const m = Math.floor(state.left / 60000);
          const s = Math.floor((state.left % 60000) / 1000);
          b.querySelector('[data-t]').textContent = `${m}:${String(s).padStart(2, '0')}`;
          b.querySelector('[data-bar]').style.width = (100 - (state.left / (25 * 60000)) * 100) + '%';
          b.querySelector('[data-phase]').textContent = state.run ? (state.work ? 'deep work' : 'break') : 'paused';
        };
        const flip = () => {
          const say = window.ELLA && ELLA.voice;
          if (state.work) {
            state.left = 5 * 60000; state.work = false;
            if (say) say.speak('Twenty-five minutes done. Stand up, five minute break.');
          } else {
            state.left = 25 * 60000; state.work = true;
            if (say) say.speak('Break over. Back to it.');
          }
        };
        const loop = () => {
          if (!state.run) return;
          state.left -= 1000;
          if (state.left <= 0) { flip(); }
          render();
          state.tick = setTimeout(loop, 1000);
        };
        b.querySelector('[data-run]').addEventListener('click', (e) => {
          state.run = !state.run;
          e.currentTarget.textContent = state.run ? 'PAUSE' : 'START';
          if (state.run) loop(); else clearTimeout(state.tick);
          render();
        });
        b.querySelector('[data-reset]').addEventListener('click', () => {
          state.run = false; state.work = true; state.left = 25 * 60000;
          clearTimeout(state.tick);
          b.querySelector('[data-run]').textContent = 'START';
          render();
        });
        render();
      },
    },

    weather: {
      name: 'WEATHER · LOCAL', w: 220, h: 140,
      mount(b) {
        b.innerHTML = '<div class="d-num" data-t>—<small>°C</small></div>'
          + '<div class="d-k" data-c>locating…</div>'
          + '<div class="d-row"><span class="d-k">WIND</span><b data-w>—</b></div>';
        const paint = (lat, lon) => {
          fetch(`https://api.open-meteo.com/v1/forecast?latitude=${lat}&longitude=${lon}&current=temperature_2m,weather_code,wind_speed_10m&timezone=auto`)
            .then((r) => (r.ok ? r.json() : Promise.reject(new Error('HTTP ' + r.status))))
            .then((j) => {
              const c = j.current || {};
              b.querySelector('[data-t]').innerHTML = `${Math.round(c.temperature_2m)}<small>°C</small>`;
              b.querySelector('[data-c]').textContent = WEATHER[c.weather_code] || 'code ' + c.weather_code;
              b.querySelector('[data-w]').textContent = `${Math.round(c.wind_speed_10m)} km/h`;
            })
            .catch((e) => { b.querySelector('[data-c]').textContent = 'offline · ' + e.message; });
        };
        if (!navigator.geolocation) { b.querySelector('[data-c]').textContent = 'no geolocation'; return; }
        navigator.geolocation.getCurrentPosition(
          (p) => paint(p.coords.latitude, p.coords.longitude),
          () => { b.querySelector('[data-c]').textContent = 'location refused'; },
          { timeout: 8000, maximumAge: 600000 },
        );
      },
    },
  };

  const WEATHER = {
    0: 'clear', 1: 'mostly clear', 2: 'partly cloudy', 3: 'overcast',
    45: 'fog', 48: 'rime fog', 51: 'light drizzle', 53: 'drizzle', 55: 'heavy drizzle',
    61: 'light rain', 63: 'rain', 65: 'heavy rain', 71: 'light snow', 73: 'snow', 75: 'heavy snow',
    80: 'showers', 81: 'showers', 82: 'heavy showers', 95: 'thunderstorm', 96: 'thunder + hail',
  };

  /* ── card creation, drag, resize, z-order ──────────────── */
  let zTop = 3;
  function spawn(type, rect) {
    const def = CARDS[type];
    const stage = $('deskStage');
    if (!def || !stage || stage.querySelector(`.dcard[data-type="${type}"]`)) {
      const existing = stage && stage.querySelector(`.dcard[data-type="${type}"]`);
      if (existing) { existing.classList.add('is-front'); existing.style.zIndex = ++zTop; }
      return null;
    }
    const el = document.createElement('div');
    el.className = 'dcard is-front';
    el.dataset.type = type;
    el.style.zIndex = ++zTop;
    const x = rect ? rect.x : 26 + ((zTop * 34) % 220);
    const y = rect ? rect.y : 26 + ((zTop * 28) % 180);
    el.style.left = x + 'px';
    el.style.top = y + 'px';
    el.style.width = (rect ? rect.w : def.w) + 'px';
    el.style.height = (rect ? rect.h : def.h) + 'px';
    el.innerHTML = `<div class="dcard-h"><span class="dot"></span><h3>${esc(def.name)}</h3>`
      + '<div class="acts"><button type="button" data-a="close" aria-label="Close card">×</button></div></div>'
      + '<div class="dcard-b"></div><div class="dcard-r" aria-hidden="true"></div>';

    const body = el.querySelector('.dcard-b');
    if (def.mount) def.mount(body, el);
    el.addEventListener('pointerdown', () => {
      if (el.classList.contains('is-front')) return;
      document.querySelectorAll('.dcard.is-front').forEach((c) => c.classList.remove('is-front'));
      el.classList.add('is-front');
      el.style.zIndex = ++zTop;
    });
    el.querySelector('[data-a="close"]').addEventListener('click', (e) => {
      e.stopPropagation();
      el.remove();
      saveLayout();
    });

    if (!phone()) {
      dragable(el, el.querySelector('.dcard-h'));
      resizable(el, el.querySelector('.dcard-r'));
    }
    stage.appendChild(el);
    if (def.tick) def.tick(body, el);
    return el;
  }

  function dragable(el, grip) {
    let start = null;
    grip.addEventListener('pointerdown', (e) => {
      if (e.target.closest('button')) return;
      const stage = $('deskStage');
      const maxX = Math.max(0, stage.clientWidth - 120);
      const maxY = Math.max(0, stage.clientHeight - 60);
      start = {
        px: e.clientX, py: e.clientY,
        x: parseInt(el.style.left, 10) || 0,
        y: parseInt(el.style.top, 10) || 0,
      };
      el.classList.add('is-drag');
      el.setPointerCapture(e.pointerId);
      const move = (ev) => {
        el.style.left = clamp(start.x + ev.clientX - start.px, -40, maxX) + 'px';
        el.style.top = clamp(start.y + ev.clientY - start.py, 0, maxY) + 'px';
      };
      const up = () => {
        el.classList.remove('is-drag');
        grip.removeEventListener('pointermove', move);
        grip.removeEventListener('pointerup', up);
        grip.removeEventListener('pointercancel', up);
        saveLayout();
      };
      grip.addEventListener('pointermove', move);
      grip.addEventListener('pointerup', up);
      grip.addEventListener('pointercancel', up);
    });
  }

  function resizable(el, handle) {
    handle.addEventListener('pointerdown', (e) => {
      e.stopPropagation();
      const start = {
        px: e.clientX, py: e.clientY,
        w: parseInt(el.style.width, 10) || 220,
        h: parseInt(el.style.height, 10) || 120,
      };
      handle.setPointerCapture(e.pointerId);
      const move = (ev) => {
        el.style.width = clamp(start.w + ev.clientX - start.px, 170, 720) + 'px';
        el.style.height = clamp(start.h + ev.clientY - start.py, 96, 620) + 'px';
      };
      const up = () => {
        handle.removeEventListener('pointermove', move);
        handle.removeEventListener('pointerup', up);
        handle.removeEventListener('pointercancel', up);
        saveLayout();
      };
      handle.addEventListener('pointermove', move);
      handle.addEventListener('pointerup', up);
      handle.addEventListener('pointercancel', up);
    });
  }

  const DEFAULT_ORDER = ['clock', 'device', 'voice', 'spectrum', 'memory', 'missions', 'cost', 'bridge'];
  const DEFAULT_POS = {
    clock: { x: 24, y: 22, w: 210, h: 128 },
    device: { x: 252, y: 22, w: 236, h: 168 },
    voice: { x: 24, y: 168, w: 256, h: 196 },
    spectrum: { x: 296, y: 232, w: 300, h: 140 },
    memory: { x: 24, y: 382, w: 278, h: 160 },
    missions: { x: 320, y: 382, w: 278, h: 160 },
    cost: { x: 618, y: 22, w: 242, h: 156 },
    bridge: { x: 618, y: 194, w: 242, h: 140 },
  };

  function buildDesk() {
    const stage = $('deskStage');
    if (!stage || stage.dataset.built === '1') return;
    stage.dataset.built = '1';
    const saved = loadLayout();
    const order = saved ? saved.order : DEFAULT_ORDER;
    order.forEach((type) => {
      if (!CARDS[type]) return;
      spawn(type, saved ? saved.pos[type] : DEFAULT_POS[type] || null);
    });
    // first tick for every card, then a 1s heartbeat for the cheap ones
    setInterval(() => {
      if (!document.body.contains(stage)) return;
      stage.querySelectorAll('.dcard').forEach((el) => {
        const def = CARDS[el.dataset.type];
        const body = el.querySelector('.dcard-b');
        if (def && def.tick && body && el.offsetParent !== null) {
          try { def.tick(body, el); } catch (e) { /* a dead card must not kill the loop */ }
        }
      });
    }, 1000);
    requestAnimationFrame(function spectrumLoop() {
      const el = stage.querySelector('.dcard[data-type="spectrum"] .dcard-b');
      if (el && el.offsetParent !== null && CARDS.spectrum.tick) {
        try { CARDS.spectrum.tick(el, null); } catch (e) { /* idle */ }
      }
      requestAnimationFrame(spectrumLoop);
    });
  }

  /* ── palette ───────────────────────────────────────────── */
  let palette = null;
  function togglePalette() {
    const stage = $('deskStage');
    if (!stage) return;
    if (palette && palette.isConnected) { palette.remove(); palette = null; return; }
    palette = document.createElement('div');
    palette.className = 'card-palette';
    Object.keys(CARDS).forEach((type) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = type;
      b.addEventListener('click', () => {
        spawn(type, null);
        saveLayout();
        palette.remove(); palette = null;
      });
      palette.appendChild(b);
    });
    stage.appendChild(palette);
    const off = (e) => {
      if (palette && !palette.contains(e.target) && e.target.id !== 'deskAdd') {
        palette.remove(); palette = null;
        document.removeEventListener('pointerdown', off);
      }
    };
    setTimeout(() => document.addEventListener('pointerdown', off), 0);
  }

  /* ── captions: word-by-word, driven by voice clauses ───── */
  let capTimer = null;
  let capIdle = null;
  function showCaptions(clause) {
    const el = $('captions');
    if (!el) return;
    if (!clause || !clause.text) {
      clearInterval(capTimer);
      clearTimeout(capIdle);
      capIdle = setTimeout(() => el.classList.remove('is-live'), 900);
      return;
    }
    if (window.ELLA && ELLA.upgrades && ELLA.upgrades.isOn && ELLA.upgrades.isOn('captions') === false) return;
    const words = String(clause.text).split(/\s+/).filter(Boolean);
    if (!words.length) return;
    el.innerHTML = words.map((w) => `<span class="w">${esc(w)}</span>`).join('');
    el.classList.add('is-live');
    clearInterval(capTimer);
    clearTimeout(capIdle);
    const t0 = performance.now();
    const dur = Math.max(450, clause.duration || words.length * 260);
    capTimer = setInterval(() => {
      const p = Math.min(1, (performance.now() - t0) / dur);
      const n = Math.min(words.length - 1, Math.floor(p * words.length));
      Array.prototype.forEach.call(el.children, (w, i) => {
        w.classList.toggle('is-now', i === n);
        w.classList.toggle('is-past', i < n);
      });
      if (p >= 1) clearInterval(capTimer);
    }, 55);
    capIdle = setTimeout(() => el.classList.remove('is-live'), dur + 1600);
  }

  function hookCaptions() {
    const v = window.ELLA && ELLA.voice;
    if (!v) return setTimeout(hookCaptions, 400);
    v.onClause = showCaptions;
  }

  /* ── command bar ───────────────────────────────────────── */
  const GAMMAS = ['', 'lo', 'hi'];
  let gammaIdx = 0;

  function pillOn(name, on) {
    const el = document.querySelector(`.pill[data-cmd="${name}"]`);
    if (el) el.classList.toggle('is-on', !!on);
  }

  function run(cmd) {
    const up = window.ELLA && ELLA.upgrades;
    switch (cmd) {
      case 'silent':
        if (up && up.toggle) pillOn('silent', up.toggle('dnd'));
        break;
      case 'talk': {
        const mic = $('micChip');
        if (mic) mic.click();
        break;
      }
      case 'clear': {
        const stage = $('deskStage');
        if (!stage) break;
        const on = stage.classList.toggle('is-clear');
        pillOn('clear', on);
        break;
      }
      case 'camera': {
        const tab = document.querySelector('.tab[data-view="desk"]');
        if (tab && !tab.classList.contains('is-active')) tab.click();
        buildDesk();
        spawn('camera', null);
        pillOn('camera', true);
        break;
      }
      case 'hands': {
        const btn = document.querySelector('[data-act="drawer"][data-tab="hands"]');
        if (btn) btn.click();
        break;
      }
      case 'gamma': {
        gammaIdx = (gammaIdx + 1) % GAMMAS.length;
        document.body.dataset.gamma = GAMMAS[gammaIdx] || '';
        pillOn('gamma', gammaIdx > 0);
        try { localStorage.setItem('ella.desk.gamma', String(gammaIdx)); } catch (e) { /* ignore */ }
        break;
      }
      case 'sys':
        if (up && up.open) up.open();
        break;
      default:
        break;
    }
  }

  function wireBar() {
    document.querySelectorAll('.pill[data-cmd]').forEach((p) => {
      p.addEventListener('click', () => run(p.dataset.cmd));
    });
    const add = $('deskAdd');
    if (add) add.addEventListener('click', togglePalette);
    document.querySelectorAll('.tab[data-view="desk"]').forEach((tab) => {
      tab.addEventListener('click', () => buildDesk());
    });
    try {
      gammaIdx = parseInt(localStorage.getItem('ella.desk.gamma') || '0', 10) || 0;
      if (gammaIdx) document.body.dataset.gamma = GAMMAS[gammaIdx] || '';
    } catch (e) { gammaIdx = 0; }
  }

  function boot() {
    wireBar();
    hookCaptions();
    window.__ellaBoot = performance.now();
    const up = window.ELLA && ELLA.upgrades;
    if (up && up.isOn) pillOn('silent', up.isOn('dnd'));
    hydrateLayout().finally(() => {
      if (document.querySelector('.deskview.is-active')) buildDesk();
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();

  window.ELLA = window.ELLA || {};
  ELLA.desk = { build: buildDesk, spawn, cards: () => Object.keys(CARDS), showCaptions };
})();
