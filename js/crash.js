/* ELLA · crash — the report that reaches the server instead of dying in a console.

   Hooks window.onerror and unhandledrejection, redacts anything that looks like
   a key, deduplicates repeated errors (one report per fingerprint per minute)
   and queues offline, so a phone that lost the LAN still tells the story later.

   Exposes: ELLA.crash.state(), .flush(), .test().
*/
(function () {
  'use strict';
  const K = 'ella.crash.v1';
  const MAX_QUEUE = 20;
  const SEEN = new Map();
  let sent = 0;
  let failed = 0;

  function redact(text) {
    return String(text || '')
      .replace(/\b(sk|pk|rk)[-_][A-Za-z0-9_-]{12,}/g, '[redacted-key]')
      .replace(/\b[A-Za-z0-9_-]{32,}\b/g, (m) => (m.length > 40 ? '[redacted-token]' : m))
      .replace(/(api[_-]?key|token|password|secret)\s*[:=]\s*\S+/gi, '$1=[redacted]')
      .replace(/Bearer\s+[A-Za-z0-9._-]+/g, 'Bearer [redacted]')
      .slice(0, 4000);
  }

  function queue() {
    try { return JSON.parse(localStorage.getItem(K) || '[]') || []; } catch (_) { return []; }
  }
  function saveQ(list) {
    try { localStorage.setItem(K, JSON.stringify(list.slice(-MAX_QUEUE))); } catch (_) {}
  }

  function fingerprint(kind, message) {
    let h = 0;
    const s = kind + '|' + message;
    for (let i = 0; i < s.length; i += 1) { h = ((h << 5) - h + s.charCodeAt(i)) | 0; }
    return `f${h >>> 0}`;
  }

  function capture(kind, message, stack, context) {
    const msg = redact(message);
    const fp = fingerprint(kind, msg);
    const now = Date.now();
    const last = SEEN.get(fp) || 0;
    if (now - last < 60000) return { skipped: 'duplicate' };
    SEEN.set(fp, now);
    const item = {
      kind, message: msg, stack: redact(stack),
      context: { ...(context || {}), url: location.href, at: new Date(now).toISOString() },
      version: (window.ELLA && window.ELLA.VERSION) || 'app',
    };
    const list = queue();
    list.push(item);
    saveQ(list);
    flush();
    return { queued: true, fingerprint: fp };
  }

  async function flush() {
    const api = window.ELLA && window.ELLA.api;
    if (!api) return { ok: false, error: 'no api client' };
    const list = queue();
    if (!list.length) return { ok: true, sent: 0 };
    const keep = [];
    for (const item of list) {
      try {
        await api.call('/api/crash', { method: 'POST', body: item, timeout: 6000 });
        sent += 1;
      } catch (_) {
        failed += 1;
        keep.push(item);
      }
    }
    saveQ(keep);
    return { ok: keep.length === 0, sent, queued: keep.length };
  }

  function state() {
    return { queued: queue().length, sent, failed, fingerprints: SEEN.size };
  }

  function test() {
    return capture('test', 'ELLA crash channel test', new Error('test').stack, { manual: true });
  }

  if (typeof window !== 'undefined') {
    window.addEventListener('error', (ev) => {
      const err = ev.error || {};
      capture('error', ev.message || err.message || 'script error', err.stack || '', {
        source: ev.filename, line: ev.lineno, col: ev.colno,
      });
    });
    window.addEventListener('unhandledrejection', (ev) => {
      const reason = ev.reason || {};
      capture('promise', reason.message || String(reason) || 'unhandled rejection',
        reason.stack || '', {});
    });
    window.addEventListener('online', () => { flush().catch(() => {}); });
    setTimeout(() => { flush().catch(() => {}); }, 4000);

    window.ELLA = window.ELLA || {};
    window.ELLA.crash = { capture, flush, state, test, redact, _fingerprint: fingerprint };
  }
})();
