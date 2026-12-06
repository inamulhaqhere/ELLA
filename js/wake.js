/* ELLA · wake — "Ella" as a local, offline wake word.

   No cloud, no wake-word service: the owner records the word once, the browser
   stores a small spectral template of it, and every 40 ms a short window of
   microphone audio is compared against that template with DTW (dynamic time
   warping), which tolerates speaking faster or slower.

   Honest limits: this is speaker-dependent and works best within about a metre.
   That is the trade for never sending microphone audio anywhere.

   Exposes: ELLA.wake.enable(), .disable(), .teach() (records ~1.4 s), .state(),
   .onHit(fn), .reset().
*/
(function () {
  'use strict';
  const K = 'ella.wake.v1';
  const BANDS = 24;
  const FRAMES = 26;
  const WINDOW_MS = 1400;
  const HOP_MS = 300;
  const DEFAULT_THRESHOLD = 0.42;

  let ctx = null;
  let analyser = null;
  let source = null;
  let stream = null;
  let timer = 0;
  let running = false;
  let teaching = false;
  const hits = [];
  let lastHit = 0;

  function store() {
    try { return JSON.parse(localStorage.getItem(K) || '{}') || {}; } catch (_) { return {}; }
  }
  function save(patch) {
    const next = { ...store(), ...patch };
    try { localStorage.setItem(K, JSON.stringify(next)); } catch (_) {}
    return next;
  }

  /* 24 log-spaced band energies, mean-removed: robust to mic gain and distance. */
  function features(bytes) {
    const n = bytes.length;
    const out = new Array(BANDS).fill(0);
    for (let b = 0; b < BANDS; b += 1) {
      const lo = Math.floor(Math.pow(n / 2, b / BANDS));
      const hi = Math.max(lo + 1, Math.floor(Math.pow(n / 2, (b + 1) / BANDS)));
      let sum = 0;
      for (let i = lo; i < hi && i < n; i += 1) {
        const v = bytes[i] / 255;
        sum += v * v;
      }
      out[b] = Math.log10(sum / Math.max(1, hi - lo) + 1e-6);
    }
    const mean = out.reduce((a, b) => a + b, 0) / BANDS;
    return out.map((v) => Number((v - mean).toFixed(3)));
  }

  function energy(frames) {
    let s = 0;
    let c = 0;
    frames.forEach((f) => f.forEach((v) => { s += v * v; c += 1; }));
    return Math.sqrt(s / Math.max(1, c));
  }

  /* DTW distance between two frame sequences, length-normalised. */
  function dtw(a, b) {
    if (!a.length || !b.length) return Infinity;
    const rows = a.length;
    const cols = b.length;
    let prev = new Float64Array(cols + 1).fill(Infinity);
    let cur = new Float64Array(cols + 1).fill(Infinity);
    prev[0] = 0;
    for (let i = 1; i <= rows; i += 1) {
      cur[0] = Infinity;
      for (let j = 1; j <= cols; j += 1) {
        let cost = 0;
        for (let d = 0; d < BANDS; d += 1) {
          const diff = a[i - 1][d] - b[j - 1][d];
          cost += diff * diff;
        }
        cost = Math.sqrt(cost);
        cur[j] = cost + Math.min(prev[j], cur[j - 1], prev[j - 1]);
      }
      const swap = prev; prev = cur; cur = swap;
    }
    return prev[cols] / (rows + cols);
  }

  function collect(ms) {
    return new Promise((resolve) => {
      const frames = [];
      const bytes = new Uint8Array(analyser.frequencyBinCount);
      const step = Math.max(16, ms / FRAMES);
      let heard = 0;
      const tick = () => {
        analyser.getByteFrequencyData(bytes);
        frames.push(features(bytes));
        heard += step;
        if (heard < ms) setTimeout(tick, step);
        else resolve(frames);
      };
      tick();
    });
  }

  async function ensureMic() {
    if (ctx) {
      if (ctx.state === 'suspended') { try { await ctx.resume(); } catch (_) {} }
      return true;
    }
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return false;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return false;
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: false },
    });
    ctx = new Ctx();
    source = ctx.createMediaStreamSource(stream);
    analyser = ctx.createAnalyser();
    analyser.fftSize = 1024;
    analyser.smoothingTimeConstant = 0.3;
    source.connect(analyser);
    return true;
  }

  async function teach() {
    if (!(await ensureMic())) return { ok: false, error: 'no microphone' };
    teaching = true;
    const wasRunning = running;
    if (wasRunning) disable();
    const frames = await collect(WINDOW_MS);
    teaching = false;
    if (energy(frames) < 0.02) return { ok: false, error: 'silence: say the word again' };
    save({ template: frames, taughtAt: Date.now(), threshold: store().threshold || DEFAULT_THRESHOLD });
    if (wasRunning) enable();
    return { ok: true, frames: frames.length, taughtAt: Date.now() };
  }

  async function listenOnce() {
    const template = store().template;
    if (!template) return { hit: false, error: 'no template: teach the word first' };
    const frames = await collect(WINDOW_MS);
    const e = energy(frames);
    if (e < 0.018) return { hit: false, energy: Number(e.toFixed(3)), silent: true };
    const d = dtw(frames, template);
    const threshold = Number(store().threshold || DEFAULT_THRESHOLD);
    if (d <= threshold) fire(d, e);
    return { hit: d <= threshold, distance: Number(d.toFixed(3)), energy: Number(e.toFixed(3)), threshold };
  }

  function fire(distance, e) {
    const now = Date.now();
    if (now - lastHit < 1200) return;
    lastHit = now;
    const detail = { distance: Number(distance.toFixed(3)), energy: Number(e.toFixed(3)), at: now };
    hits.forEach((fn) => { try { fn(detail); } catch (_) {} });
    try { window.dispatchEvent(new CustomEvent('ella.wake.hit', { detail })); } catch (_) {}
  }

  async function enable() {
    if (running) return state();
    if (!(await ensureMic())) return { running: false, error: 'no microphone' };
    if (!store().template) return { running: false, error: 'teach the word first', needs: 'teach' };
    running = true;
    const loop = async () => {
      if (!running) return;
      try { await listenOnce(); } catch (_) {}
      if (running) timer = setTimeout(loop, HOP_MS);
    };
    loop();
    return { running: true, ...state() };
  }

  function disable() {
    running = false;
    if (timer) clearTimeout(timer);
    timer = 0;
    try { if (analyser) analyser.disconnect(); } catch (_) {}
    try { if (source) source.disconnect(); } catch (_) {}
    return { running: false };
  }

  function reset() {
    disable();
    try { localStorage.removeItem(K); } catch (_) {}
    return { ok: true };
  }

  function onHit(fn) {
    if (typeof fn === 'function') hits.push(fn);
    return () => { const i = hits.indexOf(fn); if (i >= 0) hits.splice(i, 1); };
  }

  function state() {
    const s = store();
    return {
      running, teaching, taught: !!s.template, taughtAt: s.taughtAt || 0,
      threshold: s.threshold || DEFAULT_THRESHOLD, frames: s.template ? s.template.length : 0,
    };
  }

  window.ELLA = window.ELLA || {};
  window.ELLA.wake = {
    enable, disable, teach, listenOnce, reset, state, onHit,
    /* exposed for tests and for a future trainer */
    _features: features, _dtw: dtw, _energy: energy,
  };
})();
