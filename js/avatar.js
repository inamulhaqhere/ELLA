/* ELLA · avatar — a drawn face, not a photo: breath, blink, gaze and lips that follow her voice. */
(function () {
  'use strict';

  const DW = 400, DH = 300;      // design space
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  const s = {
    t: 0,
    amp: 0,
    ampSmooth: 0,
    mouthOpen: 0,
    mouthWide: 0,
    blink: 0,
    blinkAt: 2.4,
    gazeX: 0,
    gazeY: 0,
    gazeTX: 0,
    gazeTY: 0,
    tilt: 0,
    state: 'idle',
    photo: null,
    photoImg: null,
    lastState: 'idle',
  };

  const COL = {
    skin: '#e6b9a4',
    skinLit: '#f4d2c0',
    skinShade: '#b98a78',
    skinDeep: '#8f5f52',
    hair: '#1a1622',
    hairLit: '#3c3350',
    lip: '#b2506a',
    lipLit: '#e08a9c',
    iris: '#8a6236',
    irisDeep: '#3f2c17',
    sclera: '#f6efe9',
    bg: '#04070c',
    cyan: '#6ff0ff',
    pink: '#ff5f9e',
    amber: '#ffc46b',
  };

  function stateColor() {
    switch (s.state) {
      case 'listening': return COL.pink;
      case 'thinking': return COL.amber;
      case 'speaking': return COL.cyan;
      default: return COL.cyan;
    }
  }

  /* ── canvas fit ──────────────────────────────────────── */
  let canvas = null, ctx = null;

  function resize() {
    if (!canvas) return false;
    const box = canvas.getBoundingClientRect();
    if (!box.width || !box.height) return false;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.round(box.width * dpr);
    const h = Math.round(box.height * dpr);
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { w: box.width, h: box.height };
  }

  /* ── helpers ─────────────────────────────────────────── */
  function path(ctx, pts) {
    ctx.beginPath();
    pts.forEach((p, i) => {
      if (i === 0) ctx.moveTo(p[0], p[1]);
      else ctx.bezierCurveTo(p[0], p[1], p[2], p[3], p[4], p[5]);
    });
    ctx.closePath();
  }

  function lerp(a, b, k) { return a + (b - a) * k; }

  /* ── background: ring, haze, particles ───────────────── */
  const particles = Array.from({ length: 34 }, () => ({
    x: Math.random(), y: Math.random(), z: 0.3 + Math.random() * 0.7, v: 0.02 + Math.random() * 0.05,
  }));

  function drawBackground(w, h) {
    const c = stateColor();
    ctx.clearRect(0, 0, w, h);

    const bg = ctx.createRadialGradient(w * 0.5, h * 0.34, 8, w * 0.5, h * 0.5, Math.max(w, h) * 0.7);
    bg.addColorStop(0, 'rgba(26,44,58,.55)');
    bg.addColorStop(0.5, 'rgba(8,14,21,.35)');
    bg.addColorStop(1, 'rgba(2,4,7,.9)');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    // halo ring behind her
    const R = Math.min(w, h) * 0.42;
    const cx = w / 2, cy = h * 0.5;
    ctx.save();
    ctx.globalCompositeOperation = 'lighter';
    const halo = ctx.createRadialGradient(cx, cy, R * 0.2, cx, cy, R);
    halo.addColorStop(0, `rgba(111,240,255,${0.05 + s.amp * 0.1})`);
    halo.addColorStop(0.7, `rgba(111,240,255,${0.03 + s.amp * 0.05})`);
    halo.addColorStop(1, 'rgba(111,240,255,0)');
    ctx.fillStyle = halo;
    ctx.fillRect(0, 0, w, h);
    ctx.restore();

    // thin arcs
    ctx.save();
    ctx.strokeStyle = `rgba(${hexToRgb(c)},.12)`;
    ctx.lineWidth = 1;
    for (let i = 0; i < 2; i++) {
      ctx.beginPath();
      ctx.arc(cx, cy, R * (0.88 + i * 0.09), s.t * (i ? -0.12 : 0.18), s.t * (i ? -0.12 : 0.18) + 2.2);
      ctx.stroke();
    }
    ctx.restore();

    // particles
    ctx.save();
    for (const p of particles) {
      p.y -= p.v * 0.0016 * (reduceMotion ? 0 : 1);
      if (p.y < -0.05) { p.y = 1.05; p.x = Math.random(); }
      const px = p.x * w, py = p.y * h;
      const a = (0.12 + p.z * 0.25) * (0.6 + Math.sin(s.t * 1.6 + p.x * 20) * 0.4);
      ctx.fillStyle = `rgba(150,232,255,${a.toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(px, py, p.z * 1.5, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();

    // grid floor
    ctx.save();
    ctx.strokeStyle = 'rgba(111,240,255,.06)';
    for (let i = 0; i < 7; i++) {
      const y = h * (0.72 + i * 0.045);
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }
    ctx.restore();
  }

  function hexToRgb(hex) {
    const v = hex.replace('#', '');
    return [
      parseInt(v.slice(0, 2), 16),
      parseInt(v.slice(2, 4), 16),
      parseInt(v.slice(4, 6), 16),
    ].join(',');
  }

  /* ── the face ────────────────────────────────────────── */
  function drawFace() {
    const breath = Math.sin(s.t * 1.15) * 0.004;
    const tilt = s.tilt;
    const gx = s.gazeX, gy = s.gazeY;
    const open = s.mouthOpen;
    const wide = s.mouthWide;

    ctx.save();
    ctx.translate(200, 150 + breath * 300);
    ctx.rotate(tilt * 0.05);
    ctx.translate(-200, -150);

    drawTorso(breath);
    drawHairBack();

    // head group
    ctx.save();
    const hy = gy * 2.2;
    const hx = gx * 3.4;
    ctx.translate(hx, hy);

    drawFaceShape();
    drawEyes(ctx, gx, gy);
    drawBrows(gx);
    drawNose();
    drawMouth(open, wide);
    drawHairFront();
    drawRim();

    ctx.restore();
    ctx.restore();
  }

  function drawTorso(breath) {
    // neck
    const neckGrad = ctx.createLinearGradient(178, 196, 236, 250);
    neckGrad.addColorStop(0, '#c4937f');
    neckGrad.addColorStop(0.45, COL.skin);
    neckGrad.addColorStop(1, '#c79684');
    ctx.fillStyle = neckGrad;
    ctx.beginPath();
    ctx.moveTo(178, 188);
    ctx.bezierCurveTo(178, 214, 170, 230, 152, 244);
    ctx.lineTo(250, 244);
    ctx.bezierCurveTo(231, 230, 222, 214, 222, 188);
    ctx.closePath();
    ctx.fill();

    // neck shadow under jaw
    const nsh = ctx.createRadialGradient(200, 197, 2, 200, 199, 30);
    nsh.addColorStop(0, 'rgba(126,78,66,.5)');
    nsh.addColorStop(1, 'rgba(126,78,66,0)');
    ctx.fillStyle = nsh;
    ctx.beginPath();
    ctx.ellipse(200, 199, 30, 13, 0, 0, Math.PI * 2);
    ctx.fill();

    // collarbone hints
    ctx.strokeStyle = 'rgba(150,96,82,.18)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(180, 236);
    ctx.quadraticCurveTo(196, 241, 204, 241);
    ctx.stroke();

    // shoulders / garment
    const g = ctx.createLinearGradient(0, 236, 0, 300);
    g.addColorStop(0, '#12202c');
    g.addColorStop(1, '#05090f');
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.moveTo(78, 300);
    ctx.bezierCurveTo(96, 258, 146, 240, 176, 236);
    ctx.bezierCurveTo(188, 246, 212, 246, 224, 236);
    ctx.bezierCurveTo(254, 240, 304, 258, 322, 300);
    ctx.closePath();
    ctx.fill();

    // collar line
    ctx.strokeStyle = 'rgba(111,240,255,.18)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(176, 237);
    ctx.bezierCurveTo(188, 250, 212, 250, 224, 237);
    ctx.stroke();

    // shoulder rim light
    ctx.strokeStyle = 'rgba(111,240,255,.22)';
    ctx.beginPath();
    ctx.moveTo(80, 300);
    ctx.bezierCurveTo(98, 258, 146, 240, 176, 236);
    ctx.stroke();
  }

  function drawHairBack() {
    const g = ctx.createLinearGradient(120, 30, 290, 290);
    g.addColorStop(0, '#241d2e');
    g.addColorStop(0.45, '#141019');
    g.addColorStop(1, '#07060b');
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.moveTo(200, 30);
    ctx.bezierCurveTo(268, 30, 292, 86, 288, 138);
    ctx.bezierCurveTo(300, 190, 292, 236, 268, 272);
    ctx.bezierCurveTo(262, 240, 258, 210, 252, 190);
    ctx.bezierCurveTo(250, 224, 240, 250, 226, 268);
    ctx.bezierCurveTo(228, 232, 236, 210, 240, 190);
    ctx.lineTo(160, 190);
    ctx.bezierCurveTo(164, 214, 170, 240, 174, 268);
    ctx.bezierCurveTo(158, 250, 150, 224, 148, 190);
    ctx.bezierCurveTo(142, 210, 138, 238, 132, 272);
    ctx.bezierCurveTo(108, 236, 100, 192, 112, 138);
    ctx.bezierCurveTo(108, 86, 132, 30, 200, 30);
    ctx.closePath();
    ctx.fill();

    // hair sheen
    const sh = ctx.createLinearGradient(140, 40, 200, 150);
    sh.addColorStop(0, 'rgba(120,110,165,.28)');
    sh.addColorStop(1, 'rgba(120,110,165,0)');
    ctx.fillStyle = sh;
    ctx.beginPath();
    ctx.moveTo(200, 32);
    ctx.bezierCurveTo(160, 34, 132, 74, 128, 120);
    ctx.bezierCurveTo(150, 90, 176, 62, 214, 52);
    ctx.closePath();
    ctx.fill();
  }

  function facePath() {
    ctx.beginPath();
    ctx.moveTo(200, 42);
    ctx.bezierCurveTo(236, 42, 255, 66, 257, 104);
    ctx.bezierCurveTo(259, 133, 252, 158, 237, 181);
    ctx.bezierCurveTo(227, 199, 212, 212, 200, 214);
    ctx.bezierCurveTo(188, 212, 173, 199, 163, 181);
    ctx.bezierCurveTo(148, 158, 141, 133, 143, 104);
    ctx.bezierCurveTo(145, 66, 164, 42, 200, 42);
    ctx.closePath();
  }

  function drawFaceShape() {
    // base skin
    facePath();
    const g = ctx.createLinearGradient(140, 60, 260, 220);
    g.addColorStop(0, COL.skinLit);
    g.addColorStop(0.42, COL.skin);
    g.addColorStop(1, COL.skinShade);
    ctx.fillStyle = g;
    ctx.fill();

    ctx.save();
    facePath();
    ctx.clip();

    // right-side shadow (key light from upper left)
    const sh = ctx.createLinearGradient(200, 80, 262, 200);
    sh.addColorStop(0, 'rgba(140,86,72,0)');
    sh.addColorStop(0.55, 'rgba(140,86,72,.20)');
    sh.addColorStop(1, 'rgba(120,70,60,.42)');
    ctx.fillStyle = sh;
    ctx.fillRect(130, 40, 140, 190);

    // forehead light
    const fl = ctx.createRadialGradient(182, 78, 4, 182, 78, 74);
    fl.addColorStop(0, 'rgba(255,236,224,.5)');
    fl.addColorStop(1, 'rgba(255,236,224,0)');
    ctx.fillStyle = fl;
    ctx.fillRect(130, 40, 140, 100);

    // cheeks
    [[168, 158], [236, 156]].forEach(([cx, cy]) => {
      const bl = ctx.createRadialGradient(cx, cy, 1, cx, cy, 26);
      bl.addColorStop(0, 'rgba(206,112,112,.20)');
      bl.addColorStop(1, 'rgba(206,112,112,0)');
      ctx.fillStyle = bl;
      ctx.fillRect(cx - 28, cy - 28, 56, 56);
    });

    // nose shadow ridge
    const ns = ctx.createLinearGradient(200, 132, 214, 168);
    ns.addColorStop(0, 'rgba(150,96,82,.10)');
    ns.addColorStop(1, 'rgba(150,96,82,.20)');
    ctx.fillStyle = ns;
    ctx.beginPath();
    ctx.moveTo(203, 130);
    ctx.bezierCurveTo(206, 146, 214, 156, 214, 163);
    ctx.bezierCurveTo(212, 168, 206, 169, 202, 168);
    ctx.bezierCurveTo(204, 158, 200, 144, 203, 130);
    ctx.fill();

    // chin light
    const cl = ctx.createRadialGradient(200, 206, 2, 200, 206, 22);
    cl.addColorStop(0, 'rgba(255,230,215,.28)');
    cl.addColorStop(1, 'rgba(255,230,215,0)');
    ctx.fillStyle = cl;
    ctx.fillRect(176, 186, 50, 36);
    ctx.restore();

    // jaw edge
    ctx.strokeStyle = 'rgba(140,86,72,.35)';
    ctx.lineWidth = 1;
    facePath();
    ctx.stroke();
  }

  function drawEyes(ctx, gx, gy) {
    const eyes = [{ cx: 173, cy: 127 }, { cx: 227, cy: 127 }];
    const blink = s.blink;   // 0 open .. 1 closed
    const lidY = lerp(-9, 9.6, blink);

    eyes.forEach(({ cx, cy }) => {
      // eye socket shade
      const soc = ctx.createRadialGradient(cx, cy - 2, 1, cx, cy, 17);
      soc.addColorStop(0, 'rgba(160,100,86,.12)');
      soc.addColorStop(1, 'rgba(160,100,86,0)');
      ctx.fillStyle = soc;
      ctx.fillRect(cx - 18, cy - 16, 36, 34);

      ctx.save();
      // eye shape
      ctx.beginPath();
      ctx.ellipse(cx, cy, 15.5, 8.4, 0, 0, Math.PI * 2);
      ctx.clip();

      // sclera
      const sc = ctx.createLinearGradient(cx, cy - 8, cx, cy + 8);
      sc.addColorStop(0, '#efe4dd');
      sc.addColorStop(1, '#ffffff');
      ctx.fillStyle = sc;
      ctx.fillRect(cx - 17, cy - 10, 34, 20);

      // iris
      const ix = cx + gx * 4.2;
      const iy = cy + gy * 2.4;
      const ir = 7.4;
      const ig = ctx.createRadialGradient(ix, iy - 2.4, 1, ix, iy, ir);
      ig.addColorStop(0, '#a8814a');
      ig.addColorStop(0.55, COL.iris);
      ig.addColorStop(1, COL.irisDeep);
      ctx.fillStyle = ig;
      ctx.beginPath();
      ctx.arc(ix, iy, ir, 0, Math.PI * 2);
      ctx.fill();

      // iris fibres
      ctx.strokeStyle = 'rgba(255,220,170,.18)';
      ctx.lineWidth = 0.5;
      for (let i = 0; i < 9; i++) {
        const a = (i / 9) * Math.PI * 2;
        ctx.beginPath();
        ctx.moveTo(ix + Math.cos(a) * 2.4, iy + Math.sin(a) * 2.4);
        ctx.lineTo(ix + Math.cos(a) * ir * 0.92, iy + Math.sin(a) * ir * 0.92);
        ctx.stroke();
      }

      // pupil
      ctx.fillStyle = '#120c07';
      ctx.beginPath();
      ctx.arc(ix, iy, 3.1 + (s.state === 'listening' ? 0.7 : 0), 0, Math.PI * 2);
      ctx.fill();

      // highlights
      ctx.fillStyle = 'rgba(255,255,255,.92)';
      ctx.beginPath();
      ctx.arc(ix - 2.6, iy - 3.2, 2.2, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = 'rgba(255,255,255,.35)';
      ctx.beginPath();
      ctx.arc(ix + 3.4, iy + 2.8, 1.1, 0, Math.PI * 2);
      ctx.fill();

      // shadow from upper lid
      const lidSh = ctx.createLinearGradient(cx, cy - 9, cx, cy + 1);
      lidSh.addColorStop(0, 'rgba(70,40,34,.55)');
      lidSh.addColorStop(1, 'rgba(70,40,34,0)');
      ctx.fillStyle = lidSh;
      ctx.fillRect(cx - 17, cy - 10, 34, 12);

      // eyelid closing
      if (blink > 0.02) {
        const lg = ctx.createLinearGradient(0, lidY - 8, 0, lidY + 1);
        lg.addColorStop(0, COL.skinLit);
        lg.addColorStop(1, COL.skinShade);
        ctx.fillStyle = lg;
        ctx.beginPath();
        ctx.moveTo(cx - 17, cy - 12);
        ctx.lineTo(cx + 17, cy - 12);
        ctx.lineTo(cx + 17, cy + lidY);
        ctx.quadraticCurveTo(cx, cy + lidY + 3.4, cx - 17, cy + lidY);
        ctx.closePath();
        ctx.fill();
      }
      ctx.restore();

      // upper lash line
      ctx.strokeStyle = 'rgba(38,22,22,.88)';
      ctx.lineWidth = 1.9;
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.moveTo(cx - 15, cy - (blink > 0.5 ? 0.5 : 3.2));
      ctx.quadraticCurveTo(cx, cy - (blink > 0.5 ? 1.6 : 9.4), cx + 15, cy - (blink > 0.5 ? 0.5 : 3.4));
      ctx.stroke();

      // outer corner flick
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(cx + 14, cy - 3.6);
      ctx.lineTo(cx + 18.5, cy - 6.4);
      ctx.stroke();

      // lower lash
      ctx.strokeStyle = 'rgba(70,45,42,.32)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(cx - 13, cy + 4.6);
      ctx.quadraticCurveTo(cx, cy + 9.6, cx + 13, cy + 4.2);
      ctx.stroke();
      ctx.lineCap = 'butt';
    });
  }

  function drawBrows(gx) {
    const lift = s.state === 'listening' ? -1.2 : 0;
    [[173, 1], [227, -1]].forEach(([cx, dir]) => {
      ctx.strokeStyle = 'rgba(52,33,34,.78)';
      ctx.lineWidth = 2.6;
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.moveTo(cx - 12.5 + gx * 1.2, 110 + lift);
      ctx.bezierCurveTo(cx - 6 + gx * 1.4, 105.6 + lift, cx + 4 + gx * 1.4, 105.2 + lift, cx + 12.5 + gx * 1.2, 110.5 + lift * 0.6);
      ctx.stroke();
      // brow hair texture
      ctx.strokeStyle = 'rgba(52,33,34,.32)';
      ctx.lineWidth = 1;
      for (let i = 0; i < 6; i++) {
        const t = i / 5;
        const bx = cx - 10 + t * 21;
        const by = 109 - Math.sin(t * Math.PI) * 2.4 + lift;
        ctx.beginPath();
        ctx.moveTo(bx, by + 1.7);
        ctx.lineTo(bx + dir * 1.5, by - 1.2);
        ctx.stroke();
      }
      ctx.lineCap = 'butt';
    });
  }

  function drawNose() {
    ctx.strokeStyle = 'rgba(150,96,82,.30)';
    ctx.lineWidth = 1.1;
    ctx.beginPath();
    ctx.moveTo(198, 140);
    ctx.bezierCurveTo(194, 152, 194, 158, 193, 161);
    ctx.stroke();

    // tip highlight
    ctx.fillStyle = 'rgba(255,232,218,.22)';
    ctx.beginPath();
    ctx.ellipse(200, 157, 4.4, 2.6, 0, 0, Math.PI * 2);
    ctx.fill();

    // nostrils
    ctx.fillStyle = 'rgba(120,72,62,.42)';
    [[194.5, 162.5], [205.5, 162.5]].forEach(([x, y]) => {
      ctx.beginPath();
      ctx.ellipse(x, y, 2.2, 1.2, 0.2, 0, Math.PI * 2);
      ctx.fill();
    });

    // under-nose shadow
    const sh = ctx.createRadialGradient(200, 166, 1, 200, 166, 9);
    sh.addColorStop(0, 'rgba(150,96,82,.20)');
    sh.addColorStop(1, 'rgba(150,96,82,0)');
    ctx.fillStyle = sh;
    ctx.fillRect(190, 158, 20, 14);
  }

  function drawMouth(open, wide) {
    const cy = 186;
    const w = 19.5 + wide * 2.4;
    const op = Math.max(0, Math.min(1, open));

    // upper lip
    ctx.beginPath();
    ctx.moveTo(200 - w, cy - 1);
    ctx.bezierCurveTo(200 - w * 0.6, cy - 6.4 - op * 2.2, 200 - w * 0.22, cy - 4.2 - op * 1.6, 200, cy - 3.4 - op * 1.4);
    ctx.bezierCurveTo(200 + w * 0.22, cy - 4.2 - op * 1.6, 200 + w * 0.6, cy - 6.4 - op * 2.2, 200 + w, cy - 1);
    ctx.bezierCurveTo(200 + w * 0.5, cy + 1.4, 200 - w * 0.5, cy + 1.4, 200 - w, cy - 1);
    ctx.closePath();
    const ug = ctx.createLinearGradient(200, cy - 8, 200, cy + 1);
    ug.addColorStop(0, '#a8475f');
    ug.addColorStop(1, '#c26076');
    ctx.fillStyle = ug;
    ctx.fill();

    // mouth interior
    if (op > 0.03) {
      const oh = 1.4 + op * 9.5;
      ctx.beginPath();
      ctx.ellipse(200, cy + oh * 0.42, w * 0.72, oh, 0, 0, Math.PI * 2);
      ctx.fillStyle = '#3a121d';
      ctx.fill();

      // teeth hint
      if (op > 0.25) {
        ctx.save();
        ctx.beginPath();
        ctx.ellipse(200, cy + oh * 0.42, w * 0.7, oh, 0, 0, Math.PI * 2);
        ctx.clip();
        ctx.fillStyle = 'rgba(248,240,238,.85)';
        ctx.fillRect(200 - w * 0.7, cy - 1, w * 1.4, Math.min(3.4, oh * 0.7));
        ctx.restore();
      }
      // tongue
      if (op > 0.5) {
        ctx.save();
        ctx.beginPath();
        ctx.ellipse(200, cy + oh * 0.42, w * 0.72, oh, 0, 0, Math.PI * 2);
        ctx.clip();
        ctx.fillStyle = 'rgba(160,74,86,.55)';
        ctx.beginPath();
        ctx.ellipse(200, cy + oh * 1.0, w * 0.5, oh * 0.5, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
    }

    // lower lip
    ctx.beginPath();
    ctx.moveTo(200 - w, cy - 0.4);
    ctx.bezierCurveTo(200 - w * 0.6, cy + 2.6 + op * 3.4, 200 - w * 0.3, cy + 5.4 + op * 6.4, 200, cy + 5.6 + op * 6.8);
    ctx.bezierCurveTo(200 + w * 0.3, cy + 5.4 + op * 6.4, 200 + w * 0.6, cy + 2.6 + op * 3.4, 200 + w, cy - 0.4);
    ctx.bezierCurveTo(200 + w * 0.6, cy + 1.2, 200 - w * 0.6, cy + 1.2, 200 - w, cy - 0.4);
    ctx.closePath();
    const lg = ctx.createLinearGradient(200, cy + 1, 200, cy + 12);
    lg.addColorStop(0, '#c2647a');
    lg.addColorStop(0.55, COL.lip);
    lg.addColorStop(1, '#8f3f55');
    ctx.fillStyle = lg;
    ctx.fill();

    // gloss
    ctx.fillStyle = 'rgba(255,225,225,.34)';
    ctx.beginPath();
    ctx.ellipse(200 - 4.5, cy + 4.2 + op * 4.6, 4.6, 1.7, -0.18, 0, Math.PI * 2);
    ctx.fill();

    // mouth line
    ctx.strokeStyle = 'rgba(110,50,62,.55)';
    ctx.lineWidth = 0.9;
    ctx.beginPath();
    ctx.moveTo(200 - w, cy - 0.6);
    ctx.quadraticCurveTo(200, cy + 1.6, 200 + w, cy - 0.6);
    ctx.stroke();

    // philtrum
    ctx.strokeStyle = 'rgba(150,96,82,.16)';
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.moveTo(200, cy - 8);
    ctx.lineTo(200, cy - 3.6);
    ctx.stroke();

    // chin crease
    ctx.strokeStyle = 'rgba(150,96,82,.12)';
    ctx.beginPath();
    ctx.moveTo(198, cy + 16);
    ctx.quadraticCurveTo(200, cy + 18, 202, cy + 16);
    ctx.stroke();
  }

  function drawHairFront() {
    // side sweeps framing the face
    const g = ctx.createLinearGradient(120, 40, 200, 190);
    g.addColorStop(0, '#2a2237');
    g.addColorStop(1, '#0c0a12');
    ctx.fillStyle = g;

    ctx.beginPath();
    ctx.moveTo(200, 34);
    ctx.bezierCurveTo(150, 36, 128, 78, 132, 124);
    ctx.bezierCurveTo(134, 150, 140, 172, 150, 190);
    ctx.bezierCurveTo(146, 160, 148, 132, 156, 116);
    ctx.bezierCurveTo(160, 84, 176, 56, 200, 46);
    ctx.closePath();
    ctx.fill();

    ctx.beginPath();
    ctx.moveTo(200, 34);
    ctx.bezierCurveTo(250, 36, 272, 78, 268, 124);
    ctx.bezierCurveTo(266, 150, 260, 172, 250, 190);
    ctx.bezierCurveTo(254, 160, 252, 132, 244, 116);
    ctx.bezierCurveTo(240, 84, 224, 56, 200, 46);
    ctx.closePath();
    ctx.fill();

    // swept fringe: out from a part on the left, across the forehead
    ctx.beginPath();
    ctx.moveTo(143, 104);
    ctx.bezierCurveTo(146, 60, 168, 34, 206, 34);
    ctx.bezierCurveTo(238, 35, 256, 62, 257, 100);
    ctx.bezierCurveTo(252, 78, 242, 64, 228, 58);
    ctx.bezierCurveTo(210, 50, 188, 56, 172, 74);
    ctx.bezierCurveTo(160, 87, 150, 98, 143, 104);
    ctx.closePath();
    const fg = ctx.createLinearGradient(160, 36, 250, 104);
    fg.addColorStop(0, '#3a3049');
    fg.addColorStop(0.5, '#241e2e');
    fg.addColorStop(1, '#141019');
    ctx.fillStyle = fg;
    ctx.fill();

    // sweep strands
    ctx.strokeStyle = 'rgba(126,114,164,.16)';
    ctx.lineWidth = 0.9;
    [[152, 92, 176, 56, 210, 44], [160, 100, 186, 64, 222, 50]].forEach(([x1, y1, x2, y2, x3, y3]) => {
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.quadraticCurveTo(x2, y2, x3, y3);
      ctx.stroke();
    });

    // loose strand
    ctx.strokeStyle = 'rgba(90,80,120,.5)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(158, 70);
    ctx.bezierCurveTo(152, 96, 156, 124, 166, 146);
    ctx.stroke();

    // strands over shoulders
    ctx.fillStyle = 'rgba(10,8,14,.85)';
    ctx.beginPath();
    ctx.moveTo(126, 170);
    ctx.bezierCurveTo(112, 210, 108, 250, 116, 286);
    ctx.bezierCurveTo(126, 250, 136, 214, 146, 190);
    ctx.closePath();
    ctx.fill();
    ctx.beginPath();
    ctx.moveTo(274, 170);
    ctx.bezierCurveTo(288, 210, 292, 250, 284, 286);
    ctx.bezierCurveTo(274, 250, 264, 214, 254, 190);
    ctx.closePath();
    ctx.fill();
  }

  function drawRim() {
    const c = stateColor();
    const rgb = hexToRgb(c);

    // left cyan rim on face edge
    ctx.save();
    facePath();
    ctx.clip();
    ctx.globalCompositeOperation = 'lighter';
    const lr = ctx.createLinearGradient(140, 90, 168, 190);
    lr.addColorStop(0, `rgba(${rgb},0)`);
    lr.addColorStop(0.5, `rgba(${rgb},${0.16 + s.amp * 0.2})`);
    lr.addColorStop(1, `rgba(${rgb},0)`);
    ctx.strokeStyle = lr;
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(148, 96);
    ctx.bezierCurveTo(147, 140, 154, 170, 170, 190);
    ctx.stroke();

    // warm pink kicker on the right cheek
    const rr = ctx.createLinearGradient(240, 110, 252, 180);
    rr.addColorStop(0, 'rgba(255,95,158,0)');
    rr.addColorStop(0.55, `rgba(255,95,158,${0.12 + s.amp * 0.14})`);
    rr.addColorStop(1, 'rgba(255,95,158,0)');
    ctx.strokeStyle = rr;
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    ctx.moveTo(250, 108);
    ctx.bezierCurveTo(252, 140, 244, 168, 228, 186);
    ctx.stroke();
    ctx.restore();
  }

  /* ── photo mode ──────────────────────────────────────── */
  function drawPhoto(w, h) {
    const img = s.photoImg;
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = '#04070c';
    ctx.fillRect(0, 0, w, h);
    if (!img) return;

    const scale = (Math.max(w / img.width, h / img.height)) * (1.04 + s.mouthOpen * 0.012);
    const dw = img.width * scale;
    const dh = img.height * scale;
    const dx = (w - dw) / 2 + s.gazeX * 6;
    const dy = (h - dh) / 2 + s.gazeY * 4 + Math.sin(s.t * 1.1) * 1.6;
    ctx.drawImage(img, dx, dy, dw, dh);

    // vignette
    const g = ctx.createRadialGradient(w / 2, h * 0.45, Math.min(w, h) * 0.18, w / 2, h * 0.5, Math.max(w, h) * 0.72);
    g.addColorStop(0, 'rgba(0,0,0,0)');
    g.addColorStop(1, 'rgba(2,4,8,.72)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);

    // speaking glow wash
    if (s.amp > 0.02) {
      const c = stateColor();
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      const pulse = ctx.createRadialGradient(w / 2, h * 0.62, 2, w / 2, h * 0.62, w * 0.34);
      pulse.addColorStop(0, `rgba(${hexToRgb(c)},${0.10 + s.amp * 0.22})`);
      pulse.addColorStop(1, `rgba(${hexToRgb(c)},0)`);
      ctx.fillStyle = pulse;
      ctx.fillRect(0, 0, w, h);
      ctx.restore();
    }
  }

  /* ── mouth shape from the word being said ────────────── */
  /* Nearest vowel to the cursor decides the width; a bilabial right after it
     (m, b, p) snaps the lips shut. That is enough to read as speech. */
  function vowelWidth(text, progress) {
    const str = String(text || '');
    if (!str) return 0.5;
    const i = Math.min(str.length - 1, Math.max(0, Math.floor(str.length * progress)));
    const isVowel = (ch) => !!ch && /[aeiouy]/i.test(ch);
    let vi = -1;
    for (let d = 0; d <= 3 && vi < 0; d++) {
      if (isVowel(str[i + d])) vi = i + d;
      else if (isVowel(str[i - d])) vi = i - d;
    }
    if (vi < 0) return /[mbp]/i.test(str) ? 0.16 : 0.22;
    // lips only meet once the cursor reaches the bilabial, not as soon as it
    // exists further along the word
    if (i > vi && /[mbp]/i.test(str[vi + 1] || '')) return 0.16;
    const v = str[vi].toLowerCase();
    if (v === 'a') return 1;
    if (v === 'o' || v === 'u') return 0.78;
    if (v === 'e' || v === 'i') return 0.46;
    return 0.5;
  }

  /* ── loop ────────────────────────────────────────────── */
  function tick(now) {
    const box = resize();
    if (box) {
      s.t = reduceMotion ? 0 : now / 1000;
      const v = window.ELLA && window.ELLA.voice;
      const live = v ? v.amp || 0 : 0;
      s.amp = live;
      s.ampSmooth = lerp(s.ampSmooth, s.amp, 0.35);
      const speakingNow = !!(v && v.isSpeaking && v.isSpeaking());
      const wide = speakingNow && v.progress ? vowelWidth(v.line && v.line.text, v.progress()) : 0.35;
      s.mouthWide = lerp(s.mouthWide, wide, 0.3);
      s.mouthOpen = Math.pow(s.ampSmooth, 0.75) * (0.62 + s.mouthWide * 0.55);

      // gaze easing
      s.gazeX = lerp(s.gazeX, s.gazeTX, 0.06);
      s.gazeY = lerp(s.gazeY, s.gazeTY, 0.06);
      s.tilt = lerp(s.tilt, s.gazeTX * 0.5, 0.05);

      // blink
      if (s.t > s.blinkAt) {
        const b = s.t - s.blinkAt;
        if (b < 0.07) s.blink = b / 0.07;
        else if (b < 0.14) s.blink = 1 - (b - 0.07) / 0.07;
        else if (b < 0.22) s.blink = 0;
        else {
          s.blink = 0;
          s.blinkAt = s.t + 2.2 + Math.random() * 3.8;
        }
      }

      const portraitLive = !!(window.ELLA && window.ELLA.portrait && window.ELLA.portrait.active());
      if (portraitLive) {
        // the photo face draws itself on its own canvas; keep the levels, skip the paint
      } else if (s.photoImg) drawPhoto(box.w, box.h);
      else {
        drawBackground(box.w, box.h);
        const scale = Math.min(box.w / DW, box.h / DH) * 1.13;
        ctx.save();
        ctx.translate(box.w / 2 - (DW / 2) * scale, box.h / 2 - (DH / 2) * scale - box.h * 0.02);
        ctx.scale(scale, scale);
        // soft floor fade
        drawFace();
        ctx.restore();
      }
    }
    requestAnimationFrame(tick);
  }

  /* ── public ──────────────────────────────────────────── */
  const api = {
    init(el) {
      canvas = el || document.getElementById('avatar');
      if (!canvas) return;
      ctx = canvas.getContext('2d');
      window.addEventListener('pointermove', (e) => {
        const r = canvas.getBoundingClientRect();
        if (!r.width) return;
        api.look(((e.clientX - r.left) / r.width) * 2 - 1, ((e.clientY - r.top) / r.height) * 2 - 1);
      }, { passive: true });
      window.addEventListener('pointerleave', () => api.look(0, 0));
      requestAnimationFrame(tick);
    },
    look(x, y) { s.gazeTX = Math.max(-1, Math.min(1, x)); s.gazeTY = Math.max(-1, Math.min(1, y)); },
    setState(state) { s.state = state; },
    setPhoto(dataUrl) {
      if (!dataUrl) {
        s.photoImg = null;
        if (window.ELLA.store) window.ELLA.store.set('avatar.photo', '');
        return;
      }
      const img = new Image();
      img.onload = () => { s.photoImg = img; };
      img.src = dataUrl;
      if (window.ELLA.store) window.ELLA.store.set('avatar.photo', dataUrl);
    },
    restorePhoto() {
      const saved = window.ELLA.store ? window.ELLA.store.get('avatar.photo', '') : '';
      if (saved) api.setPhoto(saved);
    },
    hasPhoto: () => !!s.photoImg,
    levels: () => ({
      open: s.mouthOpen,
      wide: s.mouthWide,
      blink: s.blink,
      amp: s.ampSmooth,
      gazeX: s.gazeX,
      gazeY: s.gazeY,
      state: s.state,
      t: s.t,
    }),
    vowelWidth,
  };

  window.ELLA = window.ELLA || {};
  window.ELLA.avatar = api;
})();
