/* ELLA · CORE 3D — the presence, rendered in WebGL.

   The 2D core (core.js) draws a convincing hologram; it cannot give the sphere
   real depth, so the rings, the bloom and the light never pass in front of and
   behind her. This module does: one full-screen quad, one fragment shader, and
   everything analytic — a displaced sphere impostor, rings at different depths,
   additive bloom, chromatic split, a depth-of-field falloff and particles.

   What drives it is the same three inputs as the 2D core:
     voice.amp      0..1 RMS of the audio actually playing
     voice.bins     32-bin spectrum of the same audio
     voice.emotion  the clause emotion that shaped the prosody
   plus the presence mode from app.js.

   If WebGL is missing, the context is lost, or the user asked for reduced
   motion, this hands the canvas to core.js (2D) — same public API either way.

   Performance: devicePixelRatio is capped (1.5 on phones, 2 on desktop), the
   loop stops when the canvas is off screen or the tab is hidden, and phones run
   at 30fps with fewer particles. Battery is spent only while she is visible. */
(function () {
  'use strict';

  const ELLA = window.ELLA = window.ELLA || {};
  const fallback = ELLA.core || null;

  const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);
  const lerp = (a, b, t) => a + (b - a) * t;

  /* ── pure mappings (testable without a GL context) ───── */

  /* Which cells of the spectrum carry the vowel. A mouth opens on low/mid
     energy and thins on sibilants, so this is the low third against the whole. */
  function viseme(bins) {
    if (!bins || !bins.length) return 0;
    let low = 0;
    let all = 0;
    const n = bins.length;
    for (let i = 0; i < n; i++) {
      const v = bins[i] / 255;
      all += v;
      if (i < Math.max(2, Math.round(n * 0.22))) low += v;
    }
    if (all <= 0.001) return 0;
    return clamp((low / all) * 1.6 - 0.25, 0, 1);
  }

  /* Budget by screen: a phone gets a smaller buffer and half the particles,
     because this is a shader with a loop in it, not a blurred div. */
  function budget(w, dpr) {
    const phone = w <= 760;
    return {
      dpr: Math.min(phone ? 1.5 : 2, dpr || 1),
      fps: phone ? 30 : 60,
      quality: phone ? 0.55 : 1,
      particles: phone ? 10 : 18,
    };
  }

  /* Colour tween for an emotion change: a snap reads as a bug, a 400ms morph
     reads as her mood moving. Deterministic, so it can be checked headlessly. */
  function tweenPalette(from, to, t) {
    const k = clamp(t, 0, 1);
    const mix = (a, b) => Math.round(lerp(a, b, k));
    return {
      core: [mix(from.core[0], to.core[0]), mix(from.core[1], to.core[1]), mix(from.core[2], to.core[2])],
      mid: [mix(from.mid[0], to.mid[0]), mix(from.mid[1], to.mid[1]), mix(from.mid[2], to.mid[2])],
      rim: [mix(from.rim[0], to.rim[0]), mix(from.rim[1], to.rim[1]), mix(from.rim[2], to.rim[2])],
    };
  }

  const rgb = (hex) => {
    const h = String(hex).replace('#', '');
    return [parseInt(h.slice(0, 2), 16) / 255, parseInt(h.slice(2, 4), 16) / 255, parseInt(h.slice(4, 6), 16) / 255];
  };

  const MODES = (fallback && fallback.MODES) || {
    idle: { radius: 0.60, spin: 0.06, arcs: 3 },
    attentive: { radius: 0.58, spin: 0.08, arcs: 3 },
    listening: { radius: 0.56, spin: 0.10, arcs: 4 },
    thinking: { radius: 0.50, spin: 0.26, arcs: 6 },
    speaking: { radius: 0.62, spin: 0.14, arcs: 5 },
  };
  const MODE_INDEX = { idle: 0, attentive: 1, listening: 2, thinking: 3, speaking: 4 };

  /* ── shader ─────────────────────────────────────────── */
  const VERT = `
attribute vec2 aPos;
void main(){ gl_Position = vec4(aPos, 0.0, 1.0); }`;

  const FRAG = `
precision highp float;

uniform vec2  uRes;
uniform float uTime;
uniform float uAmp;
uniform float uViseme;
uniform float uBins[16];
uniform vec3  uCore;
uniform vec3  uMid;
uniform vec3  uRim;
uniform float uMode;
uniform vec2  uTilt;
uniform float uBoot;
uniform float uStandby;
uniform float uPulse;
uniform float uTheme;
uniform float uQuality;

const float PI = 3.14159265;

float hash(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }

float vnoise(vec3 p){
  vec3 i = floor(p); vec3 f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  float a = mix(hash(i.xy + i.z * 7.0),            hash(i.xy + vec2(1.0, 0.0) + i.z * 7.0), f.x);
  float b = mix(hash(i.xy + vec2(0.0, 1.0) + i.z * 7.0), hash(i.xy + vec2(1.0, 1.0) + i.z * 7.0), f.x);
  float c = mix(hash(i.xy + vec2(0.0, 0.0) + (i.z + 1.0) * 7.0), hash(i.xy + vec2(1.0, 0.0) + (i.z + 1.0) * 7.0), f.x);
  float d = mix(hash(i.xy + vec2(0.0, 1.0) + (i.z + 1.0) * 7.0), hash(i.xy + vec2(1.0, 1.0) + (i.z + 1.0) * 7.0), f.x);
  return mix(mix(a, b, f.y), mix(c, d, f.y), f.z);
}

float fbm(vec3 p){
  float s = 0.0, a = 0.5;
  for (int i = 0; i < 3; i++){ s += vnoise(p) * a; p *= 2.03; a *= 0.5; }
  return s;
}

/* one ring at radius rr, thickness th, arc count, phase — returns brightness */
float ring(vec2 p, float rr, float th, float arcs, float phase, float soft){
  float r = length(p);
  float d = abs(r - rr);
  float band = smoothstep(th, 0.0, d);
  if (band <= 0.001) return 0.0;
  float a = atan(p.y, p.x) + phase;
  float arc = smoothstep(-0.15, 0.55, sin(a * arcs));
  return band * arc * soft;
}

/* the whole scene at a point; called three times for the chromatic split */
vec3 scene(vec2 p, float split){
  vec2 q = p + split * normalize(p + 1e-5);
  float r = length(q);
  float amp = uAmp;
  float R = (0.265 + amp * 0.020) * (0.94 + uBoot * 0.06);
  float t = uTime;
  float spin = 0.06 + uMode * 0.045;

  vec3 col = vec3(0.0);

  /* background: a dark room that is warmer near her, or daylight when themed */
  float room = exp(-r * 1.6) * 0.16;
  vec3 back = mix(vec3(0.012, 0.015, 0.026), vec3(0.90, 0.93, 0.97), uTheme);
  col += back + uRim * room * (0.55 + uTheme * 0.25);

  /* ── sphere impostor: displaced surface, so it reads as a volume ── */
  float rr = R;
  vec3 n = vec3(0.0);
  float surf = 0.0;
  if (r < R * 1.02){
    n = vec3(q / R, sqrt(max(0.0, 1.0 - dot(q / R, q / R))));
    float disp = fbm(n * 2.4 + vec3(0.0, t * 0.22, t * 0.11));
    rr = R * (0.96 + disp * 0.10);
    surf = smoothstep(rr + 0.006, rr - 0.010, r);
  }

  if (surf > 0.001){
    float fres = pow(1.0 - clamp(n.z, 0.0, 1.0), 2.4);
    float plasma = fbm(n * 3.1 + vec3(t * 0.16, 0.0, t * 0.07));
    vec3 body = mix(uMid * 0.16, uCore * 0.34, plasma * 0.85 + 0.10);
    body += uMid * fres * (0.55 + amp * 0.5);
    body += uCore * pow(plasma, 4.0) * 0.55;

    /* the hot equator band: the part that moves with the syllable */
    float band = exp(-pow((q.y - sin(t * 0.8) * 0.05) * (26.0 - amp * 12.0), 2.0));
    body += vec3(1.0) * band * (0.10 + amp * 0.30);

    /* viseme: the equator ellipse opens on a vowel */
    float eq = exp(-pow(q.y * (34.0 - uViseme * 26.0), 2.0)) * step(r, rr);
    body += uMid * eq * 0.18 * uViseme;

    col = mix(col, body, surf * (0.94 - uStandby * 0.9));
  }

  /* ── bloom: additive, so it stacks the way light does ── */
  float halo = exp(-max(0.0, r - rr) * (13.0 - amp * 4.0));
  col += (uMid * 0.40 + uCore * 0.18) * halo * (0.16 + amp * 0.34) * (1.0 - uStandby);

  /* corona just outside the shell */
  float cor = exp(-pow(max(0.0, r - rr) * 34.0, 2.0));
  col += uRim * cor * (0.35 + amp * 0.4);

  /* ── rings at different depths: the ones beyond her dim through the body ── */
  float arcs = 3.0 + uMode * 0.7;
  for (int i = 0; i < 5; i++){
    float fi = float(i);
    float depth = fi / 5.0;
    float rad = (0.345 + fi * 0.038) * (1.0 + amp * 0.05) + sin(t * (0.5 + fi * 0.17) + fi) * 0.004;
    float ph = t * (spin * 0.9 + fi * 0.055) + fi * 1.7;
    float soft = mix(1.0, 0.25, depth) * (1.0 - uStandby);
    float behind = step(rr, r) * step(r, rad) * 0.55 + step(rad, rr) * 1.0;
    float b = ring(q, rad, 0.0016 + 0.0009 * sin(t * 0.9 + fi), arcs + fi * 0.5, ph, soft);
    col += mix(uRim, uCore, depth) * b * (0.55 + amp * 0.85) * mix(1.0, behind, 0.35);
  }

  /* radar sweep: the "I am here" tell */
  float sweep = mod(t * (0.35 + spin), PI * 2.0);
  float sa = atan(q.y, q.x);
  float sweepMask = smoothstep(0.55, 0.0, abs(mod(sa - sweep + PI * 3.0, PI * 2.0) - PI));
  col += uCore * sweepMask * exp(-abs(r - rr * 1.02) * 22.0) * 0.35;

  /* ── particles: additive points on their own orbits ── */
  int count = uQuality > 0.7 ? 18 : 10;
  for (int i = 0; i < 18; i++){
    if (i >= count) break;
    float fi = float(i);
    float h1 = hash(vec2(fi, 1.0));
    float h2 = hash(vec2(fi, 7.0));
    float h3 = hash(vec2(fi, 13.0));
    float orb = 0.36 + h1 * 0.22;
    float ang = t * (0.10 + h3 * 0.22) * (h2 > 0.5 ? 1.0 : -1.0) + h2 * 6.28;
    vec3 pos = vec3(cos(ang) * orb, sin(ang * 0.7 + h3) * orb * 0.35, sin(ang) * orb);
    /* project: the z decides size and brightness, the cheap depth cue */
    vec2 sp = pos.xy * (1.0 + pos.z * 0.22);
    float d = length(q - sp);
    float dot_ = smoothstep(0.012 + 0.006 * pos.z, 0.0, d);
    float depthFade = mix(0.28, 1.0, (pos.z + 1.0) * 0.5);
    col += mix(uCore, uMid, h3) * dot_ * depthFade * (0.35 + amp * 0.5) * (1.0 - uStandby);
  }

  /* spectrum: sixteen bars standing behind her, like a light organ */
  float bars = 0.0;
  for (int i = 0; i < 16; i++){
    float fi = float(i);
    float x = (fi - 7.5) * 0.030;
    float h = 0.05 + uBins[i] * 0.22;
    float w = 0.009;
    float bx = smoothstep(w, 0.0, abs(q.x - x));
    float by = smoothstep(0.0, 0.010, (-0.46 + h) - q.y) * smoothstep(0.0, 0.010, q.y + 0.47);
    bars += bx * by * 0.16;
  }
  bars *= smoothstep(rr - 0.005, rr + 0.03, r);   /* she stands in front of them */
  col += uMid * bars * (0.5 + amp * 0.7) * (1.0 - uStandby);

  /* depth of field: the farther from her, the softer and dimmer — reads as lens */
  float dof = smoothstep(0.95, 0.28, r);
  col *= mix(0.55, 1.0, dof);

  /* notification pulse: one expanding ring, then gone */
  float pr = uPulse * 1.5;
  float pulse = smoothstep(0.05, 0.0, abs(r - pr)) * (1.0 - uPulse);
  col += uCore * pulse * 0.8;

  /* standby: everything collapses to one point */
  if (uStandby > 0.5){
    float beat = 0.55 + 0.45 * sin(t * 1.4);
    float d = length(q);
    col = back + uMid * smoothstep(0.018, 0.0, d) * beat * 1.4;
  }

  return col;
}

void main(){
  vec2 uv = (gl_FragCoord.xy - 0.5 * uRes) / min(uRes.x, uRes.y);
  vec2 p = uv - uTilt * 0.045;

  /* chromatic split: three samples, a hair apart, one per channel */
  float split = 0.0016 + uAmp * 0.0016;
  vec3 c;
  c.r = scene(p, split).r;
  c.g = scene(p, 0.0).g;
  c.b = scene(p, -split).b;

  /* filmic-ish tone map, then gamma — stops the plasma blowing out */
  c = c / (c + vec3(0.85));
  c = pow(max(c, 0.0), vec3(0.82));

  /* vignette */
  float v = smoothstep(0.95, 0.15, length(uv));
  c *= mix(0.55, 1.0, v);

  /* boot: ignite from black */
  c *= smoothstep(0.0, 0.35, uBoot);

  gl_FragColor = vec4(c, 1.0);
}`;

  /* ── renderer ─────────────────────────────────────────── */
  let canvas = null;
  let gl = null;
  let prog = null;
  let uni = {};
  let raf = 0;
  let last = 0;
  let lastPaint = 0;
  let glow = 0;
  let mode = 'idle';
  let emotion = 'warm';
  let reduce = false;
  let visible = true;
  let running = false;
  let bootStart = 0;
  let standby = false;
  let pulseAt = 0;
  let tilt = { x: 0, y: 0 };
  let tiltTarget = { x: 0, y: 0 };
  let bud = null;
  let palFrom = null;
  let palTo = null;
  let palAt = 0;
  let palNow = null;
  let bins = new Float32Array(16);
  let spokeAt = 0;
  let lost = false;
  let quality = 1;
  let idleTellAt = 0;
  let idleEvent = 0; // 0 none, 1 sigh, 2 think
  let idleEventAt = 0;

  function voice() {
    return (window.ELLA && window.ELLA.voice) || null;
  }
  function currentMode() {
    const v = voice();
    const now = Date.now();
    if (v && v.isSpeaking && v.isSpeaking()) { spokeAt = now; return 'speaking'; }
    if (mode === 'speaking') return 'listening';
    if (spokeAt && now - spokeAt < 1200 && (mode === 'idle' || mode === 'attentive')) return 'listening';
    return mode;
  }
  function currentEmotion() {
    const v = voice();
    return (v && v.emotion) || emotion;
  }

  function paletteOf(name) {
    const p = (fallback && fallback.palette) ? fallback.palette(name) : null;
    if (!p) return { core: [1, 0.95, 0.9], mid: [1, 0.65, 0.24], rim: [1, 0.37, 0.24] };
    return { core: rgb(p.core), mid: rgb(p.mid), rim: rgb(p.rim) };
  }

  /* Probe on a throwaway canvas: once the real canvas has a WebGL context the
     2D core can never draw on it, so a software rasteriser has to be spotted
     before that. SwiftShader/llvmpipe would burn a core on this shader. */
  function softwareOnly() {
    try {
      const probe = document.createElement('canvas');
      const g = probe.getContext('webgl');
      if (!g) return true;
      const info = g.getExtension('WEBGL_debug_renderer_info');
      const renderer = info ? String(g.getParameter(info.UNMASKED_RENDERER_WEBGL) || '') : '';
      const lose = g.getExtension('WEBGL_lose_context');
      if (lose) lose.loseContext();
      return /swiftshader|llvmpipe|softpipe|software|basic render/i.test(renderer);
    } catch (e) {
      return true;
    }
  }

  function compile(type, src) {    const s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
      const log = gl.getShaderInfoLog(s);
      gl.deleteShader(s);
      throw new Error('shader: ' + log);
    }
    return s;
  }

  function build() {
    const vs = compile(gl.VERTEX_SHADER, VERT);
    const fs = compile(gl.FRAGMENT_SHADER, FRAG);
    prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error('link: ' + gl.getProgramInfoLog(prog));
    gl.useProgram(prog);

    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, 'aPos');
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);

    ['uRes', 'uTime', 'uAmp', 'uViseme', 'uBins', 'uCore', 'uMid', 'uRim', 'uMode', 'uTilt',
      'uBoot', 'uStandby', 'uPulse', 'uTheme', 'uQuality'].forEach((n) => {
      uni[n] = gl.getUniformLocation(prog, n);
    });
  }

  function resize() {
    if (!canvas || !gl) return false;
    const box = canvas.getBoundingClientRect();
    const cw = Math.max(1, Math.round(box.width));
    const ch = Math.max(1, Math.round(box.height));
    const d = budget(cw, window.devicePixelRatio || 1);
    quality = d.quality;
    const w = Math.round(cw * d.dpr);
    const h = Math.round(ch * d.dpr);
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
      gl.viewport(0, 0, w, h);
    }
    return d;
  }

  function paint(now) {
    if (!gl || !prog || lost) return;
    const d = resize();
    if (!d) return;

    const t = reduce ? 0 : now / 1000;
    const v = voice();
    const amp = v ? clamp(v.amp || 0, 0, 1) : 0;
    const dt = last ? Math.min(64, now - last) : 16;
    last = now;
    glow = fallback && fallback.energy ? fallback.energy(amp, glow, dt) : lerp(glow, amp, 0.2);

    /* spectrum → 16 floats, log spaced */
    const src = (v && v.bins) || null;
    if (src && src.length) {
      const nb = src.length;
      for (let i = 0; i < 16; i++) {
        const a = Math.floor(Math.pow(i / 16, 1.7) * nb);
        const b = Math.max(a + 1, Math.floor(Math.pow((i + 1) / 16, 1.7) * nb));
        let sum = 0;
        let c = 0;
        for (let k = a; k < b && k < nb; k++) { sum += src[k]; c++; }
        bins[i] = c ? clamp(Math.pow(sum / c / 255, 0.72) * 1.25, 0, 1) : bins[i] * 0.88;
      }
    } else {
      for (let i = 0; i < 16; i++) bins[i] *= 0.9;
    }

    /* emotion tween, 400ms */
    const target = paletteOf(currentEmotion());
    if (!palNow) palNow = target;
    if (palTo !== target) { palFrom = palNow; palTo = target; palAt = now; }
    const k = clamp((now - palAt) / 400, 0, 1);
    palNow = tweenPalette(palFrom || palNow, palTo, k);

    /* idle micro-life: occasionally a deeper breath, occasionally a "thought" */
    if (!idleTellAt) idleTellAt = now + 7000 + Math.random() * 4000;
    if (now > idleTellAt) {
      idleEvent = Math.random() < 0.5 ? 1 : 2;
      idleEventAt = now;
      idleTellAt = now + 7000 + Math.random() * 4000;
    }
    const evAge = idleEvent ? (now - idleEventAt) : 1e9;
    const sigh = idleEvent === 1 && evAge < 2400 ? Math.sin((evAge / 2400) * Math.PI) : 0;
    const think = idleEvent === 2 && evAge < 1800 ? Math.sin((evAge / 1800) * Math.PI) : 0;

    /* pointer tilt eases in */
    tilt.x = lerp(tilt.x, tiltTarget.x + think * 0.35, 0.06);
    tilt.y = lerp(tilt.y, tiltTarget.y, 0.06);

    const boot = bootStart ? clamp((now - bootStart) / 2000, 0, 1) : 1;
    const pulse = pulseAt ? clamp(1 - (now - pulseAt) / 1100, 0, 1) : 0;
    if (pulse <= 0) pulseAt = 0;

    gl.uniform2f(uni.uRes, canvas.width, canvas.height);
    gl.uniform1f(uni.uTime, t);
    gl.uniform1f(uni.uAmp, clamp(glow + sigh * 0.12, 0, 1));
    gl.uniform1f(uni.uViseme, viseme(v && v.bins));
    gl.uniform1fv(uni.uBins, bins);
    gl.uniform3fv(uni.uCore, palNow.core);
    gl.uniform3fv(uni.uMid, palNow.mid);
    gl.uniform3fv(uni.uRim, palNow.rim);
    gl.uniform1f(uni.uMode, MODE_INDEX[currentMode()] || 0);
    gl.uniform2f(uni.uTilt, tilt.x, tilt.y);
    gl.uniform1f(uni.uBoot, boot);
    gl.uniform1f(uni.uStandby, standby ? 1 : 0);
    gl.uniform1f(uni.uPulse, pulse);
    gl.uniform1f(uni.uTheme, document.body.classList.contains('theme-day') ? 1 : 0);
    gl.uniform1f(uni.uQuality, standByQuality());

    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  function standByQuality() {
    return quality;
  }

  function tick(now) {
    raf = requestAnimationFrame(tick);
    if (!running || !visible || document.hidden) return;
    const fps = budget(canvas.getBoundingClientRect().width, window.devicePixelRatio || 1).fps;
    if (reduce && !bootStart) return;             // one static frame
    if (now - lastPaint < 1000 / fps - 1) return;  // frame budget
    lastPaint = now;
    paint(now);
    if (reduce && bootStart && now - bootStart > 2100) bootStart = 0;
  }

  function attach(el) {
    canvas = el || document.getElementById('ellaCore');
    if (!canvas) return false;
    if (reduce) return false; // reduced motion: the static 2D frame is honest
    try {
      if (softwareOnly()) return false;
      gl = canvas.getContext('webgl', { alpha: false, antialias: false, depth: false, powerPreference: 'low-power' });
      if (!gl) return false;
      build();
    } catch (e) {
      gl = null;
      return false;
    }
    canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); lost = true; });
    canvas.addEventListener('webglcontextrestored', () => {
      lost = false;
      try { build(); } catch (e) { lost = true; }
    });
    resize();
    bootStart = performance.now();
    running = true;
    if (!raf) raf = requestAnimationFrame(tick);

    if ('IntersectionObserver' in window) {
      new IntersectionObserver((es) => { visible = es[0] ? es[0].isIntersecting : true; }, { threshold: 0.01 }).observe(canvas);
    }
    document.addEventListener('pointermove', (e) => {
      const b = canvas.getBoundingClientRect();
      if (!b.width) return;
      tiltTarget.x = clamp(((e.clientX - b.left) / b.width - 0.5) * 1.6, -1, 1);
      tiltTarget.y = clamp(((e.clientY - b.top) / b.height - 0.5) * 1.6, -1, 1);
    }, { passive: true });
    window.addEventListener('resize', () => resize());
    return true;
  }

  /* ── public: same shape as core.js, plus the 3D-only switches ── */
  const api3d = {
    init(el) {
      if (attach(el)) return true;
      if (fallback && fallback.init) fallback.init(el);
      return false;
    },
    stop() {
      running = false;
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
      if (fallback && fallback.stop) fallback.stop();
    },
    setMode(next) {
      if (!MODES[next]) return;
      mode = next;
      spokeAt = 0;
    },
    setEmotion(next) { emotion = next || 'warm'; },
    ignite() { bootStart = performance.now(); },
    standby(on) { standby = !!on; },
    flash() { pulseAt = performance.now(); },
    tilt(x, y) { tiltTarget = { x: clamp(x || 0, -1, 1), y: clamp(y || 0, -1, 1) }; },
    webgl: () => !!gl && !lost,
    mode: currentMode,
    levels: () => ({
      mode: currentMode(),
      emotion: currentEmotion(),
      glow,
      webgl: !!gl && !lost,
      standby,
    }),
    palette: (fallback && fallback.palette) || paletteOf,
    energy: (fallback && fallback.energy) || ((t, p, dt) => lerp(p || 0, t || 0, clamp((dt || 16) / 64, 0.05, 1))),
    ringSpec: (fallback && fallback.ringSpec) || (() => ({ radius: 0.6, spin: 0.1, arcs: 3 })),
    spectrumBars: (fallback && fallback.spectrumBars) || (() => []),
    MODES,
    // pure helpers, exported for checks
    viseme,
    budget,
    tweenPalette,
    rgb,
    MODE_INDEX,
  };

  ELLA.core3d = api3d;
  /* The HUD talks to ELLA.core. WebGL takes it over when it can, and the 2D
     core keeps every method as a fallback, so app.js needs no branch. */
  ELLA.core = api3d;
  ELLA.core2d = fallback;
})();
