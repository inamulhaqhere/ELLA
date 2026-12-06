/* ELLA · CORE — a presence, not a portrait.

   Jarvis has no face: he is a light with rings around it, and you read his mood
   from how fast it spins and where the colour leans. A photo of a person talks
   only when the video behind it was rendered; this core is generated every frame
   from her actual audio envelope and spectrum, so it is never "idle while she
   speaks" — the sphere swells on the syllable, the ring splits into a spectrum,
   the arcs lean in with the emotion of the clause she is saying.

   Everything visual derives from three inputs:
     voice.amp        0..1 RMS of what she is actually playing (voice.js:469)
     voice.bins       32-bin spectrum of the same audio (voice.js:*)
     voice.emotion    the clause emotion that shaped the prosody
   and the presence mode from app.js (idle/listening/thinking/speaking).

   The mapping is pure and lives at the top so it can be tested without a canvas. */
(function () {
  'use strict';

  const ELLA = window.ELLA = window.ELLA || {};
  const TAU = Math.PI * 2;
  const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);
  const lerp = (a, b, t) => a + (b - a) * t;

  /* ── pure mapping ────────────────────────────────────── */

  /* Emotion is colour temperature, not a smile. seductive cools to rose and
     violet, urgent burns amber-red, focused goes instrument cyan. */
  const PALETTES = {
    seductive: { core: '#ffe4ef', mid: '#ff5c96', rim: '#7a3cff', spark: '#fff2f8', wash: '255,92,150' },
    warm: { core: '#fff0d9', mid: '#ffa53d', rim: '#ff5f3d', spark: '#fffaf2', wash: '255,165,61' },
    caring: { core: '#ffe9df', mid: '#ff9a72', rim: '#c96bff', spark: '#fff6f1', wash: '255,154,114' },
    playful: { core: '#ffe0ff', mid: '#ff63e0', rim: '#8b5cff', spark: '#fff0ff', wash: '255,99,224' },
    excited: { core: '#fffbe0', mid: '#ffd23f', rim: '#ff7a3d', spark: '#fffff2', wash: '255,210,63' },
    focused: { core: '#dcf7ff', mid: '#38c9ff', rim: '#2a6bff', spark: '#ffffff', wash: '56,201,255' },
    apologetic: { core: '#e6e9ff', mid: '#8f9bff', rim: '#6a5aff', spark: '#f4f5ff', wash: '143,155,255' },
    urgent: { core: '#fff0e0', mid: '#ff8a3d', rim: '#ff2d55', spark: '#fff8f2', wash: '255,138,61' },
  };
  const DEFAULT_PALETTE = PALETTES.warm;

  function palette(emotion) {
    return PALETTES[emotion] || DEFAULT_PALETTE;
  }

  /* Attack fast, release slow — the way a real light follows a voice. A linear
     lerp makes her look laggy on the first word and twitchy on the gaps. */
  function energy(target, prev, dt) {
    const t = clamp(target || 0, 0, 1);
    const p = clamp(prev || 0, 0, 1);
    const step = clamp((dt || 16) / 16, 0.25, 4);
    const k = t > p ? 1 - Math.pow(0.42, step) : 1 - Math.pow(0.90, step);
    return clamp(p + (t - p) * k, 0, 1);
  }

  /* Each presence mode is a different body language. */
  const MODES = {
    idle: { radius: 0.60, spin: 0.06, arcs: 3, wobble: 0.02, pulse: 0.0 },
    attentive: { radius: 0.58, spin: 0.08, arcs: 3, wobble: 0.03, pulse: 0.15 },
    listening: { radius: 0.56, spin: 0.10, arcs: 4, wobble: 0.05, pulse: 0.25 },
    thinking: { radius: 0.50, spin: 0.26, arcs: 6, wobble: 0.03, pulse: 0.1 },
    speaking: { radius: 0.62, spin: 0.14, arcs: 5, wobble: 0.10, pulse: 0.35 },
  };

  function ringSpec(mode, amp, t) {
    const m = MODES[mode] || MODES.idle;
    const a = clamp(amp || 0, 0, 1);
    return {
      radius: clamp(m.radius + a * 0.14, 0.3, 0.95),
      spin: m.spin * (1 + a * 0.9),
      arcs: m.arcs,
      wobble: clamp(m.wobble + a * 0.18, 0, 0.4),
      pulse: clamp(m.pulse + a * 0.5, 0, 1),
      phase: (((t || 0) * m.spin) % TAU + TAU) % TAU,
    };
  }

  /* Downsample a byte spectrum into n bars with log spacing, because hearing is
     logarithmic: a linear split puts every vowel in the first two bars. */
  function spectrumBars(bins, n) {
    const out = new Array(n | 0).fill(0);
    const N = bins && bins.length ? bins.length : 0;
    if (!N || !n) return out;
    for (let i = 0; i < n; i++) {
      const a = Math.pow(i / n, 1.7);
      const b = Math.pow((i + 1) / n, 1.7);
      const lo = Math.floor(a * N);
      const hi = Math.max(lo + 1, Math.floor(b * N));
      let sum = 0;
      let count = 0;
      for (let k = lo; k < hi && k < N; k++) { sum += bins[k]; count++; }
      const v = count ? sum / count / 255 : 0;
      out[i] = clamp(Math.pow(v, 0.72) * 1.25, 0, 1);
    }
    return out;
  }

  /* ── renderer ────────────────────────────────────────── */
  let canvas = null;
  let ctx = null;
  let raf = 0;
  let dpr = 1;
  let w = 0;
  let h = 0;
  let glow = 0;
  let mode = 'idle';
  let emotion = 'warm';
  let last = 0;
  let reduce = false;

  const particles = [];
  for (let i = 0; i < 110; i++) {
    // deterministic scatter: no Math.random, so a reload looks like the same entity
    const g = (i * 0.6180339887) % 1;
    particles.push({
      angle: g * TAU,
      ring: 0.34 + ((i * 0.3819660113) % 1) * 0.72,
      speed: 0.10 + ((i * 0.7548776662) % 1) * 0.5,
      size: 0.7 + ((i * 0.2360679775) % 1) * 1.9,
      lift: ((i * 0.449409) % 1) * TAU,
    });
  }

  function resize() {
    if (!canvas) return null;
    const box = canvas.getBoundingClientRect();
    const cw = Math.max(1, Math.round(box.width));
    const ch = Math.max(1, Math.round(box.height));
    dpr = Math.min(2, window.devicePixelRatio || 1);
    if (canvas.width !== cw * dpr || canvas.height !== ch * dpr) {
      canvas.width = cw * dpr;
      canvas.height = ch * dpr;
    }
    w = canvas.width;
    h = canvas.height;
    return { w: cw, h: ch };
  }

  function voice() {
    return (window.ELLA && window.ELLA.voice) || null;
  }

  let spokeAt = 0;

  /* She does not collapse the instant the audio stops: for a moment after a
     sentence she is still leaning in, which is what listening looks like. */
  function currentMode() {
    const v = voice();
    const now = Date.now();
    if (v && v.isSpeaking && v.isSpeaking()) {
      spokeAt = now;
      return 'speaking';
    }
    if (mode === 'speaking') return 'listening';
    if (spokeAt && now - spokeAt < 1200 && (mode === 'idle' || mode === 'attentive')) return 'listening';
    return mode;
  }

  function currentEmotion() {
    const v = voice();
    return (v && v.emotion) || emotion;
  }

  function paint(now) {
    const box = resize();
    if (!box || !ctx) return;
    const dt = last ? Math.min(64, now - last) : 16;
    last = now;
    const t = reduce ? 0 : now / 1000;

    const v = voice();
    const amp = v ? clamp(v.amp || 0, 0, 1) : 0;
    const g = energy(amp, glow, dt);
    glow = g;

    const m = currentMode();
    const spec = ringSpec(m, g, t);
    const pal = palette(currentEmotion());
    const speaking = m === 'speaking';

    const cx = w / 2;
    const cy = h / 2;
    const R = Math.min(w, h) * 0.5;
    const coreR = R * spec.radius * 0.62;

    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, w, h);

    // backdrop: a room that is darker at the edges, so the light reads as light
    const bg = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 1.5);
    bg.addColorStop(0, `rgba(${pal.wash},${0.10 + g * 0.10})`);
    bg.addColorStop(0.55, 'rgba(6,8,16,0.85)');
    bg.addColorStop(1, 'rgba(3,4,9,1)');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    // breathing shell: three soft haloes, the outer one swells on the syllable
    for (let i = 3; i >= 1; i--) {
      const rr = coreR * (1.35 + i * 0.34) + g * coreR * 0.5 * (i / 3);
      const halo = ctx.createRadialGradient(cx, cy, coreR * 0.4, cx, cy, rr);
      halo.addColorStop(0, `rgba(${pal.wash},${0.16 / i + g * 0.10 / i})`);
      halo.addColorStop(0.7, `rgba(${pal.wash},${0.05 / i})`);
      halo.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(cx, cy, rr, 0, TAU);
      ctx.fill();
    }

    // particle field: each shell drifts, and the whole field is pushed out by the voice
    ctx.globalCompositeOperation = 'lighter';
    for (let i = 0; i < particles.length; i++) {
      const p = particles[i];
      const a = p.angle + t * p.speed * 0.5 + g * 0.6;
      const r = R * p.ring * (0.92 + g * 0.12) + Math.sin(t * 0.7 + p.lift) * R * 0.02;
      const x = cx + Math.cos(a) * r;
      const y = cy + Math.sin(a) * r * 0.86;
      const alpha = (0.16 + 0.5 * ((Math.sin(a * 2 + p.lift) + 1) / 2)) * (0.55 + g * 0.9);
      ctx.fillStyle = `rgba(${pal.wash},${clamp(alpha, 0, 0.9).toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(x, y, p.size * (0.7 + g * 0.7) * dpr * 0.9, 0, TAU);
      ctx.fill();
    }

    // the spectrum ring: real audio bins, mirrored so it reads as one organism
    ctx.globalCompositeOperation = 'source-over';
    const bars = spectrumBars(speaking ? (v && v.bins) : null, 48);
    const ringR = R * spec.radius;
    for (let i = 0; i < bars.length; i++) {
      // mirror by folding the index, not by hoping the bins are symmetric
      const half = i < bars.length / 2 ? i : bars.length - i;
      const mag = Math.max(bars[half] * (speaking ? 1 : 0.25), speaking ? 0.02 : 0.01 + 0.02 * (Math.sin(t * 1.4 + half * 0.5) + 1) / 2);
      const a = (i / bars.length) * TAU - Math.PI / 2 + t * spec.spin;
      const len = ringR * (0.10 + spec.wobble) * (0.35 + mag * 1.7);
      const x1 = cx + Math.cos(a) * ringR;
      const y1 = cy + Math.sin(a) * ringR * 0.94;
      const x2 = cx + Math.cos(a) * (ringR + len);
      const y2 = cy + Math.sin(a) * (ringR + len) * 0.94;
      ctx.strokeStyle = `rgba(${pal.wash},${clamp(0.10 + mag * 0.85, 0, 0.95).toFixed(3)})`;
      ctx.lineWidth = Math.max(1, 1.4 * dpr);
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();
    }

    // HUD arcs: one per beat, each with its own radius and speed
    for (let i = 0; i < spec.arcs; i++) {
      const rr = ringR * (0.82 + i * 0.075) + g * R * 0.03 * (i + 1);
      const span = 0.5 + 0.32 * ((Math.sin(t * (0.5 + i * 0.21) + i) + 1) / 2);
      const start = spec.phase * (i % 2 ? -1 : 1) * (1 + i * 0.35) + i * 1.7;
      ctx.strokeStyle = `rgba(${pal.wash},${(0.5 - i * 0.06).toFixed(3)})`;
      ctx.lineWidth = Math.max(1, (2.2 - i * 0.2) * dpr);
      ctx.beginPath();
      ctx.ellipse(cx, cy, rr, rr * 0.94, 0, start, start + span);
      ctx.stroke();
    }

    // plasma: warped bands inside the core, the part that actually looks alive
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, coreR, 0, TAU);
    ctx.clip();
    const sphere = ctx.createRadialGradient(cx - coreR * 0.25, cy - coreR * 0.3, coreR * 0.05, cx, cy, coreR);
    sphere.addColorStop(0, pal.mid);
    sphere.addColorStop(0.55, pal.mid);
    sphere.addColorStop(1, pal.rim);
    ctx.fillStyle = sphere;
    ctx.fillRect(cx - coreR, cy - coreR, coreR * 2, coreR * 2);

    for (let i = 0; i < 5; i++) {
      // latitude rings, not stripes: each sits on the sphere's surface, so it
      // narrows toward the poles the way a real ringed sphere does
      const off = Math.sin(t * (0.55 + i * 0.19) + i * 1.9) * coreR * 0.7;
      const half = Math.sqrt(Math.max(0, 1 - Math.pow(off / coreR, 2)));
      const ry = coreR * 0.16 * half;
      ctx.strokeStyle = `rgba(${pal.wash},${(0.22 + g * 0.30).toFixed(3)})`;
      ctx.lineWidth = Math.max(1, coreR * (0.03 + g * 0.05) * (0.7 + ((i * 0.37) % 1)));
      ctx.beginPath();
      ctx.ellipse(cx, cy + off, coreR * half * 0.98, ry, 0, 0, TAU);
      ctx.stroke();
    }

    // one hot equator band: the part of her that moves with the syllable
    const bandY = cy + Math.sin(t * 0.9) * coreR * 0.12;
    const band = ctx.createLinearGradient(cx - coreR, bandY, cx + coreR, bandY);
    band.addColorStop(0, `rgba(${pal.wash},0)`);
    band.addColorStop(0.5, `rgba(255,255,255,${(0.10 + g * 0.26).toFixed(3)})`);
    band.addColorStop(1, `rgba(${pal.wash},0)`);
    ctx.globalCompositeOperation = 'lighter';
    ctx.fillStyle = band;
    ctx.fillRect(cx - coreR, bandY - coreR * (0.02 + g * 0.05), coreR * 2, coreR * (0.04 + g * 0.10));
    ctx.globalCompositeOperation = 'source-over';
    ctx.restore();

    // rim light + inner corona
    ctx.strokeStyle = `rgba(255,255,255,${(0.35 + g * 0.4).toFixed(3)})`;
    ctx.lineWidth = Math.max(1, 1.6 * dpr);
    ctx.beginPath();
    ctx.arc(cx, cy, coreR * (1 + g * 0.04), 0, TAU);
    ctx.stroke();

    const corona = ctx.createRadialGradient(cx, cy, coreR * 0.9, cx, cy, coreR * 1.6);
    corona.addColorStop(0, `rgba(${pal.wash},${(0.28 + g * 0.3).toFixed(3)})`);
    corona.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = corona;
    ctx.beginPath();
    ctx.arc(cx, cy, coreR * 1.6, 0, TAU);
    ctx.fill();

    // hot centre: small, bright, always slightly off-centre like a real light
    const hotR = coreR * (0.16 + g * 0.10);
    const hot = ctx.createRadialGradient(cx, cy - coreR * 0.08, 0, cx, cy - coreR * 0.08, hotR);
    hot.addColorStop(0, `rgba(255,255,255,${(0.30 + g * 0.22).toFixed(3)})`);
    hot.addColorStop(0.55, `rgba(255,255,255,${(0.08 + g * 0.08).toFixed(3)})`);
    hot.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = hot;
    ctx.beginPath();
    ctx.arc(cx, cy - coreR * 0.08, hotR, 0, TAU);
    ctx.fill();

    // sweep: a thin radar line that runs once per breath, the "I am here" tell
    const sweep = (t * (0.35 + spec.spin)) % TAU;
    const grad = ctx.createLinearGradient(cx, cy, cx + Math.cos(sweep) * ringR, cy + Math.sin(sweep) * ringR);
    grad.addColorStop(0, 'rgba(255,255,255,0)');
    grad.addColorStop(1, 'rgba(255,255,255,0.35)');
    ctx.strokeStyle = grad;
    ctx.lineWidth = Math.max(1, 1.2 * dpr);
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.lineTo(cx + Math.cos(sweep) * ringR * 0.96, cy + Math.sin(sweep) * ringR * 0.96);
    ctx.stroke();

    ctx.globalCompositeOperation = 'source-over';

    // vignette, so it sits in the panel instead of floating on it
    const vig = ctx.createRadialGradient(cx, cy, R * 0.7, cx, cy, Math.max(w, h) * 0.78);
    vig.addColorStop(0, 'rgba(0,0,0,0)');
    vig.addColorStop(1, 'rgba(0,0,0,0.55)');
    ctx.fillStyle = vig;
    ctx.fillRect(0, 0, w, h);
  }

  function tick(now) {
    paint(now);
    raf = requestAnimationFrame(tick);
  }

  /* ── public ──────────────────────────────────────────── */
  const api = {
    init(el) {
      canvas = el || document.getElementById('ellaCore');
      if (!canvas) return;
      ctx = canvas.getContext('2d');
      reduce = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
      resize();
      if (!raf) raf = requestAnimationFrame(tick);
    },
    stop() {
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
    },
    setMode(next) {
      if (!MODES[next]) return;
      mode = next;
      spokeAt = 0; // an explicit presence from the app outranks the afterglow
    },
    setEmotion(next) {
      emotion = next || 'warm';
    },
    mode: () => currentMode(),
    levels: () => ({
      mode: currentMode(),
      emotion: currentEmotion(),
      glow,
      radius: ringSpec(currentMode(), glow, 0).radius,
    }),
    palette,
    energy,
    ringSpec,
    spectrumBars,
    MODES,
    PALETTES,
  };

  ELLA.core = api;
})();
