/* ELLA · widgets — every canvas on the desk, driven by one animation loop. */
(function () {
  'use strict';

  const dpr = () => Math.min(window.devicePixelRatio || 1, 2);
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  const state = {
    amp: 0,          // 0..1 live voice amplitude
    presence: 'idle',
    t: 0,
    ledText: 'ELLA · HELLO, WORLD',
    ledScroll: 0,
    visible: new WeakMap(),
  };

  /* ── canvas plumbing ─────────────────────────────────── */
  function fit(canvas) {
    const box = canvas.getBoundingClientRect();
    if (!box.width || !box.height) return null;
    const scale = dpr();
    const w = Math.round(box.width * scale);
    const h = Math.round(box.height * scale);
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    const ctx = canvas.getContext('2d');
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    return { ctx, w: box.width, h: box.height };
  }

  function visible(canvas) {
    if (!canvas.isConnected) return false;
    const box = canvas.getBoundingClientRect();
    if (box.width < 2 || box.height < 2) return false;
    if (box.bottom < -60 || box.top > window.innerHeight + 60) return false;
    // inside a hidden .view?
    let node = canvas.parentElement;
    while (node && node !== document.body) {
      const cs = getComputedStyle(node);
      if (cs.display === 'none' || cs.visibility === 'hidden') return false;
      node = node.parentElement;
    }
    return true;
  }

  /* ── shared drawing helpers ──────────────────────────── */
  function grid(ctx, w, h, step, alpha, shift) {
    ctx.save();
    ctx.strokeStyle = `rgba(120,180,215,${alpha})`;
    ctx.lineWidth = 1;
    const off = (shift || 0) % step;
    for (let x = -off; x < w; x += step) {
      ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
    }
    for (let y = -off; y < h; y += step) {
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
    }
    ctx.restore();
  }

  function vignette(ctx, w, h) {
    const g = ctx.createRadialGradient(w / 2, h / 2, Math.min(w, h) * 0.2, w / 2, h / 2, Math.max(w, h) * 0.72);
    g.addColorStop(0, 'rgba(0,0,0,0)');
    g.addColorStop(1, 'rgba(0,0,0,.62)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
  }

  /* ── camera feed: synthetic depth room ───────────────── */
  function drawFeed(canvas, mode) {
    const c = fit(canvas);
    if (!c) return;
    const { ctx, w, h } = c;
    const t = state.t;

    ctx.clearRect(0, 0, w, h);
    const bg = ctx.createLinearGradient(0, 0, 0, h);
    bg.addColorStop(0, '#050e16');
    bg.addColorStop(1, '#02060a');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    // floor perspective grid
    const horizon = h * 0.42;
    ctx.strokeStyle = 'rgba(90,190,215,.16)';
    ctx.lineWidth = 1;
    for (let i = 0; i < 9; i++) {
      const p = i / 9;
      const y = horizon + Math.pow(p, 1.9) * (h - horizon) + ((t * 12) % 18) * p;
      ctx.globalAlpha = 0.55 - p * 0.4;
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
    }
    for (let i = -6; i <= 6; i++) {
      ctx.globalAlpha = 0.3;
      ctx.beginPath();
      ctx.moveTo(w / 2 + i * (w / 14), horizon);
      ctx.lineTo(w / 2 + i * (w / 2.2), h);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;

    if (mode === 'mesh') {
      // depth mesh of a seated silhouette
      const cx = w * 0.5 + Math.sin(t * 0.35) * w * 0.03;
      const cy = h * 0.56;
      const cols = 13, rows = 15;
      const pts = [];
      for (let r = 0; r < rows; r++) {
        pts[r] = [];
        for (let cI = 0; cI < cols; cI++) {
          const u = cI / (cols - 1) - 0.5;
          const v = r / (rows - 1);
          const head = Math.max(0, 1 - Math.abs(v - 0.24) * 6.4);
          const body = Math.max(0, 1 - Math.abs(v - 0.72) * 2.3);
          const spread = 0.13 + head * 0.05 + body * 0.2;
          const wob = Math.sin(t * 1.3 + v * 6 + u * 4) * 0.006;
          pts[r][cI] = [cx + u * w * spread * 2.4 + wob * w, cy - v * h * 0.62];
        }
      }
      ctx.strokeStyle = 'rgba(111,240,255,.34)';
      ctx.lineWidth = 1;
      for (let r = 0; r < rows; r++) {
        ctx.beginPath();
        for (let cI = 0; cI < cols; cI++) {
          const [x, y] = pts[r][cI];
          cI ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
        }
        ctx.stroke();
      }
      for (let cI = 0; cI < cols; cI++) {
        ctx.beginPath();
        for (let r = 0; r < rows; r++) {
          const [x, y] = pts[r][cI];
          r ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
        }
        ctx.stroke();
      }
      const scan = (t * 46) % h;
      ctx.strokeStyle = 'rgba(255,95,158,.5)';
      ctx.beginPath(); ctx.moveTo(0, scan); ctx.lineTo(w, scan); ctx.stroke();
    } else {
      // subject with tracking box
      const cx = w * 0.5 + Math.sin(t * 0.5) * w * 0.035;
      const bw = w * 0.2, bh = h * 0.52;
      const by = h * 0.3 + Math.sin(t * 0.9) * h * 0.01;

      const bodyGrad = ctx.createRadialGradient(cx, by + bh * 0.2, 4, cx, by + bh * 0.2, bh);
      bodyGrad.addColorStop(0, 'rgba(111,240,255,.28)');
      bodyGrad.addColorStop(0.55, 'rgba(45,130,160,.13)');
      bodyGrad.addColorStop(1, 'rgba(40,80,110,0)');
      ctx.fillStyle = bodyGrad;
      ctx.fillRect(cx - bw, by - bh * 0.18, bw * 2, bh * 1.5);

      // head + shoulders silhouette
      ctx.fillStyle = 'rgba(130,215,240,.16)';
      ctx.beginPath();
      ctx.ellipse(cx, by + bh * 0.12, bw * 0.24, bh * 0.15, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.beginPath();
      ctx.moveTo(cx - bw * 0.62, by + bh * 0.92);
      ctx.quadraticCurveTo(cx - bw * 0.4, by + bh * 0.26, cx, by + bh * 0.26);
      ctx.quadraticCurveTo(cx + bw * 0.4, by + bh * 0.26, cx + bw * 0.62, by + bh * 0.92);
      ctx.closePath();
      ctx.fill();

      // tracking corners
      const pad = 10;
      const x0 = cx - bw * 0.72, y0 = by - pad, x1 = cx + bw * 0.72, y1 = by + bh;
      ctx.strokeStyle = 'rgba(111,240,255,.85)';
      ctx.lineWidth = 1.4;
      const arm = 12;
      [[x0, y0, 1, 1], [x1, y0, -1, 1], [x0, y1, 1, -1], [x1, y1, -1, -1]].forEach(([x, y, sx, sy]) => {
        ctx.beginPath();
        ctx.moveTo(x + sx * arm, y); ctx.lineTo(x, y); ctx.lineTo(x, y + sy * arm);
        ctx.stroke();
      });
      // keypoints
      ctx.fillStyle = 'rgba(255,95,158,.9)';
      const kp = [[0.5, 0.12], [0.34, 0.1], [0.66, 0.1], [0.5, 0.3], [0.42, 0.62], [0.58, 0.62]];
      kp.forEach(([u, v]) => {
        const px = x0 + (x1 - x0) * u;
        const py = y0 + (y1 - y0) * v;
        ctx.beginPath();
        ctx.arc(px, py, 1.7 + Math.sin(t * 3 + u * 9) * 0.5, 0, Math.PI * 2);
        ctx.fill();
      });
    }

    // sweep line + noise
    const sweep = (t * 70) % (h + 60) - 30;
    const sg = ctx.createLinearGradient(0, sweep - 24, 0, sweep + 24);
    sg.addColorStop(0, 'rgba(111,240,255,0)');
    sg.addColorStop(0.5, 'rgba(111,240,255,.09)');
    sg.addColorStop(1, 'rgba(111,240,255,0)');
    ctx.fillStyle = sg;
    ctx.fillRect(0, sweep - 24, w, 48);

    vignette(ctx, w, h);
  }

  /* ── radar ───────────────────────────────────────────── */
  const contacts = Array.from({ length: 3 }, (_, i) => ({
    a: i * 2.1, r: 0.28 + i * 0.19, drift: 0.12 + i * 0.05, name: `C0${i + 1}`,
  }));

  function drawRadar(canvas) {
    const c = fit(canvas);
    if (!c) return;
    const { ctx, w, h } = c;
    const t = state.t;
    const cx = w / 2, cy = h / 2, R = Math.min(w, h) * 0.44;

    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = '#040a10';
    ctx.fillRect(0, 0, w, h);

    // rings
    for (let i = 1; i <= 4; i++) {
      ctx.strokeStyle = `rgba(111,240,255,${0.16 - i * 0.018})`;
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.arc(cx, cy, (R * i) / 4, 0, Math.PI * 2); ctx.stroke();
    }
    ctx.strokeStyle = 'rgba(111,240,255,.12)';
    ctx.beginPath();
    ctx.moveTo(cx - R, cy); ctx.lineTo(cx + R, cy);
    ctx.moveTo(cx, cy - R); ctx.lineTo(cx, cy + R);
    ctx.stroke();

    // sweep
    const sweep = (t / 3.6) * Math.PI * 2;
    for (let i = 0; i < 26; i++) {
      const a = sweep - i * 0.045;
      ctx.strokeStyle = `rgba(111,240,255,${0.26 * (1 - i / 26)})`;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(cx + Math.cos(a) * R, cy + Math.sin(a) * R);
      ctx.stroke();
    }

    // contacts
    contacts.forEach((p, i) => {
      const a = p.a + t * p.drift;
      const rr = R * (p.r + Math.sin(t * 0.7 + i) * 0.04);
      const x = cx + Math.cos(a) * rr;
      const y = cy + Math.sin(a) * rr * 0.94;
      const d = Math.atan2(Math.sin(a - sweep), Math.cos(a - sweep));
      const lit = Math.max(0, 1 - Math.abs(d) / 0.9);
      ctx.fillStyle = `rgba(255,95,158,${0.25 + lit * 0.75})`;
      ctx.beginPath(); ctx.arc(x, y, 2.4 + lit * 1.6, 0, Math.PI * 2); ctx.fill();
      if (lit > 0.4) {
        ctx.strokeStyle = `rgba(255,95,158,${lit * 0.4})`;
        ctx.beginPath(); ctx.arc(x, y, 7 + (1 - lit) * 8, 0, Math.PI * 2); ctx.stroke();
      }
    });

    // core dot
    ctx.fillStyle = 'rgba(111,240,255,.9)';
    ctx.beginPath(); ctx.arc(cx, cy, 2.2, 0, Math.PI * 2); ctx.fill();
  }

  /* ── emblem ──────────────────────────────────────────── */
  function drawEmblem(canvas) {
    const c = fit(canvas);
    if (!c) return;
    const { ctx, w, h } = c;
    const t = state.t;
    const r = Math.min(w, h) / 2;
    const amp = state.amp;

    ctx.clearRect(0, 0, w, h);
    const cx = w / 2, cy = h / 2;

    const glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
    glow.addColorStop(0, `rgba(111,240,255,${0.2 + amp * 0.3})`);
    glow.addColorStop(0.55, 'rgba(45,140,170,.08)');
    glow.addColorStop(1, 'rgba(5,10,16,0)');
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, w, h);

    // ticks
    const ticks = 72;
    for (let i = 0; i < ticks; i++) {
      const a = (i / ticks) * Math.PI * 2 + t * 0.14;
      const major = i % 6 === 0;
      const len = major ? r * 0.09 : r * 0.045;
      const inner = r * 0.86;
      ctx.strokeStyle = major ? 'rgba(111,240,255,.6)' : 'rgba(111,240,255,.18)';
      ctx.lineWidth = major ? 1.4 : 1;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * inner, cy + Math.sin(a) * inner);
      ctx.lineTo(cx + Math.cos(a) * (inner - len), cy + Math.sin(a) * (inner - len));
      ctx.stroke();
    }

    // rings
    ctx.strokeStyle = 'rgba(111,240,255,.36)';
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(cx, cy, r * 0.7, 0, Math.PI * 2); ctx.stroke();

    ctx.strokeStyle = 'rgba(255,95,158,.5)';
    ctx.lineWidth = 1.6;
    ctx.beginPath(); ctx.arc(cx, cy, r * 0.58, t * 0.9, t * 0.9 + 2.1); ctx.stroke();
    ctx.beginPath(); ctx.arc(cx, cy, r * 0.58, t * 0.9 + Math.PI * 1.1, t * 0.9 + Math.PI * 1.1 + 0.8); ctx.stroke();

    // waveform ring
    const N = 96;
    ctx.beginPath();
    for (let i = 0; i <= N; i++) {
      const a = (i / N) * Math.PI * 2 - Math.PI / 2;
      const wob = Math.sin(a * 7 + t * 2.4) * 0.5 + Math.sin(a * 3 - t * 1.7) * 0.5;
      const rr = r * 0.42 + wob * (1.4 + amp * 12);
      const x = cx + Math.cos(a) * rr;
      const y = cy + Math.sin(a) * rr;
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    }
    ctx.closePath();
    ctx.strokeStyle = `rgba(111,240,255,${0.6 + amp * 0.4})`;
    ctx.lineWidth = 1.3;
    ctx.shadowColor = 'rgba(111,240,255,.8)';
    ctx.shadowBlur = 12 + amp * 18;
    ctx.stroke();
    ctx.shadowBlur = 0;

    ctx.fillStyle = 'rgba(111,240,255,.06)';
    ctx.beginPath(); ctx.arc(cx, cy, r * 0.42, 0, Math.PI * 2); ctx.fill();
  }

  /* ── wave + spark + bars ─────────────────────────────── */
  const history = new Float32Array(180);
  let lastPush = 0;

  function pushSample(v) {
    history.copyWithin(0, 1);
    history[history.length - 1] = v;
  }

  function drawWave(canvas) {
    const c = fit(canvas);
    if (!c) return;
    const { ctx, w, h } = c;
    const t = state.t;
    ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = 'rgba(111,240,255,.1)';
    ctx.beginPath(); ctx.moveTo(0, h / 2); ctx.lineTo(w, h / 2); ctx.stroke();

    // idle breathing ripple keeps the line alive when she is quiet
    const idle = 0.05 + Math.max(0, 0.18 - state.amp) * 0.55;
    ctx.beginPath();
    for (let i = 0; i < history.length; i++) {
      const x = (i / (history.length - 1)) * w;
      const ripple = Math.sin(i * 0.16 + t * 1.8) * idle + Math.sin(i * 0.05 - t * 0.9) * idle * 0.6;
      const y = h / 2 - (history[i] + ripple) * (h / 2 - 2);
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    }
    const g = ctx.createLinearGradient(0, 0, w, 0);
    g.addColorStop(0, 'rgba(43,147,168,.4)');
    g.addColorStop(0.6, 'rgba(111,240,255,.95)');
    g.addColorStop(1, 'rgba(255,95,158,.8)');
    ctx.strokeStyle = g;
    ctx.lineWidth = 1.4;
    ctx.stroke();
  }

  const sparkSeed = Array.from({ length: 48 }, (_, i) => 0.45 + Math.sin(i * 0.7) * 0.18 + Math.sin(i * 0.23) * 0.2);

  function drawSpark(canvas, small) {
    const c = fit(canvas);
    if (!c) return;
    const { ctx, w, h } = c;
    const t = state.t;
    ctx.clearRect(0, 0, w, h);
    const n = small ? 26 : 48;
    const pts = [];
    for (let i = 0; i < n; i++) {
      const base = sparkSeed[i % sparkSeed.length];
      const v = base + Math.sin(t * 0.6 + i * 0.4) * 0.07;
      pts.push([(i / (n - 1)) * w, h - Math.min(h - 2, Math.max(2, v * h))]);
    }
    const grad = ctx.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, 'rgba(111,240,255,.30)');
    grad.addColorStop(1, 'rgba(111,240,255,0)');
    ctx.beginPath();
    ctx.moveTo(0, h);
    pts.forEach(([x, y]) => ctx.lineTo(x, y));
    ctx.lineTo(w, h);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    ctx.beginPath();
    pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.strokeStyle = 'rgba(111,240,255,.85)';
    ctx.lineWidth = 1.3;
    ctx.stroke();

    const [lx, ly] = pts[pts.length - 1];
    ctx.fillStyle = '#d8fbff';
    ctx.beginPath(); ctx.arc(lx, ly, 2, 0, Math.PI * 2); ctx.fill();
  }

  function drawBars(canvas) {
    const c = fit(canvas);
    if (!c) return;
    const { ctx, w, h } = c;
    const t = state.t;
    ctx.clearRect(0, 0, w, h);
    const n = 16;
    const gap = 2;
    const bw = (w - gap * (n - 1)) / n;
    for (let i = 0; i < n; i++) {
      const v = 0.25 + Math.abs(Math.sin(t * 1.3 + i * 0.55)) * 0.5 + state.amp * 0.4;
      const bh = Math.min(h, v * h);
      const g = ctx.createLinearGradient(0, h - bh, 0, h);
      g.addColorStop(0, 'rgba(111,240,255,.9)');
      g.addColorStop(1, 'rgba(43,147,168,.25)');
      ctx.fillStyle = g;
      ctx.fillRect(i * (bw + gap), h - bh, bw, bh);
    }
  }

  /* ── LED matrix on the macropad ──────────────────────── */
  const FONT_W = 5, FONT_H = 7;
  const FONT = {
    A: [14, 17, 17, 31, 17, 17, 17], B: [30, 17, 17, 30, 17, 17, 30], C: [14, 17, 16, 16, 16, 17, 14],
    D: [30, 17, 17, 17, 17, 17, 30], E: [31, 16, 16, 30, 16, 16, 31], F: [31, 16, 16, 30, 16, 16, 16],
    G: [14, 17, 16, 23, 17, 17, 15], H: [17, 17, 17, 31, 17, 17, 17], I: [31, 4, 4, 4, 4, 4, 31],
    J: [7, 2, 2, 2, 2, 18, 12], K: [17, 18, 20, 24, 20, 18, 17], L: [16, 16, 16, 16, 16, 16, 31],
    M: [17, 27, 21, 21, 17, 17, 17], N: [17, 25, 21, 19, 17, 17, 17], O: [14, 17, 17, 17, 17, 17, 14],
    P: [30, 17, 17, 30, 16, 16, 16], Q: [14, 17, 17, 17, 21, 18, 13], R: [30, 17, 17, 30, 20, 18, 17],
    S: [15, 16, 16, 14, 1, 1, 30], T: [31, 4, 4, 4, 4, 4, 4], U: [17, 17, 17, 17, 17, 17, 14],
    V: [17, 17, 17, 17, 17, 10, 4], W: [17, 17, 17, 21, 21, 27, 17], X: [17, 17, 10, 4, 10, 17, 17],
    Y: [17, 17, 10, 4, 4, 4, 4], Z: [31, 1, 2, 4, 8, 16, 31],
    0: [14, 17, 19, 21, 25, 17, 14], 1: [4, 12, 4, 4, 4, 4, 14], 2: [14, 17, 1, 2, 4, 8, 31],
    3: [31, 2, 4, 2, 1, 17, 14], 4: [2, 6, 10, 18, 31, 2, 2], 5: [31, 16, 30, 1, 1, 17, 14],
    6: [6, 8, 16, 30, 17, 17, 14], 7: [31, 1, 2, 4, 8, 8, 8], 8: [14, 17, 17, 14, 17, 17, 14],
    9: [14, 17, 17, 15, 1, 2, 12],
    ' ': [0, 0, 0, 0, 0, 0, 0], '·': [0, 0, 0, 4, 0, 0, 0], '.': [0, 0, 0, 0, 0, 4, 4],
    ',': [0, 0, 0, 0, 4, 4, 8], '!': [4, 4, 4, 4, 4, 0, 4], '-': [0, 0, 0, 31, 0, 0, 0],
    ':': [0, 4, 0, 0, 0, 4, 0], "'": [4, 4, 8, 0, 0, 0, 0], '?': [14, 17, 1, 2, 4, 0, 4],
  };

  const pad = { cols: 32, rows: 8, bits: null, hue: 0 };

  function textToBits(text) {
    const cols = [];
    const clean = String(text).toUpperCase().slice(0, 40);
    for (const ch of clean) {
      const glyph = FONT[ch] || FONT['?'];
      for (let c = 0; c < FONT_W; c++) {
        const col = [];
        for (let r = 0; r < FONT_H; r++) col.push((glyph[r] >> (FONT_W - 1 - c)) & 1);
        cols.push(col);
      }
      cols.push(new Array(FONT_H).fill(0));
    }
    return cols;
  }

  let padBits = null;

  function drawLed(canvas) {
    const c = fit(canvas);
    if (!c) return;
    const { ctx, w, h } = c;
    const cols = pad.cols, rows = pad.rows;
    const cw = w / cols, chh = h / rows;

    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = '#020407';
    ctx.fillRect(0, 0, w, h);

    if (!padBits) padBits = textToBits(state.ledText);
    const total = padBits.length;
    const offset = Math.floor(state.ledScroll) % (total + cols);
    const t = state.t;

    for (let x = 0; x < cols; x++) {
      const src = (x + offset) % total;
      const colBits = padBits[src];
      if (!colBits) continue;
      for (let y = 0; y < rows; y++) {
        const on = colBits[y - 1];
        if (!on) continue;
        const px = x * cw, py = (y + 0) * chh;
        const glow = 0.55 + Math.sin(t * 2 + x * 0.4 + y * 0.3) * 0.16;
        ctx.fillStyle = `rgba(111,240,255,${glow})`;
        ctx.fillRect(px + cw * 0.16, py + chh * 0.16, cw * 0.68, chh * 0.68);
        ctx.fillStyle = 'rgba(111,240,255,.12)';
        ctx.fillRect(px, py, cw, chh);
      }
    }
  }

  function scrollPad(text, speed) {
    state.ledText = text;
    padBits = textToBits(text);
    pad.baseSpeed = speed || 3.2;
  }

  /* ── scene registry + loop ───────────────────────────── */
  const scenes = [];
  function register(canvas, kind) {
    if (!canvas) return;
    scenes.push({ canvas, kind });
  }

  function setAmp(v) {
    state.amp = Math.max(0, Math.min(1, v || 0));
  }

  function setLedText(text, speed) { scrollPad(text, speed); }

  function loop(now) {
    state.t = reduceMotion ? 0 : now / 1000;
    state.ledScroll += reduceMotion ? 0 : (pad.baseSpeed || 3.2) * 0.028;
    // the trace scrolls on wall-clock time, so a silent gap reads as silence
    if (now - lastPush > 55) {
      lastPush = now;
      pushSample(state.amp > 0.015 ? state.amp * 2 - 0.2 : 0);
    }
    for (const s of scenes) {
      if (!visible(s.canvas)) continue;
      switch (s.kind) {
        case 'feed': drawFeed(s.canvas, 'feed'); break;
        case 'mesh': drawFeed(s.canvas, 'mesh'); break;
        case 'radar': drawRadar(s.canvas); break;
        case 'emblem': drawEmblem(s.canvas); break;
        case 'wave': drawWave(s.canvas); break;
        case 'spark': drawSpark(s.canvas); break;
        case 'spark2': drawSpark(s.canvas, true); break;
        case 'bars': drawBars(s.canvas); break;
        case 'led': drawLed(s.canvas); break;
      }
    }
    requestAnimationFrame(loop);
  }

  function init() {
    register(document.getElementById('feed1'), 'feed');
    register(document.getElementById('feed2'), 'mesh');
    register(document.getElementById('radar'), 'radar');
    register(document.getElementById('emblem'), 'emblem');
    register(document.getElementById('wave'), 'wave');
    register(document.getElementById('spark'), 'spark');
    register(document.getElementById('bars'), 'bars');
    register(document.getElementById('led'), 'led');
    document.querySelectorAll('[data-scene]').forEach((el) => register(el, el.dataset.scene));
    requestAnimationFrame(loop);
  }

  window.ELLA = window.ELLA || {};
  window.ELLA.widgets = { init, setAmp, setLedText, state, drawFeed, drawSpark };
})();
