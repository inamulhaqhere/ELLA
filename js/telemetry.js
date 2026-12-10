/* ELLA · telemetry — real numbers instead of drift: every model hop, its latency,
   tokens, and an estimated spend. Rates are editable because list prices move. */
(function () {
  'use strict';

  const K = 'ella.telemetry.v1';
  const KR = 'ella.rates.v1';
  const MAX = 600;

  // USD. TTS rates are per 1M characters; LLM rates are per 1M tokens.
  const DEFAULT_RATES = {
    'elevenlabs:*': { chars: 180 },
    'minimax:*': { chars: 100 },
    'cartesia:*': { chars: 65 },
    'openai:tts-1': { chars: 15 },
    'local:*': { chars: 0 },
    'browser:*': { chars: 0 },
    'openai:gpt-4o-mini': { in: 0.15, out: 0.6 },
    'openai:gpt-4o': { in: 2.5, out: 10 },
    'openai:gpt-4.1-mini': { in: 0.4, out: 1.6 },
    'openai:gpt-4.1': { in: 2, out: 8 },
    'openai:*': { in: 1, out: 3 },
    'ollama:*': { in: 0, out: 0 },
    'intent:*': { in: 0, out: 0 },
    'offline:*': { in: 0, out: 0 },
    'deepgram:*': { chars: 0 },
  };

  function read(key, fallback) {
    try { const v = JSON.parse(localStorage.getItem(key)); return v == null ? fallback : v; } catch (e) { return fallback; }
  }
  function write(key, v) {
    try { localStorage.setItem(key, JSON.stringify(v)); } catch (e) { /* private mode */ }
  }

  let rates = Object.assign({}, DEFAULT_RATES, read(KR, {}));
  let log = read(K, []);

  function rateFor(provider, model) {
    const p = String(provider || 'none').toLowerCase();
    const m = String(model || '').toLowerCase();
    const exact = rates[`${p}:${m}`];
    if (exact) return exact;
    const wild = rates[`${p}:*`];
    if (wild) return wild;
    // a model name without a wildcard entry: estimate by family, and say so
    if (/mini/.test(m)) return { in: 0.4, out: 1.6 };
    return { in: 1, out: 3 };
  }

  function costOf(provider, model, usage) {
    const r = rateFor(provider, model);
    let usd = 0;
    if (usage.chars && r.chars) usd += (usage.chars / 1e6) * r.chars;
    if (usage.tokensIn && r.in) usd += (usage.tokensIn / 1e6) * r.in;
    if (usage.tokensOut && r.out) usd += (usage.tokensOut / 1e6) * r.out;
    return usd;
  }

  function estimateTokens(text) {
    const s = String(text || '');
    if (!s) return 0;
    return Math.max(1, Math.round(s.length / 3.8));
  }

  function record(entry) {
    const e = Object.assign({ at: Date.now(), ok: true }, entry);
    e.cost = typeof e.cost === 'number' ? e.cost : costOf(e.provider, e.model, e);
    log.push(e);
    if (log.length > MAX) log = log.slice(-MAX);
    write(K, log);
    render();
    return e;
  }

  /* Wrap one call: const t = start('tts','elevenlabs'); ... t.end({chars}) */
  function start(kind, provider, meta) {
    const t0 = performance.now();
    return {
      end(usage, err) {
        return record(Object.assign({
          kind, provider,
          model: meta && meta.model,
          ms: Math.round(performance.now() - t0),
          ok: !err,
          error: err ? String(err.message || err).slice(0, 120) : undefined,
        }, usage || {}));
      },
    };
  }

  function pct(arr, p) {
    if (!arr.length) return 0;
    const s = arr.slice().sort((a, b) => a - b);
    return s[Math.min(s.length - 1, Math.floor(s.length * p))];
  }

  function summary() {
    const day = new Date().toISOString().slice(0, 10);
    const today = log.filter((e) => new Date(e.at).toISOString().slice(0, 10) === day);
    const ok = today.filter((e) => e.ok);
    const ms = ok.map((e) => e.ms || 0).filter((n) => n > 0);
    const byProvider = {};
    for (const e of today) {
      const k = `${e.kind}:${e.provider}`;
      byProvider[k] = byProvider[k] || { calls: 0, cost: 0, ms: [] };
      byProvider[k].calls += 1;
      byProvider[k].cost += e.cost || 0;
      if (e.ms) byProvider[k].ms.push(e.ms);
    }
    return {
      calls: today.length,
      failed: today.length - ok.length,
      success: today.length ? ok.length / today.length : 1,
      p50: pct(ms, 0.5),
      p95: pct(ms, 0.95),
      tokensIn: today.reduce((n, e) => n + (e.tokensIn || 0), 0),
      tokensOut: today.reduce((n, e) => n + (e.tokensOut || 0), 0),
      cost: today.reduce((n, e) => n + (e.cost || 0), 0),
      byProvider,
      recent: today.slice(-12).reverse(),
    };
  }

  /* ── the server's own numbers ─────────────────────────── */
  /* One rule: usage is measured, remaining is only shown when a vendor sent it
     in a response header. Neither is guessed from the other. */
  let serverStatus = null;
  let statusAt = 0;

  function statusLine() {
    const s = serverStatus;
    if (!s || !s.line) return 'server numbers not read yet';
    const rem = (s.brains || []).filter((b) => b.remaining && b.remaining.tokens != null);
    const tail = rem.length
      ? `remaining ${Math.round(rem[0].remaining.tokens).toLocaleString()} tokens (vendor header)`
      : 'remaining not sent by the vendor — usage only';
    return `server: ${s.line} · ${tail}`;
  }

  async function refreshStatus() {
    if (Date.now() - statusAt < 30000) return serverStatus;
    statusAt = Date.now();
    const A = window.ELLA && window.ELLA.api;
    if (!A || !A.status) return serverStatus;
    const s = await A.status();
    if (s) { serverStatus = s; render(); }
    return serverStatus;
  }

  /* ── the three desk readouts that used to be random ───── */
  function render() {
    const s = summary();
    const $ = (id) => document.getElementById(id);
    if ($('teleValue')) $('teleValue').textContent = s.calls ? (s.success * 100).toFixed(1) : '—';
    if ($('teleSub')) {
      $('teleSub').textContent = s.calls
        ? `success · ${s.calls - s.failed}/${s.calls} calls · p95 ${s.p95}ms`
        : 'no calls recorded yet';
    }
    if ($('loadValue')) $('loadValue').textContent = s.cost ? s.cost.toFixed(s.cost < 0.1 ? 4 : 2) : '0.00';
    const tokens = s.tokensIn + s.tokensOut;
    if ($('tokValue')) $('tokValue').textContent = tokens > 9999 ? `${(tokens / 1000).toFixed(1)}k` : String(tokens);
    if ($('tokNote')) $('tokNote').textContent = `${s.tokensIn} in · ${s.tokensOut} out`;
    if ($('tokMeter')) $('tokMeter').style.setProperty('--w', `${Math.min(100, tokens / 400)}%`);
    if ($('capNote')) $('capNote').textContent = statusLine();
    if ($('loadSub')) $('loadSub').textContent = `${s.calls} calls · ${s.tokensIn + s.tokensOut} tokens · p50 ${s.p50 || 0}ms`;
    if ($('tempValue')) {
      $('tempValue').innerHTML = s.p50 ? `${s.p50}<small>ms</small>` : `—<small>ms</small>`;
    }
    const tnote = $('tempNote');
    if (tnote) tnote.textContent = s.calls ? `median of ${s.calls} calls today` : 'no model calls yet';
    const panel = $('teleBreak');
    if (panel) {
      panel.innerHTML = Object.keys(s.byProvider).sort().map((k) => {
        const r = s.byProvider[k];
        return `<li><b>${k.split(':')[0]}</b> ${k.split(':')[1]} <span>${r.calls}× · ${pct(r.ms, 0.5)}ms · $${r.cost.toFixed(4)}</span></li>`;
      }).join('') || '<li><b>—</b> nothing recorded today<span></span></li>';
    }
    if ($('costChip')) $('costChip').textContent = s.cost.toFixed(s.cost < 0.1 ? 4 : 2);
  }

  const api = {
    record, start, summary, render,
    estimateTokens,
    rates: () => Object.assign({}, rates),
    setRate(key, value) {
      rates[key] = Object.assign({}, rates[key], value);
      write(KR, rates);
      render();
    },
    resetRates() { rates = Object.assign({}, DEFAULT_RATES); write(KR, {}); render(); },
    all: () => log.slice(),
    clear() { log = []; write(K, log); render(); },
  };

  if (!window.ELLA) window.ELLA = {};
  window.ELLA.telemetry = api;

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => { render(); refreshStatus(); });
    else setTimeout(() => { render(); refreshStatus(); }, 0);
    setInterval(() => { render(); refreshStatus(); }, 4000);
  }
})();
