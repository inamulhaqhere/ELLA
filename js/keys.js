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
    voice: 'Her server voice chain: ElevenLabs first, then MiniMax, then the rest. A spare ElevenLabs key takes over when one runs out of characters; the chips under these rows choose her voice.',
    connectors: 'Each account she may call — GitHub, Slack, Notion and the others.',
  };

  let cache = null;
  const rowState = {};   // name -> {saved, tested}
  const drafts = {};     // name -> what is typed but not saved yet: a refresh
                         // (tab click, after a save) rebuilds the rows, and
                         // losing a pasted key there looks like the field is broken
  const models = {};     // key env -> /api/keys/models answer (the server caches 5 min too)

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

  /* Which models the saved key reaches: free ones marked, every one tappable.
   * A pasted key used to answer only "saved", so a retired model name or a
   * paid-only pick was indistinguishable from a working one — and the paid
   * half of the list was never shown. Clicking a chip stores it as the
   * provider's model (POST /api/keys/model), so the pick is what she calls. */
  function modelsPanel(slot, say) {
    const box = el('div', 'key-models');
    const head = el('div', 'key-models-head');
    const btn = el('button', 'btn btn-sm btn-ghost', 'SHOW MODELS');
    btn.type = 'button';
    const state = el('span', 'key-models-state');
    head.append(btn, state);
    const list = el('div', 'key-model-list');
    box.append(head, list);

    const paint = (out) => {
      list.textContent = '';
      if (!out) return;
      const cur = out.model || out.current || '';
      const all = out.models || [];
      state.textContent = (out.detail || '')
        + (all.length ? ' · ' + all.length + (all.length === 1 ? ' model' : ' models') + ' available' : '');
      if (cur) list.append(el('span', 'key-model is-cur', 'using ' + cur));
      all.forEach((m) => {
        const chip = el('button', 'key-model' + (m.free ? ' is-free' : ''), m.free ? m.id + ' · free' : m.id);
        chip.type = 'button';
        chip.title = m.note || (m.free ? 'free' : 'paid per token');
        chip.addEventListener('click', async () => {
          chip.disabled = true;
          try {
            const out2 = await postJson('/api/keys/model', { name: slot.name, value: m.id });
            say('now using ' + ((out2 && out2.model) || m.id) + ' — ' + (m.note || (m.free ? 'free' : 'paid')), true);
            delete models[slot.name];
            await load(true);
          } catch (err) {
            say('could not switch model: ' + ((err && err.message) || err), false);
          } finally {
            chip.disabled = false;
          }
        });
        list.append(chip);
      });
      if (out.ok && !all.length) list.append(el('span', 'key-models-state', 'the key answered, but its model list was empty'));
    };

    const load = async (force) => {
      if (!slot.set) return;
      if (!force && models[slot.name]) { paint(models[slot.name]); return; }
      state.textContent = 'asking ' + (slot.label || slot.provider) + '…';
      btn.disabled = true;
      try {
        const out = await getJson('/api/keys/models?name=' + encodeURIComponent(slot.name));
        models[slot.name] = out;
        paint(out);
      } catch (err) {
        state.textContent = 'could not ask: ' + ((err && err.message) || err);
      } finally {
        btn.disabled = false;
      }
    };
    btn.addEventListener('click', () => load(true));
    return { box, load, set: (on) => { box.hidden = !on; } };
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

    // A brain key (or a connector that shares one) can name its models, but
    // only once the key is saved: an empty row stays empty.
    if (slot.provider) {
      const panel = modelsPanel(slot, say);
      panel.set(!!slot.set);
      wrap.append(panel.box);
      if (slot.set) panel.load(false);

      // This key can be the brain she answers from first. It writes
      // ELLA_LLM_PROVIDER, which puts that provider at the head of the chain.
      const bar = el('div', 'key-models-head');
      const main = el('button', 'btn btn-sm btn-ghost' + (slot.main ? ' is-on' : ''),
        slot.main ? 'MAIN BRAIN' : 'MAKE MAIN BRAIN');
      main.type = 'button';
      main.title = 'answer from this key first, other brains only as fallback';
      main.addEventListener('click', async () => {
        main.disabled = true;
        try {
          await postJson('/api/keys', { name: 'ELLA_LLM_PROVIDER', value: slot.provider });
          say(slot.label + ' is her main brain now', true);
          await refresh(true);
        } catch (err) {
          say('not switched: ' + ((err && err.message) || err), false);
        } finally {
          main.disabled = false;
        }
      });
      bar.append(main);
      wrap.append(bar);
    }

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

  /* One line in each mood, so a saved key can be heard before a whole reply is
   * spent on it. It goes through the same chain a reply takes: the server voice
   * first, the browser's own voice when the server has nothing to say. */
  const PREVIEW = {
    seductive: 'Aa jao, raat ho gayi hai… main tumhara intezaar kar rahi hoon.',
    warm: 'Chai bana li hai, baith jao — batao kya chal raha hai?',
    playful: 'Acha ji? Main tumhe miss kar rahi thi, aur tum?',
    sad: 'Bura laga sunke… sab theek ho jayega, main hoon na.',
    tired: 'Aaj bahut thak gaya hoon… bas thoda sukoon chahiye.',
    annoyed: 'Yaar, aaj sab kuch bas bas ho gaya hai…',
    focused: 'File save ho gayi, test pass hua, ab deploy kar dun?',
  };

  function previewRow() {
    const box = el('div', 'key-preview');
    box.append(el('p', 'key-note', 'Hear it — one line in each mood, through her real voice chain.'));
    const bar = el('div', 'key-preview-bar');
    Object.keys(PREVIEW).forEach((mood) => {
      const b = el('button', 'btn btn-sm btn-ghost', mood.toUpperCase());
      b.type = 'button';
      b.setAttribute('aria-label', 'speak a line ' + mood);
      b.addEventListener('click', () => {
        if (!window.ELLA || !ELLA.voice || typeof ELLA.voice.speak !== 'function') {
          toast('voice not loaded yet', 'pink');
          return;
        }
        ELLA.voice.speak(PREVIEW[mood], { emotion: mood, autoEmotion: false });
        toast('speaking ' + mood, 'cyan');
      });
      bar.append(b);
    });
    box.append(bar);
    return box;
  }

  /* Her voice, by name. Each backend offers the voices worth hearing; the one
   * in use is marked, and a backend can be made to speak first, so choosing a
   * voice never means finding an id. */
  function voicePicker() {
    const box = el('div', 'key-voice');
    box.append(el('p', 'key-note',
      'Pick the voice she speaks with. A backend without its key still keeps the choice and speaks once the key is there.'));
    const state = el('p', 'key-note');
    const list = el('div', 'key-voice-list');
    box.append(list, state);

    const pick = async (provider, voice, first) => {
      state.textContent = 'saving…';
      state.classList.remove('is-ok', 'is-bad');
      try {
        await postJson('/api/tts/voice', { provider, voice, first });
        state.textContent = first
          ? 'saved — ' + provider + ' now speaks first'
          : 'saved — ' + provider + ' uses ' + voice;
        state.classList.add('is-ok');
        const res = await fetch('/api/tts/voices', { cache: 'no-store' });
        draw(await res.json());
      } catch (err) {
        state.textContent = 'not saved: ' + ((err && err.message) || err);
        state.classList.add('is-bad');
      }
    };

    const draw = (data) => {
      list.textContent = '';
      (data.providers || []).forEach((p) => {
        if (!p.voices || !p.voices.length) return;
        const row = el('div', 'key-voice-row');
        const head = el('div', 'key-voice-head');
        head.append(el('strong', 'key-voice-name', p.label + (p.configured ? ' · key set' : ' · no key')));
        const first = el('button', 'btn btn-sm btn-ghost', data.first === p.id ? 'SPEAKS FIRST' : 'SPEAK FIRST');
        first.type = 'button';
        first.disabled = data.first === p.id;
        first.addEventListener('click', () => pick(p.id, p.current, true));
        head.append(first);
        row.append(head);
        const chips = el('div', 'key-voice-chips');
        p.voices.forEach((v) => {
          const on = v.id === p.current;
          const chip = el('button', 'btn btn-sm ' + (on ? 'btn-primary' : 'btn-ghost'), v.name);
          chip.type = 'button';
          chip.setAttribute('aria-pressed', on ? 'true' : 'false');
          chip.title = v.id;
          chip.addEventListener('click', () => pick(p.id, v.id, false));
          chips.append(chip);
        });
        row.append(chips);
        list.append(row);
      });
      if (!list.children.length) {
        list.append(el('p', 'key-note', 'No named voices came back — type an id in the slot above.'));
      }
    };

    (async () => {
      try {
        const res = await fetch('/api/tts/voices', { cache: 'no-store' });
        if (!res.ok) throw new Error('HTTP ' + res.status);
        draw(await res.json());
      } catch (err) {
        state.textContent = 'could not read her voices: ' + ((err && err.message) || err);
        state.classList.add('is-bad');
      }
    })();
    return box;
  }

  function render() {
    const host = document.getElementById('keysList');
    if (!host) return;
    host.textContent = '';
    if (!cache || !cache.slots) {
      host.append(el('p', 'd-lead', 'The server is not answering, so keys cannot be saved. Start ELLA with start.bat (or npm start) and reopen this panel.'));
      // her browser voice still works here, so the moods can still be heard
      host.append(previewRow());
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
      if (group === 'voice') box.append(voicePicker());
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
