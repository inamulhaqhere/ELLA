/* ELLA · portrait — a real face kept alive in the GPU: breathing, blinks, gaze
   parallax and a jaw that follows her actual voice. Falls back to the vector face. */
(function () {
  'use strict';

  const K = 'ella.face.v1';
  const SRC = 'assets/ella-portrait.jpg';

  // landmarks, normalised in the source image (measured on the 1110×832 render)
  const FACE = {
    eyeL: [0.4245, 0.3560],
    eyeR: [0.5680, 0.3505],
    eyeW: 0.0470,
    eyeH: 0.0265,
    mouth: [0.4940, 0.5660],
    mouthW: 0.0405,
    mouthH: 0.0205,
  };

  const VS = `
attribute vec2 aPos;
varying vec2 vUv;
void main(){ vUv = aPos * 0.5 + 0.5; gl_Position = vec4(aPos, 0.0, 1.0); }`;

  const FS = `
precision highp float;
varying vec2 vUv;
uniform sampler2D uTex;
uniform vec2 uRes;
uniform vec2 uImg;
uniform float uTime;
uniform float uOpen;
uniform float uWide;
uniform float uBlink;
uniform vec2 uGaze;
uniform vec2 uEyeL;
uniform vec2 uEyeR;
uniform float uEyeW;
uniform float uEyeH;
uniform vec2 uMouth;
uniform float uMouthW;
uniform float uMouthH;

vec2 cover(vec2 uv){
  float sa = uRes.x / max(uRes.y, 1.0);
  float ia = uImg.x / max(uImg.y, 1.0);
  vec2 s = vec2(1.0);
  if (sa > ia) s.y = ia / sa; else s.x = sa / ia;
  return (uv - 0.5) * s + 0.5;
}

float hash(vec2 p){
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}

void main(){
  vec2 uv = cover(vUv);
  float t = uTime;

  // breath sits low in the frame so the head moves least
  vec2 c = vec2(0.5, 0.46);
  float br = 1.0 + 0.0034 * sin(t * 1.05) + 0.0011 * sin(t * 0.37);
  uv = (uv - c) / br + c;
  uv += vec2(0.0015 * sin(t * 0.23) + uGaze.x * 0.0042,
             0.0010 * sin(t * 0.19) + uGaze.y * 0.0032);

  // blink: squeeze the eye into a line, and let a lid shadow follow
  float lid = 0.0;
  for (int i = 0; i < 2; i++) {
    vec2 e = i == 0 ? uEyeL : uEyeR;
    vec2 p = (uv - e) / vec2(uEyeW, uEyeH);
    float d = length(vec2(p.x, p.y * 0.85));
    float f = smoothstep(1.45, 0.10, d);
    uv.y = e.y + (uv.y - e.y) * (1.0 - 0.87 * uBlink * f);
    lid += smoothstep(0.9, 0.2, d) * smoothstep(0.2, 0.95, uBlink);
  }

  // jaw: sampling higher pulls the lower lip down; width opens the corners
  vec2 m = (uv - uMouth) / vec2(uMouthW, uMouthH);
  float mf = smoothstep(1.6, 0.25, length(m));
  float low = smoothstep(-0.7, 0.55, m.y);
  uv.y -= uOpen * 0.019 * mf * low;
  uv.x = uMouth.x + (uv.x - uMouth.x) * (1.0 - 0.10 * uWide * mf);

  vec3 col = texture2D(uTex, uv).rgb;

  // the dark inside of the mouth, only while it is open
  vec2 mc = (uv - uMouth) / vec2(uMouthW, uMouthH);
  float cav = smoothstep(1.02, 0.15, length(vec2(mc.x, mc.y * 2.05)))
            * smoothstep(-0.15, 0.55, mc.y) * uOpen;
  col = mix(col, col * vec3(0.36, 0.13, 0.15) + vec3(0.015, 0.0, 0.0), cav * 0.8);

  // a closed lid has a shadow under it
  col *= 1.0 - 0.16 * lid;

  // grade: cool the shadows, keep the skin warm
  float lum = dot(col, vec3(0.299, 0.587, 0.114));
  col = mix(col, col * vec3(0.92, 1.0, 1.05), 0.28);
  col += vec3(0.0, 0.006, 0.014) * (1.0 - lum);

  // screen light breathing on the right edge
  col += vec3(0.012, 0.03, 0.045) * smoothstep(0.55, 1.0, uv.x) * (0.55 + 0.45 * sin(t * 0.7));

  // grain + vignette: a photo, not a render
  col += (hash(gl_FragCoord.xy * 0.75 + fract(t) * 91.0) - 0.5) * 0.013;
  vec2 v = vUv - 0.5;
  col *= 1.0 - dot(v, v) * 0.34;

  gl_FragColor = vec4(col, 1.0);
}`;

  let canvas = null, gl = null, prog = null, tex = null, img = null;
  let running = false, enabled = true, ready = false, raf = 0, t0 = 0;
  const U = {};

  function readMode() {
    try { return localStorage.getItem(K) !== 'vector'; } catch (e) { return true; }
  }
  function writeMode(on) {
    try { localStorage.setItem(K, on ? 'photo' : 'vector'); } catch (e) { /* ignore */ }
  }

  function compile(type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      throw new Error(gl.getShaderInfoLog(sh) || 'shader failed');
    }
    return sh;
  }

  function initGL() {
    gl = canvas.getContext('webgl', { alpha: false, antialias: true, premultipliedAlpha: false })
      || canvas.getContext('experimental-webgl');
    if (!gl) return false;
    prog = gl.createProgram();
    gl.attachShader(prog, compile(gl.VERTEX_SHADER, VS));
    gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, FS));
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return false;
    gl.useProgram(prog);

    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, 'aPos');
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);

    for (const name of ['uTex', 'uRes', 'uImg', 'uTime', 'uOpen', 'uWide', 'uBlink', 'uGaze',
      'uEyeL', 'uEyeR', 'uEyeW', 'uEyeH', 'uMouth', 'uMouthW', 'uMouthH']) {
      U[name] = gl.getUniformLocation(prog, name);
    }

    tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, img);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.uniform1i(U.uTex, 0);
    return true;
  }

  function resize() {
    const body = canvas.parentElement;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = Math.max(1, Math.round(body.clientWidth * dpr));
    const h = Math.max(1, Math.round(body.clientHeight * dpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    gl.viewport(0, 0, w, h);
  }

  function levels() {
    const a = window.ELLA && window.ELLA.avatar;
    if (a && a.levels) return a.levels();
    return { open: 0, wide: 0, blink: 0, gazeX: 0, gazeY: 0 };
  }

  function frame(now) {
    raf = requestAnimationFrame(frame);
    if (!ready || !gl) return;
    if (!enabled || document.hidden) return;
    resize();
    const l = levels();
    const t = (now - t0) / 1000;
    gl.uniform2f(U.uRes, canvas.width, canvas.height);
    gl.uniform2f(U.uImg, img.naturalWidth || img.width, img.naturalHeight || img.height);
    gl.uniform1f(U.uTime, t);
    gl.uniform1f(U.uOpen, Math.min(1, (l.open || 0) * 1.15));
    gl.uniform1f(U.uWide, l.wide || 0);
    gl.uniform1f(U.uBlink, Math.min(1, l.blink || 0));
    gl.uniform2f(U.uGaze, l.gazeX || 0, l.gazeY || 0);
    gl.uniform2f(U.uEyeL, FACE.eyeL[0], FACE.eyeL[1]);
    gl.uniform2f(U.uEyeR, FACE.eyeR[0], FACE.eyeR[1]);
    gl.uniform1f(U.uEyeW, FACE.eyeW);
    gl.uniform1f(U.uEyeH, FACE.eyeH);
    gl.uniform2f(U.uMouth, FACE.mouth[0], FACE.mouth[1]);
    gl.uniform1f(U.uMouthW, FACE.mouthW);
    gl.uniform1f(U.uMouthH, FACE.mouthH);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  function applyState() {
    if (!canvas) return;
    canvas.style.opacity = (ready && enabled) ? '1' : '0';
    const meta = document.getElementById('avatarMeta');
    if (meta) meta.textContent = ready && enabled ? 'photo · live' : 'vector · 60fps';
    const btn = document.querySelector('[data-act="face-mode"]');
    if (btn) btn.textContent = ready && enabled ? 'PHOTO' : 'VECTOR';
    const panel = document.getElementById('avatarPanel');
    if (panel) panel.classList.toggle('is-photo', !!(ready && enabled));
  }

  const api = {
    init() {
      const body = document.querySelector('.avatar-body');
      if (!body) return api;
      canvas = document.createElement('canvas');
      canvas.id = 'portrait';
      canvas.setAttribute('aria-hidden', 'true');
      const hud = body.querySelector('.avatar-hud');
      body.insertBefore(canvas, hud || null);
      enabled = readMode();
      img = new Image();
      img.decoding = 'async';
      img.onload = () => {
        ready = !!initGL();
        if (ready) {
          t0 = performance.now();
          if (!raf) raf = requestAnimationFrame(frame);
          window.ELLA && ELLA.avatar && ELLA.avatar.levels && applyState();
        }
        applyState();
      };
      img.onerror = () => { ready = false; applyState(); };
      img.src = SRC;
      applyState();
      window.addEventListener('resize', () => { if (ready) resize(); }, { passive: true });
      return api;
    },
    active: () => !!(ready && enabled),
    ready: () => ready,
    enable(on) { enabled = !!on; writeMode(enabled); applyState(); },
    toggle() { api.enable(!enabled); return enabled; },
    face: FACE,
  };

  window.ELLA = window.ELLA || {};
  window.ELLA.portrait = api;
})();
