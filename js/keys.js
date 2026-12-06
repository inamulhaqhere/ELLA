/* ELLA · keys — save brain, voice and connector credentials from the browser.
 *
 * The server reads every credential from an environment variable, so before
 * this the only way to set one was `setx` in a Command Prompt and a restart.
 * Here the panel writes `/api/keys`, which stores it in var/keys.json and puts
 * it in the server's environment at once: brain, voice and connectors start
 * working on the next request, without touching a terminal.
 */
(function () {
  'use strict';

  const ELLA = (window.ELLA = window.ELLA || {});
  const api = () => (ELLA.api || {});
  const getJson = (path) => api().call(path);
  const postJson = (path, body) => api().call(path, { method: 'POST', body });

  const GROUP_TITLE = {
    brain: 'BRAIN · answers her thinking',
    voice: 'VOICE · ElevenLabs, MiniMax, others',
    connectors: 'CONNECTORS · the outside accounts she can reach',
  };
  const GROUP_LEAD = {
    brain: 'One key is enough. Claude, OpenAI or Gemini — whichever you have.',
    voice: 'Her server voice chain: ElevenLabs first, then MiniMax, then the rest.',
    connectors: 'Each account she may call — GitHub, Slack, Notion and the others.',
  };

  let cache = null;
  const rowState = {};   // name -> {saved, tested}
  const drafts = {};     // name -> what is typed but not saved yet: a refresh
                         // (tab click, after a save) rebuilds the rows, and
                         // losing a pasted key there looks like the field is broken

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function toast(msg, tone) {
    if (typeof ELLA.toast === 'function') ELLA.toast('KEYS', msg, tone || 'cyan');
  }

  async function fetchCatalog() {
    if (typeof api().call !== 'function') return null;
    try {
      cache = await getJson('/api/keys');
      return cache;
    } catch (err) {
      return null;
    }
  }

  function stateChip(slot) {
    const chip = el('em', 'key-state');
    if (slot.set) {
      chip.textContent = slot.source === 'env' ? 'set · environment' : 'set · saved here';
      chip.classList.add('is-on');
    } else {
      chip.textContent = 'not set';
    }
    return chip;
  }

  function row(slot) {
    const wrap = el('div', 'key-row');
    wrap.dataset.key = slot.name;

    const head = el('div', 'key-head');
    head.append(el('b', null, slot.label), stateChip(slot));
    wrap.append(head);
    wrap.append(el('code', 'key-env', slot.name + (slot.hint ? '  ' + slot.hint : '')));

    const input = document.createElement('input');
    input.type = slot.secret ? 'password' : 'text';
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.placeholder = slot.secret ? 'paste the key' : 'value';
    input.setAttribute('aria-label', slot.label);
    input.value = drafts[slot.name] || '';
    input.addEventListener('input', () => { drafts[slot.name] = input.value; });

    const line = el('div', 'key-line');
    line.append(input);

    const save = el('button', 'btn btn-sm', 'SAVE');
    save.type = 'button';
    const test = el('button', 'btn btn-sm btn-ghost', 'TEST');
    test.type = 'button';
    const forget = el('button', 'btn btn-sm btn-ghost', 'FORGET');
    forget.type = 'button';
    line.append(save, test, forget);
    wrap.append(line);

    const note = el('p', 'key-note');
    note.textContent = rowState[slot.name] || '';
    wrap.append(note);

    const say = (msg, ok) => {
      rowState[slot.name] = msg;
      note.textContent = msg;
      note.classList.toggle('is-ok', !!ok);
      note.classList.toggle('is-bad', ok === false);
    };

    save.addEventListener('click', async () => {
      const value = input.value.trim();
      if (!value && slot.set) { say('type the new value first'); return; }
      save.disabled = true;
      try {
        await postJson('/api/keys', { name: slot.name, value });
        delete drafts[slot.name];
        input.value = '';
        say(value ? 'saved — she can use it now' : 'forgotten', true);
        await refresh(true);
      } catch (err) {
        say('not saved: ' + ((err && err.message) || err), false);
      } finally {
        save.disabled = false;
      }
    });

    test.addEventListener('click', async () => {
      if (input.value.trim()) {
        say('save it first, then test');
        return;
      }
      test.disabled = true;
      say('testing…');
      try {
        const out = await postJson('/api/keys/test', { name: slot.name });
        say((out && out.detail) || (out && out.ok ? 'works' : 'failed'), !!(out && out.ok));
      } catch (err) {
        say('test failed: ' + ((err && err.message) || err), false);
      } finally {
        test.disabled = false;
      }
    });

    forget.addEventListener('click', async () => {
      forget.disabled = true;
      try {
        await postJson('/api/keys', { name: slot.name, value: '' });
        delete drafts[slot.name];
        say('forgotten', true);
        await refresh(true);
      } catch (err) {
        say('not forgotten: ' + ((err && err.message) || err), false);
      } finally {
        forget.disabled = false;
      }
    });

    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); save.click(); }
    });

    return wrap;
  }

  function render() {
    const host = document.getElementById('keysList');
    if (!host) return;
    host.textContent = '';
    if (!cache || !cache.slots) {
      host.append(el('p', 'd-lead', 'The server is not answering, so keys cannot be saved. Start ELLA with start.bat (or npm start) and reopen this panel.'));
      return;
    }

    const ready = cache.ready || {};
    const summary = el('p', 'd-lead');
    summary.textContent = 'brain ' + (ready.brain ? 'ready' : 'needs one key') +
      ' · server voice ' + (ready.voice ? 'ready' : 'not set') +
      ' · connectors ' + (ready.connectors ? 'some ready' : 'none yet');
    host.append(summary);

    cache.groups.forEach((group) => {
      const slots = cache.slots.filter((s) => s.group === group);
      if (!slots.length) return;
      const box = el('section', 'key-group');
      box.append(el('h3', 'd-sub', GROUP_TITLE[group] || group.toUpperCase()));
      box.append(el('p', 'd-lead', GROUP_LEAD[group] || ''));
      slots.forEach((s) => box.append(row(s)));
      host.append(box);
    });

    host.append(el('p', 'key-foot',
      'Saved in var/keys.json on this machine only (owner-readable). A key you ' +
      'saved here wins over the same name in the environment.'));
  }

  async function refresh(force) {
    if (cache && !force) { render(); return cache; }
    await fetchCatalog();
    render();
    return cache;
  }

  /* The VOICE tab's key field feeds the browser's own chain. This pushes the
   * same key to the server slot for that provider, so her server voice works
   * too instead of only the panel's. */
  async function pushVoice() {
    const voice = (ELLA.voice && typeof ELLA.voice.settings === 'function') ? ELLA.voice.settings() : null;
    const cfg = voice || {};
    const prov = String(cfg.provider || '').toLowerCase();
    const map = {
      elevenlabs: ['ELLA_ELEVEN_KEY', cfg.keys && cfg.keys.elevenlabs],
      minimax: ['ELLA_MINIMAX_KEY', cfg.keys && cfg.keys.minimax],
      openai: ['OPENAI_API_KEY', cfg.keys && cfg.keys.openai],
      google: ['GEMINI_API_KEY', cfg.keys && (cfg.keys.google || cfg.keys.gemini)],
      cartesia: ['CARTESIA_API_KEY', cfg.keys && cfg.keys.cartesia],
    };
    const hit = map[prov];
    if (!hit) { toast('this provider has no server key to send', 'amber'); return; }
    const [name, value] = hit;
    if (!value) { toast('paste the key in the field above first', 'amber'); return; }
    try {
      await postJson('/api/keys', { name, value });
      toast(name + ' saved for the server voice', 'cyan');
      await refresh(true);
    } catch (err) {
      toast('could not save: ' + ((err && err.message) || err), 'amber');
    }
  }

  ELLA.keys = { refresh, render, pushVoice, get catalog() { return cache; } };

  function boot() {
    if (document.getElementById('keysList')) refresh(true);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  document.addEventListener('click', (e) => {
    const t = e.target instanceof Element ? e.target.closest('[data-dtab="keys"], [data-act="keys-refresh"], [data-act="keys-push"]') : null;
    if (!t) return;
    if (t.dataset.dtab === 'keys') refresh(true);
    if (t.dataset.act === 'keys-refresh') refresh(true);
    if (t.dataset.act === 'keys-push') pushVoice();
  });
})();
