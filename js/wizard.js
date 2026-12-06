/* ELLA · wizard — first run, four small steps, skippable at any point.

   Step 1 checks the brain (is the Python server answering?).
   Step 2 pairs the phone: shows the 6-digit code entry when the server wants a
   token, and the QR from js/vendor/qrcode.js when it does not.
   Step 3 asks for the owner's name and the voice style.
   Step 4 offers the wake word: teach "Ella" locally, or skip.

   Everything lands in localStorage + the server's state KV, so a reload resumes
   where the owner stopped.
*/
(function () {
  'use strict';
  const K = 'ella.wizard.v1';
  const el = (tag, attrs, kids) => {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => {
      if (k === 'class') node.className = v;
      else if (k === 'text') node.textContent = v;
      else if (k === 'html') node.innerHTML = v;
      else if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    });
    (kids || []).forEach((kid) => node.appendChild(kid));
    return node;
  };

  function store() {
    try { return JSON.parse(localStorage.getItem(K) || '{}') || {}; } catch (_) { return {}; }
  }
  function save(patch) {
    const next = { ...store(), ...patch };
    try { localStorage.setItem(K, JSON.stringify(next)); } catch (_) {}
    return next;
  }

  let root = null;
  let step = 1;

  function close(done) {
    if (root) root.remove();
    root = null;
    document.body.classList.remove('is-setup');
    save({ finished: !!done, at: Date.now() });
    try { localStorage.setItem('ella.firstRun', done ? '0' : '1'); } catch (_) {}
  }

  function header(title, sub) {
    return el('div', { class: 'wiz-head' }, [
      el('div', { class: 'wiz-title', text: title }),
      el('div', { class: 'wiz-sub', text: sub }),
    ]);
  }

  function nav(back, next, nextLabel) {
    return el('div', { class: 'wiz-nav' }, [
      back ? el('button', { class: 'wiz-btn ghost', type: 'button', text: 'Back',
        onclick: () => show(step - 1) }) : el('span'),
      el('button', { class: 'wiz-btn', type: 'button', text: nextLabel || 'Next',
        onclick: next }),
    ]);
  }

  async function stepBrain() {
    const api = window.ELLA && window.ELLA.api;
    const status = el('div', { class: 'wiz-status', text: 'Checking the brain…' });
    let online = false;
    if (api) {
      try { online = await api.probe(true); } catch (_) { online = false; }
    }
    status.textContent = online
      ? 'Brain online: the Python server is answering.'
      : 'Brain offline: ELLA will use the local brain. Start the server with npm start to enable memory, voice and tools.';
    status.className = 'wiz-status ' + (online ? 'ok' : 'warn');
    return el('section', { class: 'wiz-step' }, [
      header('1 · The brain', 'Where the answers come from.'),
      status,
      nav(false, () => show(2)),
    ]);
  }

  function stepPair() {
    const api = window.ELLA && window.ELLA.api;
    const code = el('input', { class: 'wiz-input', inputmode: 'numeric', maxlength: '6',
      placeholder: '6-digit code', 'aria-label': 'pairing code' });
    const note = el('div', { class: 'wiz-status', text: 'Pair this device, or skip to use it on this machine only.' });
    const qr = el('div', { class: 'wiz-qr' });
    const pairBtn = el('button', { class: 'wiz-btn', type: 'button', text: 'Pair',
      onclick: async () => {
        if (!api) { note.textContent = 'Server offline.'; return; }
        try {
          const out = await api.pair(code.value.trim(), navigator.platform || 'device');
          note.textContent = out && out.token ? 'Paired.' : 'No token came back.';
          note.className = 'wiz-status ok';
        } catch (err) {
          note.textContent = 'Pairing failed: ' + (err.message || err);
          note.className = 'wiz-status warn';
        }
      } });
    if (api) {
      api.pairNew && api.pairNew('read,write').then((out) => {
        if (!out || !out.code) return;
        note.textContent = `This machine's code: ${out.code} — valid for a few minutes.`;
        if (out.qr && window.QRCode && window.QRCode.toCanvas) {
          const canvas = document.createElement('canvas');
          qr.appendChild(canvas);
          try { window.QRCode.toCanvas(canvas, out.qr, { width: 132, margin: 1 }); } catch (_) {}
        }
      }).catch(() => {});
    }
    return el('section', { class: 'wiz-step' }, [
      header('2 · Pair a device', 'One code, one token: no open door on the network.'),
      note, qr,
      el('div', { class: 'wiz-row' }, [code, pairBtn]),
      nav(true, () => show(3), 'Skip'),
    ]);
  }

  function stepOwner() {
    const name = el('input', { class: 'wiz-input', placeholder: 'Your name', 'aria-label': 'your name' });
    const voice = el('select', { class: 'wiz-input', 'aria-label': 'voice style' });
    ['night', 'warm', 'studio', 'playful'].forEach((v) => {
      voice.appendChild(el('option', { value: v, text: v }));
    });
    return el('section', { class: 'wiz-step' }, [
      header('3 · You', 'She should sound like she knows you.'),
      name, voice,
      nav(true, async () => {
        const s = save({ name: name.value.trim(), style: voice.value });
        const api = window.ELLA && window.ELLA.api;
        if (api && api.online) {
          try {
            await api.kvPut('settings', 'profile', { name: s.name, style: s.style });
          } catch (_) {}
        }
        show(4);
      }),
    ]);
  }

  function stepWake() {
    const note = el('div', { class: 'wiz-status',
      text: 'Optional: teach ELLA her own name. It stays on this device — the microphone is never uploaded.' });
    const teachBtn = el('button', { class: 'wiz-btn ghost', type: 'button', text: 'Teach "Ella"',
      onclick: async () => {
        const wake = window.ELLA && window.ELLA.wake;
        if (!wake) { note.textContent = 'Wake word not available here.'; return; }
        note.textContent = 'Say "Ella" now…';
        try {
          const out = await wake.teach();
          note.textContent = out.ok ? 'Saved. Say "Ella" to wake her.' : ('Could not save: ' + (out.error || ''));
          note.className = 'wiz-status ' + (out.ok ? 'ok' : 'warn');
        } catch (err) {
          note.textContent = 'Microphone refused: ' + (err.message || err);
          note.className = 'wiz-status warn';
        }
      } });
    return el('section', { class: 'wiz-step' }, [
      header('4 · Wake word', 'Hands-free, offline.'),
      note,
      el('div', { class: 'wiz-row' }, [teachBtn,
        el('button', { class: 'wiz-btn', type: 'button', text: 'Finish', onclick: () => close(true) })]),
      nav(true, () => close(true), 'Finish'),
    ]);
  }

  function show(n) {
    if (!root) return;
    step = Math.max(1, Math.min(4, n));
    const body = root.querySelector('.wiz-body');
    body.innerHTML = '';
    const maker = [stepBrain, stepPair, stepOwner, stepWake][step - 1];
    Promise.resolve(maker()).then((node) => body.appendChild(node));
    const dots = root.querySelectorAll('.wiz-dot');
    dots.forEach((d, i) => d.classList.toggle('on', i + 1 === step));
  }

  function open(force) {
    if (root) return state();
    const s = store();
    if (!force && s.finished) return state();
    root = el('div', { class: 'wiz', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'ELLA setup' }, [
      el('div', { class: 'wiz-card' }, [
        el('div', { class: 'wiz-dots' }, [1, 2, 3, 4].map(() => el('span', { class: 'wiz-dot' }))),
        el('div', { class: 'wiz-body' }),
        el('button', { class: 'wiz-close', type: 'button', 'aria-label': 'skip setup', text: '×',
          onclick: () => close(false) }),
      ]),
    ]);
    document.body.appendChild(root);
    document.body.classList.add('is-setup');
    show(s.step || 1);
    return state();
  }

  function state() {
    const s = store();
    return { open: !!root, step, finished: !!s.finished, name: s.name || '', style: s.style || 'night' };
  }

  window.ELLA = window.ELLA || {};
  window.ELLA.wizard = { open, close, state, show };

  /* The setup card is a modal, so it swallows whatever is under it. Opening it
     on a fixed delay after load meant it landed on top of the first tap (a tab
     the owner had already aimed at). It now opens only once the panel has been
     still for a few seconds, and any tap, key or scroll restarts that wait. */
  const IDLE_MS = 5000;
  let idleTimer = 0;
  let armed = false;

  function armIdle() {
    if (!armed) return;
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      if (store().finished) return;
      try { open(false); } catch (_) {}
    }, IDLE_MS);
  }

  if (typeof window !== 'undefined') {
    ['pointerdown', 'keydown', 'touchstart', 'wheel'].forEach((ev) =>
      window.addEventListener(ev, armIdle, { passive: true }));
    window.addEventListener('load', () => {
      const hasServer = window.ELLA && window.ELLA.api;
      if (store().finished || !(hasServer || document.body.dataset.firstRun)) return;
      armed = true;
      armIdle();
    });
  }
})();
