/* ELLA · pair — the phone as a real remote: a QR that carries the bridge address
   and pair code, notifications when a mission needs a yes, and deep-link pairing. */
(function () {
  'use strict';

  let canvas = null;

  function bridgeUrl() {
    const b = window.ELLA && window.ELLA.bridge;
    return (b && b.settings().url) || 'http://127.0.0.1:7842';
  }

  function appUrl() {
    return location.origin + location.pathname;
  }

  function buildLink(code, opts) {
    const o = opts || {};
    const u = new URL(o.app || appUrl());
    u.searchParams.set('bridge', o.bridge || bridgeUrl());
    if (code) u.searchParams.set('code', String(code).trim());
    return u.toString();
  }

  function drawQr(text) {
    if (!canvas) return false;
    const qr = (typeof window.qrcode === 'function') ? window.qrcode(0, 'M') : null;
    if (!qr) return false;
    qr.addData(text, 'Byte');
    qr.make();
    const n = qr.getModuleCount();
    const scale = Math.max(2, Math.floor(220 / n));
    const pad = 3;
    const size = (n + pad * 2) * scale;
    canvas.width = size;
    canvas.height = size;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#0b1220';
    ctx.fillRect(0, 0, size, size);
    ctx.fillStyle = '#8ef0ff';
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        if (qr.isDark(r, c)) ctx.fillRect((c + pad) * scale, (r + pad) * scale, scale, scale);
      }
    }
    return true;
  }

  /* Off by default: the browser only shows notifications after you say yes. */
  async function askNotify() {
    if (typeof Notification === 'undefined') return 'unsupported';
    if (Notification.permission === 'granted') return 'granted';
    if (Notification.permission === 'denied') return 'denied';
    try { return await Notification.requestPermission(); } catch (e) { return 'denied'; }
  }

  function notify(title, body) {
    if (typeof Notification === 'undefined' || Notification.permission !== 'granted') return false;
    try {
      new Notification(title, { body: String(body || ''), icon: 'icons/icon-192.png', tag: 'ella' });
      return true;
    } catch (e) { return false; }
  }

  /* Opening a QR link on the phone pairs it without typing a code. */
  async function fromUrl() {
    const p = new URLSearchParams(location.search);
    const br = p.get('bridge');
    const code = p.get('code');
    if (!br) return false;
    const b = window.ELLA && window.ELLA.bridge;
    if (!b) return false;
    b.save({ url: br, auto: true });
    if (code) {
      const res = await b.pair(code);
      if (res && res.ok) {
        history.replaceState(null, '', location.pathname);
        return true;
      }
    }
    history.replaceState(null, '', location.pathname);
    return false;
  }

  function refresh() {
    const b = window.ELLA && window.ELLA.bridge;
    const codeEl = document.getElementById('pairCode');
    const code = (codeEl && codeEl.value.trim()) || '';
    if (document.getElementById('pairUrl')) document.getElementById('pairUrl').textContent = appUrl();
    if (document.getElementById('pairBridge')) document.getElementById('pairBridge').textContent = (b && b.settings().url) || 'not set';
    drawQr(buildLink(code));
    if (document.getElementById('pairLink')) document.getElementById('pairLink').value = buildLink(code);
  }

  function init() {
    canvas = document.getElementById('pairQr');
    if (!canvas) return;
    refresh();
    const codeEl = document.getElementById('pairCode');
    if (codeEl) codeEl.addEventListener('input', refresh);
    fromUrl().then((ok) => {
      if (ok) {
        const chip = document.getElementById('bridgeChip');
        if (chip) chip.dataset.state = 'linked';
      }
    });
  }

  window.ELLA = window.ELLA || {};
  window.ELLA.pair = {
    init, refresh, buildLink, drawQr, notify, askNotify, fromUrl,
    share: async () => {
      const link = buildLink((document.getElementById('pairCode') || {}).value || '');
      if (navigator.share) { try { await navigator.share({ title: 'ELLA', url: link }); return true; } catch (e) { return false; } }
      try { await navigator.clipboard.writeText(link); return true; } catch (e) { return false; }
    },
  };
})();
