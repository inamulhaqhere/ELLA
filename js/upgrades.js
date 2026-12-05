/* ELLA · upgrades — 25 systems behind one panel: mute and quiet hours, Hindi,
   mood, memory compaction, backup, guard, media, handoff, desk reset and more.
   Every tile either changes real state or says plainly what it needs. */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const KEY = 'ella.upgrades.v1';

  const state = Object.assign({
    dnd: false,
    quiet: false,
    captions: true,
    lang: 'en-US',
    wake: 'ella',
    mood: false,
    costCap: false,
    cap: 2,
    night: false,
    health: false,
    meeting: false,
    clone: 'needs ELEVENLABS key',
  }, (() => {
    try { return JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch (e) { return {}; }
  })());

  function persist() {
    try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) { /* private mode */ }
  }

  const voice = () => (window.ELLA && ELLA.voice) || null;
  const brain = () => (window.ELLA && ELLA.brain) || null;
  const bridge = () => (window.ELLA && ELLA.bridge) || null;
  const desk = () => (window.ELLA && ELLA.desk) || null;

  function note(text) {
    const v = voice();
    if (v && v.speak) v.speak(text, { urgent: true });
    if (desk() && desk().showCaptions) desk().showCaptions({ text, duration: Math.max(1200, text.length * 40) });
  }

  function download(name, obj) {
    const blob = new Blob([typeof obj === 'string' ? obj : JSON.stringify(obj, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
  }

  function applyVoiceSettings() {
    const v = voice();
    if (!v) return false;
    v.updateSettings({ muted: state.dnd, lang: state.lang, wakeWord: state.wake });
    return true;
  }

  /* ── quiet hours: mute on a schedule, no cron needed ────── */
  function inQuietHours() {
    if (!state.quiet) return false;
    const h = new Date().getHours();
    return h >= 22 || h < 7;
  }
  function quietSweep() {
    const v = voice();
    if (!v) return;
    const want = state.dnd || inQuietHours();
    if (v.settings.muted !== want) v.updateSettings({ muted: want });
  }
  setInterval(quietSweep, 60000);

  /* ── user mood: how loud and how fast you talk ───────────── */
  let mood = { on: false, stream: null, ctx: null, analyser: null, level: 0 };
  async function moodStart() {
    if (mood.on) return true;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error('no microphone here');
    mood.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    mood.ctx = new (window.AudioContext || window.webkitAudioContext)();
    const src = mood.ctx.createMediaStreamSource(mood.stream);
    mood.analyser = mood.ctx.createAnalyser();
    mood.analyser.fftSize = 512;
    src.connect(mood.analyser);
    mood.on = true;
    const buf = new Uint8Array(mood.analyser.fftSize);
    const loop = () => {
      if (!mood.on) return;
      mood.analyser.getByteTimeDomainData(buf);
      let sum = 0;
      for (let i = 0; i < buf.length; i++) { const d = (buf[i] - 128) / 128; sum += d * d; }
      const rms = Math.sqrt(sum / buf.length);
      mood.level = mood.level * 0.92 + rms * 0.08;
      requestAnimationFrame(loop);
    };
    loop();
    return true;
  }
  function moodStop() {
    mood.on = false;
    if (mood.stream) mood.stream.getTracks().forEach((t) => t.stop());
    if (mood.ctx) mood.ctx.close().catch(() => {});
    mood.stream = null; mood.ctx = null; mood.analyser = null; mood.level = 0;
  }
  function moodEmotion() {
    // quiet room, tired voice: answer softer instead of chirpy
    if (mood.level < 0.02) return 'gentle';
    if (mood.level > 0.12) return 'focused';
    return null;
  }

  /* ── mood sparse on the speak path without touching every caller ── */
  function wrapSpeak() {
    const v = voice();
    if (!v || v.__upWrapped) return !!v;
    const orig = v.speak.bind(v);
    v.speak = function (text, opts) {
      const o = Object.assign({}, opts || {});
      if (state.mood && mood.on) {
        const e = moodEmotion();
        if (e && !o.emotion) o.emotion = e;
      }
      if (brain() && brain().audit) {
        try { brain().audit.log('voice.speak', String(text || '').slice(0, 60)); } catch (err) { /* audit is best effort */ }
      }
      return orig(text, o);
    };
    v.__upWrapped = true;
    return true;
  }

  /* ── live meeting notes ─────────────────────────────────── */
  const meeting = { rec: null, lines: [] };
  function meetingToggle() {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { note('This browser cannot transcribe live. Chrome or Edge needed.'); return false; }
    if (state.meeting) {
      state.meeting = false;
      try { meeting.rec && meeting.rec.stop(); } catch (e) { /* ignore */ }
      const text = meeting.lines.join(' ').trim();
      if (text && brain()) brain().mem.add('meeting · ' + text.slice(0, 360), { source: 'meeting' });
      meeting.rec = null;
      persist();
      return true;
    }
    meeting.lines = [];
    meeting.rec = new SR();
    meeting.rec.continuous = true;
    meeting.rec.interimResults = false;
    meeting.rec.lang = state.lang;
    meeting.rec.onresult = (ev) => {
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        if (ev.results[i].isFinal) {
          const t = ev.results[i][0].transcript.trim();
          if (t) meeting.lines.push(t);
        }
      }
    };
    meeting.rec.onerror = (ev) => { if (ev.error === 'not-allowed') { state.meeting = false; persist(); } };
    meeting.rec.onend = () => { if (state.meeting) { try { meeting.rec.start(); } catch (e) { /* restart once */ } } };
    meeting.rec.start();
    state.meeting = true;
    persist();
    return true;
  }

  /* ── memory compaction: turn the chat into facts ─────────── */
  function compactMemory() {
    const log = $('chatLog') || $('log');
    const b = brain();
    if (!log || !b) return 0;
    const text = (log.innerText || log.textContent || '').replace(/\s+/g, ' ').trim();
    if (!text) return 0;
    const chunks = text.slice(-4000).split(/(?<=[.!?])\s+/).filter((s) => s.length > 24);
    const seen = new Set();
    let added = 0;
    chunks.slice(-14).forEach((s) => {
      const line = s.replace(/^(you|ella)\s*[:>]\s*/i, '').slice(0, 220);
      const key = line.slice(0, 40).toLowerCase();
      if (seen.has(key)) return;
      seen.add(key);
      if (b.mem.add(line, { source: 'session', confidence: 0.6 })) added += 1;
    });
    note(added ? `Compact ho gaya. ${added} nayi yaadein.` : 'Kuch naya nahi mila compact karne ko.');
    return added;
  }

  /* ── cost cap: stop the expensive chain when today runs hot ── */
  let capNoted = false;
  setInterval(() => {
    if (!state.costCap || !window.ELLA || !ELLA.telemetry) return;
    const s = ELLA.telemetry.summary();
    if ((s.cost || 0) < state.cap) return;
    const v = voice();
    if (v && v.settings.provider !== 'browser') v.updateSettings({ provider: 'browser' });
    if (!capNoted) {
      capNoted = true;
      note(`Daily cap ${state.cap} dollar hit. Browser voice par switch kar diya.`);
      if (brain()) brain().audit.log('cost.cap', `spent ${(s.cost || 0).toFixed(2)} >= ${state.cap}`, { deny: true });
    }
  }, 60000);

  /* ── health watch: battery and heap ─────────────────────── */
  let healthWarned = '';
  async function healthSweep() {
    if (!state.health) return;
    try {
      if (navigator.getBattery) {
        const bat = await navigator.getBattery();
        const k = bat.charging ? 'plug' : Math.round(bat.level * 10);
        if (!bat.charging && bat.level <= 0.15 && healthWarned !== 'bat' + k) {
          healthWarned = 'bat' + k;
          note('Battery fifteen percent. Charger laga lo.');
        }
      }
      const m = performance.memory;
      if (m && m.usedJSHeapSize > 700 * 1048576 && healthWarned !== 'heap') {
        healthWarned = 'heap';
        note('Tab heavy ho raha hai. Reload karna better rahega.');
      }
    } catch (e) { /* battery API is optional */ }
  }
  setInterval(healthSweep, 120000);

  /* ── handoff: is ELLA open in another window? ───────────── */
  let channel = null;
  function handoffPing() {
    try {
      channel = channel || new BroadcastChannel('ella.handoff');
      let replies = 0;
      const onMsg = (ev) => {
        if (ev.data && ev.data.type === 'ping') channel.postMessage({ type: 'pong', at: Date.now() });
        if (ev.data && ev.data.type === 'pong') replies += 1;
      };
      channel.addEventListener('message', onMsg);
      channel.postMessage({ type: 'ping', at: Date.now() });
      setTimeout(() => {
        channel.removeEventListener('message', onMsg);
        note(replies ? `${replies} doosri window ELLA chala rahi hai.` : 'Sirf yehi window khuli hai.');
      }, 450);
    } catch (e) { note('Is browser me handoff nahi chalta.'); }
  }

  /* ── media keys: hand them to the bridge when it is paired ── */
  function wireMedia() {
    if (!navigator.mediaSession) return false;
    const send = (action) => {
      if (brain()) brain().audit.log('media.' + action, 'media key');
      const b = bridge();
      if (b && b.linked()) b.act('open', { target: action }).catch(() => {});
    };
    try {
      navigator.mediaSession.setActionHandler('play', () => send('play'));
      navigator.mediaSession.setActionHandler('pause', () => send('pause'));
      navigator.mediaSession.setActionHandler('nexttrack', () => send('next'));
      navigator.mediaSession.setActionHandler('previoustrack', () => send('prev'));
      navigator.mediaSession.setActionHandler('stop', () => send('stop'));
      return true;
    } catch (e) { return false; }
  }

  /* ── night voice: character follows the clock ───────────── */
  function applyNight() {
    const v = voice();
    if (!state.night || !v || !v.characterForHour) return;
    const c = v.characterForHour(new Date().getHours());
    if (c) v.updateSettings({ character: c });
  }
  setInterval(applyNight, 1800000);

  /* ── knowledge ingest (text or URL through the bridge) ──── */
  async function ingest() {
    const raw = window.prompt('Paste a fact, a note, or an http(s) URL to remember:');
    if (!raw || !brain()) return;
    const text = raw.trim();
    if (/^https?:\/\//i.test(text)) {
      const b = bridge();
      if (!b || !b.linked()) { note('URL ke liye bridge pair karna hoga.'); return; }
      const r = await b.act('web', { url: text });
      if (!r.ok) { note('Fetch fail: ' + r.error); return; }
      const body = String((r.result && (r.result.text || r.result.body)) || '').replace(/\s+/g, ' ').slice(0, 380);
      brain().mem.add(body || text, { source: text.slice(0, 80) });
      note('Page yaad rakh liya.');
      return;
    }
    brain().mem.add(text, { source: 'typed' });
    note('Yaad rakh liya.');
  }

  /* ── the 25 tiles ───────────────────────────────────────── */
  const SYS = [
    {
      key: 'dnd', name: 'DND · MUTE', desc: 'Silence her voice on demand. Lines still appear as captions.',
      run() { state.dnd = !state.dnd; applyVoiceSettings(); persist(); note(state.dnd ? 'Silent mode on.' : 'Voice wapas on.'); },
      on: () => state.dnd,
    },
    {
      key: 'quiet', name: 'QUIET HOURS', desc: 'Auto-mute 22:00 to 07:00 every night.',
      run() { state.quiet = !state.quiet; persist(); quietSweep(); },
      on: () => state.quiet,
    },
    {
      key: 'captions', name: 'CAPTIONS', desc: 'Word-by-word subtitles while she speaks.',
      run() { state.captions = !state.captions; persist(); },
      on: () => state.captions,
    },
    {
      key: 'lang', name: 'LANGUAGE · HI/EN', desc: 'Recognition, prompts and browser voice follow this.',
      run() {
        const order = ['en-US', 'hi-IN', 'en-IN'];
        state.lang = order[(order.indexOf(state.lang) + 1) % order.length];
        persist(); applyVoiceSettings();
        note(state.lang === 'en-US' ? 'English mode.' : 'Hindi mode. Ab Hindi me baat karo.');
      },
      on: () => state.lang !== 'en-US',
      value: () => state.lang,
    },
    {
      key: 'wake', name: 'WAKE WORD', desc: 'The name she listens for when the mic is armed.',
      run() {
        const w = window.prompt('Wake word (say it, spelled simply):', state.wake || 'ella');
        if (!w) return;
        state.wake = w.trim().toLowerCase().slice(0, 24) || 'ella';
        persist(); applyVoiceSettings();
        note(`Wake word: ${state.wake}.`);
      },
      on: () => state.wake !== 'ella',
      value: () => state.wake,
    },
    {
      key: 'mood', name: 'MOOD · USER', desc: 'Reads your mic level and softens her tone when you are quiet.',
      async run() {
        if (state.mood) { state.mood = false; moodStop(); persist(); return; }
        try { await moodStart(); state.mood = true; persist(); note('Mood sensing on.'); }
        catch (e) { note('Mic nahi mila: ' + e.message); }
      },
      on: () => state.mood,
    },
    {
      key: 'compact', name: 'MEMORY · COMPACT', desc: 'Turns the current chat into durable facts before it scrolls away.',
      run() { compactMemory(); },
    },
    {
      key: 'meeting', name: 'MEETING · NOTES', desc: 'Live transcript; on stop the summary lands in memory.',
      run() { meetingToggle(); },
      on: () => state.meeting,
    },
    {
      key: 'focus', name: 'FOCUS · 25/5', desc: 'A pomodoro that speaks when work and break flip.',
      run() { desk() && desk().spawn('focus'); const t = document.querySelector('.tab[data-view="desk"]'); if (t) t.click(); },
    },
    {
      key: 'cost', name: 'COST CAP', desc: 'When today passes the cap she drops to free browser voice.',
      run() {
        if (!state.costCap) {
          const raw = window.prompt('Daily cap in dollars:', String(state.cap));
          if (raw == null) return;
          state.cap = Math.max(0.1, parseFloat(raw) || 2);
          state.costCap = true;
        } else state.costCap = false;
        capNoted = false;
        persist();
      },
      on: () => state.costCap,
      value: () => '$' + state.cap,
    },
    {
      key: 'backup', name: 'BACKUP · EXPORT', desc: 'One JSON with voice, memory, guard, audit and desk layout.',
      run() {
        const out = {};
        for (let i = 0; i < localStorage.length; i++) {
          const k = localStorage.key(i);
          if (k && k.startsWith('ella.')) out[k] = localStorage.getItem(k);
        }
        if (!Object.keys(out).length) { note('Backup ke liye kuch save nahi hai.'); return; }
        download(`ella-backup-${new Date().toISOString().slice(0, 10)}.json`, out);
        note('Backup export ho gaya.');
      },
    },
    {
      key: 'restore', name: 'BACKUP · RESTORE', desc: 'Load a backup file back into this browser.',
      run() {
        const input = document.createElement('input');
        input.type = 'file';
        input.accept = 'application/json,.json';
        input.addEventListener('change', () => {
          const f = input.files && input.files[0];
          if (!f) return;
          const fr = new FileReader();
          fr.onload = () => {
            try {
              const data = JSON.parse(String(fr.result));
              let n = 0;
              Object.keys(data).forEach((k) => {
                if (k.startsWith('ella.')) { localStorage.setItem(k, String(data[k])); n += 1; }
              });
              note(`Restore ho gaya: ${n} keys. Reload karo.`);
            } catch (e) { note('Backup parse nahi hua.'); }
          };
          fr.readAsText(f);
        });
        input.click();
      },
    },
    {
      key: 'audit', name: 'AUDIT · EXPORT', desc: 'Every hands, voice and guard event as JSON.',
      run() {
        const b = brain();
        if (!b) return;
        download(`ella-audit-${Date.now()}.json`, { audit: b.audit.all(), memory: b.mem.all() });
      },
    },
    {
      key: 'guard', name: 'GUARD · PERMISSIONS', desc: 'Turns file writes and shell off or on for her hands.',
      run() {
        const b = brain();
        if (!b) return;
        const g = b.guard.get();
        const next = !(g.write && g.shell);
        b.guard.set({ write: next, shell: next });
        note(next ? 'Hands on: write aur shell allowed.' : 'Hands locked: write aur shell band.');
      },
      value() {
        const b = brain();
        if (!b) return '—';
        const g = b.guard.get();
        return `${g.write ? 'write' : 'no-write'} · ${g.shell ? 'shell' : 'no-shell'}`;
      },
      on() {
        const b = brain();
        return !!(b && b.guard.get().write);
      },
    },
    {
      key: 'kill', name: 'KILL SWITCH', desc: 'Voice muted and every action refused until you turn it back.',
      run() {
        const b = brain();
        if (!b) return;
        const k = !b.guard.get().killed;
        b.guard.set({ killed: k });
        state.dnd = k;
        applyVoiceSettings(); persist();
        if (!k) note('Kill switch off. Main wapas hoon.');
      },
      on() { const b = brain(); return !!(b && b.guard.get().killed); },
    },
    {
      key: 'clip', name: 'CLIPBOARD → MEMORY', desc: 'Whatever you copied becomes a remembered fact.',
      async run() {
        try {
          const t = await navigator.clipboard.readText();
          if (!t || !brain()) { note('Clipboard khali hai.'); return; }
          brain().mem.add(t.slice(0, 380), { source: 'clipboard' });
          note('Clipboard yaad rakh liya.');
        } catch (e) { note('Clipboard padhne ki permission nahi mili.'); }
      },
    },
    {
      key: 'knowledge', name: 'KNOWLEDGE INGEST', desc: 'Paste text or an http(s) link; the page body is saved.',
      run() { ingest(); },
    },
    {
      key: 'handoff', name: 'HANDOFF · WINDOWS', desc: 'Checks whether ELLA is live in another window.',
      run() { handoffPing(); },
    },
    {
      key: 'realtime', name: 'REALTIME VOICE', desc: 'Speech-to-speech socket; needs an OpenAI or Gemini key.',
      async run() {
        const rt = window.ELLA && ELLA.realtime;
        if (!rt) { note('Realtime module load nahi hua.'); return; }
        if (rt.live()) { await rt.close(); note('Realtime band.'); return; }
        const r = await rt.connect();
        note(r && r.ok ? 'Realtime on. Bolo.' : 'Realtime fail: ' + ((r && r.error) || 'no key'));
      },
      on() { const rt = window.ELLA && ELLA.realtime; return !!(rt && rt.live()); },
    },
    {
      key: 'screen', name: 'SCREEN · SHOT', desc: 'Asks the bridge for a screenshot of your laptop.',
      async run() {
        const b = bridge();
        if (!b || !b.linked()) { note('Pehle bridge pair karo.'); return; }
        const r = await b.act('screenshot', {});
        note(r.ok ? 'Screenshot aa gaya.' : 'Screenshot fail: ' + r.error);
        if (r.ok && r.result && r.result.path) window.open('file://' + r.result.path, '_blank');
      },
    },
    {
      key: 'media', name: 'MEDIA · KEYS', desc: 'Play, pause, next go through the bridge to the laptop.',
      run() { note(wireMedia() ? 'Media keys wired.' : 'Media session not supported here.'); },
      on: () => !!(navigator.mediaSession),
    },
    {
      key: 'night', name: 'NIGHT VOICE', desc: 'Character follows the clock: night voice after 22:00.',
      run() { state.night = !state.night; persist(); if (state.night) applyNight(); note(state.night ? 'Night voice on.' : 'Night voice off.'); },
      on: () => state.night,
    },
    {
      key: 'health', name: 'HEALTH · ALERTS', desc: 'Speaks up on low battery or a heavy tab.',
      run() { state.health = !state.health; persist(); if (state.health) healthSweep(); },
      on: () => state.health,
    },
    {
      key: 'clone', name: 'VOICE CLONE', desc: 'Custom voice from a short sample. Needs an ElevenLabs key in the voice lab.',
      run() {
        const btn = document.querySelector('[data-act="drawer"][data-tab="voice"]');
        if (btn) btn.click();
        note('Voice clone ke liye ElevenLabs key chahiye.');
      },
      value: () => (voice() && voice().settings.keys && voice().settings.keys.elevenlabs ? 'key present' : 'no key'),
    },
    {
      key: 'desk', name: 'DESK · RESET', desc: 'Puts every card back to its starting place.',
      run() {
        try { localStorage.removeItem('ella.desk.v1'); } catch (e) { /* ignore */ }
        const stage = $('deskStage');
        if (stage) {
          stage.querySelectorAll('.dcard').forEach((c) => c.remove());
          stage.dataset.built = '0';
          if (desk()) desk().build();
        }
        note('Desk reset.');
      },
    },
  ];

  /* ── panel ──────────────────────────────────────────────── */
  let panel = null;
  let refresh = null;

  function tileHTML(t) {
    const on = t.on ? t.on() : false;
    const val = t.value ? t.value() : '';
    return `<button class="sys-tile${on ? ' is-on' : ''}" type="button" data-key="${t.key}">`
      + `<strong>${t.name}</strong><span>${t.desc}</span>`
      + `<em>${on ? 'on' : 'off'}${val ? ' · ' + val : ''}</em></button>`;
  }

  function open() {
    if (panel && panel.isConnected) { close(); return; }
    panel = document.createElement('div');
    panel.className = 'sys';
    panel.innerHTML = '<div class="sys-panel" role="dialog" aria-modal="true" aria-label="ELLA systems">'
      + '<div class="sys-h"><h2>ELLA · SYSTEMS</h2><span class="d-k">' + SYS.length + ' modules</span>'
      + '<button type="button" data-close aria-label="Close">×</button></div>'
      + '<div class="sys-body">' + SYS.map(tileHTML).join('') + '</div>'
      + '</div>';
    panel.addEventListener('click', (e) => {
      if (e.target === panel || e.target.closest('[data-close]')) { close(); return; }
      const tile = e.target.closest('.sys-tile');
      if (!tile) return;
      const t = SYS.find((s) => s.key === tile.dataset.key);
      if (!t) return;
      Promise.resolve()
        .then(() => t.run())
        .catch((err) => note('Fail: ' + (err && err.message ? err.message : err)))
        .then(() => paint());
    });
    document.body.appendChild(panel);
    refresh = setInterval(paint, 1200);
  }

  function paint() {
    if (!panel || !panel.isConnected) return;
    panel.querySelectorAll('.sys-tile').forEach((el) => {
      const t = SYS.find((s) => s.key === el.dataset.key);
      if (!t) return;
      const on = t.on ? t.on() : false;
      el.classList.toggle('is-on', on);
      const em = el.querySelector('em');
      const val = t.value ? t.value() : '';
      if (em) em.textContent = `${on ? 'on' : 'off'}${val ? ' · ' + val : ''}`;
    });
    const pill = document.querySelector('.pill[data-cmd="silent"]');
    if (pill) pill.classList.toggle('is-on', !!state.dnd);
  }

  function close() {
    if (panel) panel.remove();
    panel = null;
    clearInterval(refresh);
    refresh = null;
  }

  /* ── boot ───────────────────────────────────────────────── */
  function boot() {
    wrapSpeak();
    applyVoiceSettings();
    if (state.night) applyNight();
    if (state.mood) moodStart().catch(() => { state.mood = false; persist(); });
    const pill = document.querySelector('.pill[data-cmd="silent"]');
    if (pill) pill.classList.toggle('is-on', !!state.dnd || inQuietHours());
    quietSweep();
  }

  const api = {
    open, close, state,
    isOn(key) {
      if (key === 'captions') return state.captions !== false;
      const t = SYS.find((s) => s.key === key);
      return t && t.on ? !!t.on() : false;
    },
    toggle(key) {
      const t = SYS.find((s) => s.key === key);
      if (!t) return false;
      Promise.resolve().then(() => t.run()).catch(() => {});
      return t.on ? !t.on() : true;
    },
    mood: () => ({ on: mood.on, level: mood.level }),
    tiles: SYS.map((s) => s.key),
  };

  window.ELLA = window.ELLA || {};
  ELLA.upgrades = api;

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
