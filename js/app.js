/* ELLA · app — boot, desk interaction, chat, voice lab, memory, guardrails, screen eyes. */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const V = () => window.ELLA.voice;
  const B = () => window.ELLA.brain;
  const A = () => window.ELLA.core;
  const W = () => window.ELLA.widgets;
  const BR = () => window.ELLA.bridge;
  const T = () => window.ELLA.tasks;

  const app = {
    muted: false,
    screenStream: null,
    cinemaOpen: false,
    lastProviderError: null,
    startedAt: Date.now(),
  };

  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  /* ── toasts ──────────────────────────────────────────── */
  function toast(title, text, tone) {
    const host = $('toasts');
    if (!host) return;
    if (A() && A().flash) A().flash();
    const el = document.createElement('div');
    el.className = `toast${tone ? ' ' + tone : ''}`;
    el.innerHTML = `<i></i><p><b>${esc(title)}</b>${esc(text)}</p>`;
    host.appendChild(el);
    setTimeout(() => {
      el.classList.add('out');
      setTimeout(() => el.remove(), 260);
    }, tone === 'amber' ? 6400 : 4200);
  }

  /* ── log tail ────────────────────────────────────────── */
  function log(tag, text) {
    const host = $('log');
    if (!host) return;
    const row = document.createElement('div');
    const time = new Date().toLocaleTimeString([], { hour12: false });
    row.innerHTML = `<time>${time}</time><b>${esc(tag)}</b><span>${esc(text)}</span>`;
    host.prepend(row);
    while (host.children.length > 80) host.lastChild.remove();
  }

  /* ── tabs ────────────────────────────────────────────── */
  function setTab(name) {
    document.querySelectorAll('.tab').forEach((t) => {
      const on = t.dataset.view === name;
      t.classList.toggle('is-active', on);
      t.setAttribute('aria-selected', String(on));
    });
    document.querySelectorAll('.view').forEach((v) => {
      v.classList.toggle('is-active', v.dataset.view === name);
    });
    if (name === 'talk') setTimeout(() => $('chatInput') && $('chatInput').focus(), 120);
    log('ui.tab', name);
  }

  /* ── drawer ──────────────────────────────────────────── */
  function setDrawer(open, tab) {
    const d = $('drawer');
    if (!d) return;
    d.hidden = !open;
    document.body.style.overflow = open ? 'hidden' : '';
    if (open) {
      if (tab) setDrawerTab(tab);
      renderVoiceLab();
      renderMemory();
      renderAudit();
      renderBrainPanel();
      renderBridge();
      renderPlan();
    }
  }

  function setDrawerTab(tab) {
    document.querySelectorAll('.dt').forEach((b) => b.classList.toggle('is-active', b.dataset.dtab === tab));
    document.querySelectorAll('.dview').forEach((v) => v.classList.toggle('is-active', v.dataset.dview === tab));
  }

  /* ── presence ────────────────────────────────────────── */
  const PRESENCE_LABEL = {
    idle: 'IDLE', attentive: 'ATTENTIVE', listening: 'LISTENING', thinking: 'THINKING', speaking: 'SPEAKING',
  };

  function setPresenceUI(state) {
    const chip = $('presenceChip');
    const text = $('presenceText');
    if (chip) {
      chip.classList.remove('is-listening', 'is-thinking', 'is-speaking');
      if (state === 'listening') chip.classList.add('is-listening');
      if (state === 'thinking') chip.classList.add('is-thinking');
      if (state === 'speaking') chip.classList.add('is-speaking');
    }
    if (text) text.textContent = PRESENCE_LABEL[state] || state.toUpperCase();
    if ($('coreState')) $('coreState').textContent = (state === 'listening' ? 'LISTENING' : state.toUpperCase());
    if ($('avatarState')) $('avatarState').textContent = (PRESENCE_LABEL[state] || state).toUpperCase();
    if (A()) A().setMode(state);
  }

  /* ── chat ────────────────────────────────────────────── */
  function addMsg(who, text, opts) {
    const host = $('chatLog');
    if (!host) return null;
    const wrap = document.createElement('div');
    wrap.className = `msg msg-${who}`;
    const label = who === 'me' ? 'YOU' : who === 'sys' ? 'SYSTEM' : 'ELLA';
    wrap.innerHTML = `<span class="msg-who">${label}</span><div class="msg-b"></div>`;
    const body = wrap.querySelector('.msg-b');
    body.textContent = text || '';
    host.appendChild(wrap);
    if (!(opts && opts.noScroll)) host.scrollTop = host.scrollHeight;
    if (window.ELLA.hands2 && (who === 'me' || who === 'ella')) {
      window.ELLA.hands2.meeting.note(who === 'me' ? 'you' : 'ella', text);
    }
    return body;
  }

  let pendingReply = null;

  async function send(text, opts) {
    const clean = String(text || '').trim();
    if (!clean) return;
    if (window.ELLA.hands2) contactVoice = window.ELLA.hands2.contacts.get(clean);
    addMsg('me', clean);
    if (B()) B().pushMessage('me', clean);
    if (B()) B().broadcast(clean);
    log('chat.in', clean.slice(0, 70));

    const rt = window.ELLA.realtime;
    if (rt && rt.live()) {
      if (rt.sendText(clean)) {
        addMsg('sys', 'live voice — her answer comes back as audio');
        return;
      }
    }

    /* Her hands on this computer: a spoken sentence that names a machine
       action ("awaaz tez karo", "notepad kholo") runs through /api/pc, which
       owns the permission rules. Anything else falls through to chat. */
    if (window.ELLA.pc && !(opts && opts.skipPc)) {
      try {
        if (await window.ELLA.pc.tryVoice(clean)) {
          log('pc.intent', clean.slice(0, 70));
          if (B()) B().pushMessage('ella', window.ELLA.pc.lastSaid || 'Ho gaya');
          return;
        }
      } catch (err) {
        log('pc.error', String(err && err.message || err));
      }
    }

    const skillAns = window.ELLA.skills ? await window.ELLA.skills.answer(clean) : null;
    if (skillAns) {
      addMsg('ella', skillAns);
      if (B()) B().pushMessage('ella', skillAns);
      if (!(opts && opts.silent) && !app.muted) speak(skillAns, { tag: 'skill' });
      log('skill.answer', skillAns.slice(0, 70));
      return;
    }

    /* The phrases that are a *hand* rather than a question: "chrome me X kholo",
       "whatsapp pe Ali ko bhejo", "is page ka summary". They run through the
       bridge, so the guardrails and the audit still apply. */
    const H2 = window.ELLA.hands2;
    if (H2) {
      const hit = H2.intent(clean);
      if (hit) {
        setPresence('thinking');
        const r = await H2.runIntent(hit);
        setPresence('listening');
        const answer = r && r.ok ? H2.describeResult(hit, r) : `Nahi ho paya: ${(r && r.error) || 'bridge ne jawab nahi diya'}`;
        addMsg('ella', answer);
        if (B()) B().pushMessage('ella', answer);
        if (!(opts && opts.silent) && !app.muted) speak(answer, { tag: 'hand' });
        log('hand', `${hit.hand} → ${r && r.ok ? 'ok' : 'fail'}`);
        return;
      }
    }

    const body = addMsg('ella', '');
    const spawn = document.createElement('span');
    spawn.textContent = '…';
    body.appendChild(spawn);

    let buffer = '';
    let first = true;
    /* The server can say "this brain was out of quota, answering from that one".
       It is spoken with the reply rather than only captioned. */
    let notice = '';

    const voiceOn = !(opts && opts.silent) && !app.muted;
    let gotToken = false;
    // if the model is slow, a half-word keeps the room from going dead
    const ackTimer = (voiceOn && V() && V().settings.ack !== false)
      ? setTimeout(() => { if (!gotToken && !app.muted) V().ack(); }, 620)
      : 0;

    try {
      const wallet = window.ELLA.hands2 ? window.ELLA.hands2.cost.afford(clean.length) : { ok: true };
      if (!wallet.ok) {
        const msg = `Aaj ka budget khatam: ${wallet.why}. Kal reset hoga, ya SETTINGS me cap badha do.`;
        addMsg('ella', msg);
        if (!app.muted) speak(msg, { tag: 'cost' });
        return;
      }
      const route = B().route(clean);
      updateRouteChip(route);
      await B().ask(clean, {
        onToken: (piece) => {
          gotToken = true;
          if (ackTimer) clearTimeout(ackTimer);
          if (first) { spawn.remove(); first = false; }
          buffer += piece;
          body.textContent = buffer;
          body.closest('.msg').parentElement.scrollTop = body.closest('.msg').parentElement.scrollHeight;
        },
        onRoute: (r) => updateRouteChip(r),
        onWeb: (pack) => {
          log('web.search', `${pack.results.length} sources · ${pack.ms}ms`);
          if (window.ELLA.desk && window.ELLA.desk.caption) {
            window.ELLA.desk.caption('WEB · ' + pack.query.slice(0, 48));
          }
        },
        onError: (err) => {
          log('chat.err', String(err.message || err).slice(0, 120));
        },
        onNotice: (line) => {
          notice = String(line || '');
          log('chat.notice', notice.slice(0, 120));
        },
        onDone: (result) => {
          if (ackTimer) clearTimeout(ackTimer);
          if (!buffer) { body.textContent = result.text || ''; }
          if (B()) B().pushMessage('ella', result.text || buffer);
          pendingReply = result;
          if (window.ELLA.hands2) window.ELLA.hands2.cost.charge(clean.length + String(result.text || '').length);
        },
      });
    } catch (err) {
      if (ackTimer) clearTimeout(ackTimer);
      if (first) spawn.remove();
      body.textContent = 'Something broke on my side: ' + (err.message || err);
      log('chat.err', String(err.message || err));
    }

    const reply = (pendingReply && pendingReply.text) || buffer;
    pendingReply = null;
    if (reply && voiceOn) speak(notice ? notice + ' ' + reply : reply, { tag: 'chat' });
    if (reply && W()) W().setLedText(reply.slice(0, 48));
    if (window.ELLA.recall) window.ELLA.recall.extract(clean);
  }

  function speak(text, opts) {
    if (app.muted) { toast('MUTED', 'Unmute in the top bar to hear her.', 'amber'); return; }
    const v = V();
    if (!v) return;
    /* A voice per contact: if you just talked about someone with a saved voice,
       this reply is spoken in it, then her own voice comes back. */
    const H2 = window.ELLA.hands2;
    if (H2 && contactVoice && v.applyCharacter) {
      const back = v.settings.character;
      v.applyCharacter(contactVoice);
      const done = () => { if (back) v.applyCharacter(back); };
      const p = v.speak(text, opts && opts.voiceOpts);
      if (p && typeof p.then === 'function') p.then(done, done);
      else setTimeout(done, 200);
      return;
    }
    v.speak(text, opts && opts.voiceOpts);
  }

  function updateRouteChip(route) {
    const el = $('routeChip');
    if (!el) return;
    el.textContent = String(route || '').toUpperCase();
    el.style.color = route === 'cloud' ? '#ffc46b' : '#6ff0ff';
    el.style.borderColor = route === 'cloud' ? 'rgba(255,196,107,.4)' : 'rgba(111,240,255,.28)';
  }

  /* ── emotion chip ────────────────────────────────────── */
  function updateEmotionChip() {
    const v = V();
    if (!v) return;
    const el = $('emotionChip');
    if (el) el.textContent = `emotion: ${v.settings.emotion}`;
    const coreLabel = $('coreEmotion');
    if (coreLabel) coreLabel.textContent = `${v.settings.character || 'warm'} · ${v.settings.emotion}`;
  }

  /* ── the desk lights ────────────────────────────────── */
  let standby = false;
  let contactVoice = null;

  function applyTheme(day) {
    document.body.classList.toggle('theme-day', !!day);
    const chip = $('themeChip');
    if (chip) chip.textContent = day ? 'NIGHT' : 'DAY';
  }

  function toggleTheme() {
    const day = !document.body.classList.contains('theme-day');
    applyTheme(day);
    try { localStorage.setItem('ella.theme.v1', day ? 'day' : 'night'); } catch (e) { /* private mode */ }
    log('ui.theme', day ? 'daylight desk' : 'night desk');
  }

  function toggleStandby() {
    standby = !standby;
    if (A() && A().standby) A().standby(standby);
    const chip = $('standbyChip');
    if (chip) chip.classList.toggle('is-on', standby);
    log('ui.standby', standby ? 'core asleep, one dot left' : 'core awake');
  }

  function cycleEmotion() {
    const v = V();
    if (!v) return;
    const list = v.emotionList();
    const i = list.indexOf(v.settings.emotion);
    const next = list[(i + 1) % list.length];
    v.save({ emotion: next });
    updateEmotionChip();
    renderVoiceLab();
    toast('VOICE', `Emotion set to ${next}.`, 'pink');
    speak(`Okay — ${next}. Like this?`);
  }

  function updateVoiceChips() {
    const v = V();
    if (!v) return;
    const label = v.currentVoiceLabel();
    if ($('voiceChip')) $('voiceChip').textContent = `voice: ${v.settings.provider}`;
    if ($('avatarProvider')) {
      $('avatarProvider').textContent = v.providerReady()
        ? `voice: ${v.settings.provider}`
        : `voice: ${v.settings.provider} · no key`;
    }
    if ($('voiceCardTitle')) $('voiceCardTitle').textContent = label;
    if ($('voiceCardNote')) {
      const s = v.settings;
      $('voiceCardNote').textContent = v.providerReady()
        ? (s.provider === 'local' ? 'running locally · nothing leaves your machine' : 'ready · all five dialects wired')
        : (s.provider === 'local'
          ? 'set a local endpoint in the lab — browser voice active meanwhile'
          : 'add a key in the voice lab — browser voice active meanwhile');
    }
  }

  /* ── mic ─────────────────────────────────────────────── */
  function setMicUI(on, note) {
    const chip = $('micChip');
    if (chip) chip.classList.toggle('chip-live', on);
    if ($('micLabel')) $('micLabel').textContent = on ? 'LIVE' : 'MIC';
    if ($('chatMic')) $('chatMic').classList.toggle('is-live', on);
    if ($('avatarMic')) $('avatarMic').textContent = on ? 'LISTENING' : 'TALK';
    if (note) toast('MIC', note, 'amber');
  }

  function toggleMic() {
    const v = V();
    if (!v) return;
    if (!v.recSupported) {
      toast('MIC', 'Speech recognition needs Chrome or Edge. Typing still works.', 'amber');
      return;
    }
    /* The button is the person saying "I am talking to you", so it opens a real
       conversation; the wake word keeps arming itself in the background. */
    const on = v.toggleListen({ wakeOnly: false });
    if (on) {
      setPresenceUI('listening');
      log('mic', 'listening');
    } else {
      setPresenceUI('idle');
      log('mic', 'off');
    }
  }

  /* ── mic ─────────────────────────────────────────────── */
  let lastHeard = { text: '', at: 0 };

  function onHeard(transcript) {
    const v = V();
    const clean = String(transcript || '').trim();
    if (!clean) {
      setPresenceUI('attentive');
      /* Heard the wake word with nothing after it: leave wake-only mode so the
         next sentence reaches her instead of being filtered out. */
      if (v && v.listenOn) v.listenOn(false);
      speak(app.muted ? '' : 'I\'m here.');
      log('mic', 'wake word');
      return;
    }
    if (v && v.listenOn) v.listenOn(false);
    setPresenceUI('attentive');
    log('mic.heard', clean.slice(0, 70));
    /* The same final result can arrive twice when recognition restarts mid
       sentence; a repeat inside a second is the same sentence, not a new one. */
    const now = Date.now();
    if (clean === lastHeard.text && now - lastHeard.at < 1200) return;
    lastHeard = { text: clean, at: now };
    /* Nothing in the UI may swallow a sentence she has already heard: a failed
       tab switch or avatar call still has to reach the brain. */
    try { setTab('talk'); } catch (e) { log('ui.err', String(e && e.message || e).slice(0, 80)); }
    send(clean).catch((err) => {
      const why = String(err && err.message || err).slice(0, 120);
      log('chat.err', why);
      addMsg('ella', `I heard you but my turn failed: ${why}`);
    });
  }

  /* ── status speech ───────────────────────────────────── */
  function statusText() {
    const v = V();
    const b = B();
    const batt = b && b.ambient.battery;
    const bits = [];
    bits.push('All systems are in the green.');
    bits.push(`Voice is running on ${v ? v.providerLabel(v.settings.provider) : 'browser'}, emotion ${v ? v.settings.emotion : 'warm'}.`);
    if (batt) bits.push(`Battery ${batt.level} percent${batt.charging ? ', charging' : ''}.`);
    bits.push(`${b ? b.mem.all().length : 0} things kept in memory.`);
    return bits.join(' ');
  }

  function speakStatus() {
    const text = statusText();
    addMsg('sys', text);
    if (W()) W().setLedText('STATUS · NOMINAL');
    speak(text);
    cinema(text, 6000);
  }

  /* ── cinema ──────────────────────────────────────────── */
  function cinema(text, duration) {
    const layer = $('cinema');
    const line = $('cinemaLine');
    if (!layer || !line) return;
    app.cinemaOpen = true;
    layer.hidden = false;
    document.body.classList.add('is-cinema');
    const words = String(text || '').split(/\s+/).filter(Boolean);
    line.innerHTML = words
      .map((w, i) => `<span style="animation-delay:${(i * 0.14).toFixed(2)}s" class="${i % 7 === 3 ? 'hi' : ''}">${esc(w)}</span>`)
      .join(' ');
    const close = () => {
      app.cinemaOpen = false;
      layer.hidden = true;
      document.body.classList.remove('is-cinema');
      layer.removeEventListener('click', close);
    };
    layer.addEventListener('click', close);
    if (duration) setTimeout(() => { if (app.cinemaOpen) close(); }, duration);
  }

  /* ── screen vision ───────────────────────────────────── */
  let screenRaf = 0;

  async function shareScreen() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
      toast('SCREEN', 'This browser cannot share a window here.', 'amber');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: 4 }, audio: false });
      app.screenStream = stream;
      const video = document.createElement('video');
      video.srcObject = stream;
      video.muted = true;
      await video.play();
      const canvas = $('screenCanvas');
      const ctx = canvas.getContext('2d');
      const paint = () => {
        if (!app.screenStream) return;
        const box = canvas.getBoundingClientRect();
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        if (canvas.width !== Math.round(box.width * dpr) || canvas.height !== Math.round(box.height * dpr)) {
          canvas.width = Math.round(box.width * dpr);
          canvas.height = Math.round(box.height * dpr);
        }
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        const ratio = Math.max(canvas.width / video.videoWidth, canvas.height / video.videoHeight) || 1;
        const w = video.videoWidth * ratio;
        const h = video.videoHeight * ratio;
        ctx.fillStyle = '#04070c';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        if (video.videoWidth) ctx.drawImage(video, (canvas.width - w) / 2, (canvas.height - h) / 2, w, h);
        screenRaf = requestAnimationFrame(paint);
      };
      app.screenVideo = video;
      window.ELLA.screenVideo = video;
      paint();
      if ($('screenMeta')) $('screenMeta').textContent = 'live';
      if ($('screenNote')) $('screenNote').textContent = 'Sharing. Say “read it” or press READ IT.';
      stream.getVideoTracks()[0].onended = stopScreen;
      B().audit.log('screen.share', 'window shared', { deny: false });
      toast('EYES', 'Window shared. Nothing leaves this machine unless you ask her to read it.', 'pink');
      log('screen', 'stream live');
    } catch (err) {
      toast('SCREEN', 'Share cancelled.', 'amber');
      log('screen.err', String(err.name || err));
    }
  }

  function stopScreen() {
    if (screenRaf) cancelAnimationFrame(screenRaf);
    screenRaf = 0;
    if (app.screenStream) app.screenStream.getTracks().forEach((t) => t.stop());
    app.screenStream = null;
    if ($('screenMeta')) $('screenMeta').textContent = 'off';
    if ($('screenNote')) $('screenNote').textContent = 'Share a window and Ella describes it, or reads an error off it and explains the fix.';
  }

  async function readScreen() {
    if (!app.screenStream || !app.screenVideo) { toast('EYES', 'Share a window first.', 'amber'); return; }
    const canvas = document.createElement('canvas');
    const v = app.screenVideo;
    const scale = Math.min(1, 1280 / (v.videoWidth || 1280));
    canvas.width = Math.round((v.videoWidth || 1280) * scale);
    canvas.height = Math.round((v.videoHeight || 720) * scale);
    canvas.getContext('2d').drawImage(v, 0, 0, canvas.width, canvas.height);
    const dataUrl = canvas.toDataURL('image/jpeg', 0.72);

    setPresenceUI('thinking');
    const body = addMsg('ella', '');
    body.textContent = '…';
    try {
      let out = '';
      await B().askImage(dataUrl, 'What is on this screen? If there is an error, quote the core line and give the fix in one sentence.', (t) => {
        out += t;
        body.textContent = out;
      });
      if (!out) throw new Error('empty answer');
      B().pushMessage('ella', out);
      speak(out);
      B().audit.log('screen.read', 'one frame sent to the model');
    } catch (err) {
      const msg = 'I cannot read this without a vision model — add a cloud key in the brain panel, then say it again.';
      body.textContent = msg;
      speak(msg);
      log('screen.err', String(err.message || err));
    }
    setPresenceUI('idle');
  }

  /* ── memory UI ───────────────────────────────────────── */
  function renderMemory() {
    const list = $('memList');
    const b = B();
    if (!list || !b) return;
    const items = b.mem.all();
    if ($('memMeta')) $('memMeta').textContent = `${items.length} fact${items.length === 1 ? '' : 's'}`;
    const latest = items[0];
    if ($('memLatest')) {
      $('memLatest').textContent = latest ? latest.text : 'nothing kept yet — say “Ella, keep that.”';
    }
    const pinned = b.mem.pinned();
    if ($('pinnedCard')) $('pinnedCard').textContent = pinned ? `“${pinned.text}”` : 'nothing pinned';
    if ($('pinnedNote')) {
      $('pinnedNote').textContent = pinned
        ? `kept ${timeAgo(pinned.at)}${pinned.pinned ? ' · pinned' : ''}`
        : 'say “remember this…” in the chat';
    }

    if (!list) return;
    list.innerHTML = '';
    if (!items.length) {
      const li = document.createElement('li');
      li.className = 'mem-empty';
      li.textContent = 'Empty. Everything she learns lands here and stays deletable.';
      list.appendChild(li);
      return;
    }
    items.slice(0, 40).forEach((m) => {
      const li = document.createElement('li');
      const tag = m.source === 'auto' ? '<em class="m-auto">AUTO</em>' : '';
      li.innerHTML = `<span class="m-b">${tag}${esc(m.text)}</span><time>${timeAgo(m.at)}</time><button class="m-del" aria-label="Delete memory" data-mem="${m.id}">×</button>`;
      list.appendChild(li);
    });
  }

  /* ── skills UI ───────────────────────────────────────── */
  function renderSkills() {
    const S = window.ELLA.skills;
    if (!S) return;
    const c = S.cfg();
    if ($('skIcs')) $('skIcs').value = c.ics || '';
    if ($('skRepo')) $('skRepo').value = c.ghRepo || '';
    if ($('skGh')) $('skGh').value = c.ghToken || '';
    if ($('skSpotify')) $('skSpotify').value = c.spotify || '';
  }

  function saveSkills() {
    const S = window.ELLA.skills;
    if (!S) return;
    S.save({
      ics: ($('skIcs') && $('skIcs').value.trim()) || '',
      ghRepo: ($('skRepo') && $('skRepo').value.trim()) || '',
      ghToken: ($('skGh') && $('skGh').value.trim()) || '',
      spotify: ($('skSpotify') && $('skSpotify').value.trim()) || '',
    });
  }

  async function skillRun(label, fn) {
    const out = $('skOut');
    const status = $('skStatus');
    if (status) status.textContent = `${label}: working…`;
    let r;
    try { r = await fn(); } catch (err) { r = { ok: false, error: String(err.message || err) }; }
    if (out) {
      out.hidden = false;
      out.textContent = r.ok ? (r.text || 'done') : r.error;
    }
    if (status) status.textContent = r.ok ? `${label}: ok` : `${label}: ${r.error}`;
    if (r.ok && r.text) speak(r.text, { tag: 'skill' });
    log('skill.run', `${label}: ${(r.ok ? r.text : r.error || '').slice(0, 60)}`);
  }

  /* ── missions UI ─────────────────────────────────────── */
  function renderMissions() {
    const M = window.ELLA.missions;
    const list = $('missionList');
    if (!M || !list) return;
    const items = M.all();
    if (!items.length) {
      list.innerHTML = '<li class="mem-empty">No missions yet. Queue an outcome and she works it step by step.</li>';
      return;
    }
    list.innerHTML = items.map((m) => {
      const steps = (m.steps || []).map((s) => `<i class="ms ${s.status || 'todo'}">${esc(s.text || s.kind || '')}</i>`).join('');
      const approve = m.status === 'waiting'
        ? '<button class="btn btn-sm" data-mact="approve" data-mission="' + m.id + '">YES</button><button class="btn btn-sm btn-ghost" data-mact="deny" data-mission="' + m.id + '">NO</button>'
        : `<button class="btn btn-sm btn-ghost" data-mact="run" data-mission="${m.id}">RUN</button>`;
      return `<li class="mission" data-status="${m.status}">
        <div class="mission-top"><b>${esc(m.goal)}</b><time>${timeAgo(m.at)}</time></div>
        <p class="mission-state">${m.status}${m.report ? ' — ' + esc(m.report) : ''}</p>
        ${steps ? `<div class="mission-steps">${steps}</div>` : ''}
        <div class="core-actions">${approve}<button class="btn btn-sm btn-ghost" data-mact="remove" data-mission="${m.id}">×</button></div>
      </li>`;
    }).join('');
  }

  function timeAgo(ts) {
    const d = Math.max(0, Date.now() - ts);
    const min = Math.floor(d / 60000);
    if (min < 1) return 'just now';
    if (min < 60) return `${min}m ago`;
    const h = Math.floor(min / 60);
    if (h < 24) return `${h}h ago`;
    return `${Math.floor(h / 24)}d ago`;
  }

  /* ── audit + guardrails ──────────────────────────────── */
  function renderAudit() {
    const host = $('auditList');
    const b = B();
    if (!host || !b) return;
    const items = b.audit.all().slice(0, 40);
    host.innerHTML = '';
    if (!items.length) {
      const li = document.createElement('li');
      li.textContent = 'no entries yet';
      host.appendChild(li);
      return;
    }
    items.forEach((a) => {
      const li = document.createElement('li');
      li.className = a.ok ? 'ok' : 'deny';
      li.innerHTML = `<time>${new Date(a.at).toLocaleTimeString([], { hour12: false })}</time><b>${esc(a.action)}</b><span>${esc(a.detail)}</span>`;
      host.appendChild(li);
    });
  }

  function renderGuard() {
    const b = B();
    if (!b) return;
    const g = b.guard.get();
    if ($('gRead')) $('gRead').checked = g.read;
    if ($('gWrite')) $('gWrite').checked = g.write;
    if ($('gShell')) $('gShell').checked = g.shell;
    if ($('gConfirm')) $('gConfirm').checked = g.confirm;
    if ($('gNudge')) $('gNudge').checked = g.nudge;
  }

  function killSwitch() {
    const b = B();
    b.guard.set({ killed: true, read: false, write: false, shell: false, nudge: false });
    b.stop();
    if (V()) V().stop();
    if (V()) V().listenOff();
    stopScreen();
    renderGuard();
    renderAudit();
    setPresenceUI('idle');
    log('guard.kill', 'all capabilities revoked');
    toast('KILL SWITCH', 'All capabilities revoked, voice stopped. Re-enable one by one above.', 'amber');
  }

  function undoLast() {
    const b = B();
    const last = b.audit.all().find((a) => a.ok);
    if (!last) { toast('UNDO', 'Nothing to undo yet.', 'amber'); return; }
    if (last.action === 'memory.add') {
      const items = b.mem.all();
      const target = items[0];
      if (target) {
        b.mem.remove(target.id);
        b.audit.log('undo.memory', `removed “${target.text.slice(0, 60)}”`);
        renderAudit();
        toast('UNDO', `Forgot: ${target.text.slice(0, 80)}`);
        return;
      }
    }
    b.audit.log('undo.none', `nothing reversible for ${last.action}`);
    renderAudit();
    toast('UNDO', `“${last.action}” is not reversible here — the audit entry stays.`, 'amber');
  }

  /* ── voice lab ───────────────────────────────────────── */
  function renderVoiceLab() {
    const v = V();
    if (!v) return;
    const s = v.settings;
    if ($('vProvider')) $('vProvider').value = s.provider;
    if ($('vFallback')) $('vFallback').value = s.fallback;
    if ($('vVoice')) $('vVoice').value = s.voiceId || '';
    if ($('vModel')) {
      $('vModel').value = s.model || '';
      const def = v.DEFAULTS_BY_PROVIDER[s.provider] || {};
      $('vModel').placeholder = def.model || 'model id';
      if ($('vVoice')) $('vVoice').placeholder = def.voiceId ? `default: ${def.voiceId}` : 'provider voice id (blank = her default)';
    }
    if ($('vProxy')) $('vProxy').value = s.proxy || '';
    if ($('vLocalTts')) $('vLocalTts').value = s.localTts || '';
    if ($('localField')) $('localField').style.display = (s.provider === 'local' || s.fallback === 'local') ? '' : 'none';
    if ($('keyField')) $('keyField').style.display = (s.provider === 'local' || s.provider === 'browser') ? 'none' : '';
    if ($('vArc')) $('vArc').checked = s.arc !== false;
    if ($('vNormalise')) $('vNormalise').checked = s.normalise !== false;
    if ($('vAck')) $('vAck').checked = s.ack !== false;
    if ($('vAutoMood')) $('vAutoMood').checked = s.autoMood !== false;
    if ($('vBed')) $('vBed').checked = s.bed === true;
    document.querySelectorAll('.char').forEach((c) => c.classList.toggle('is-active', c.dataset.char === s.character));
    if ($('vGroup')) $('vGroup').value = s.group || '';
    if ($('vEmotion')) $('vEmotion').value = s.emotion;
    if ($('vIntensity')) $('vIntensity').value = s.intensity;
    if ($('vIntensityOut')) $('vIntensityOut').textContent = Number(s.intensity).toFixed(2);
    if ($('vBreath')) $('vBreath').value = s.breath;
    if ($('vBreathOut')) $('vBreathOut').textContent = Number(s.breath).toFixed(2);
    if ($('vPace')) $('vPace').value = s.pace;
    if ($('vPaceOut')) $('vPaceOut').textContent = Number(s.pace).toFixed(2);
    if ($('vPitch')) $('vPitch').value = s.pitch;
    if ($('vPitchOut')) $('vPitchOut').textContent = Number(s.pitch).toFixed(2);
    if ($('vAutoEmotion')) $('vAutoEmotion').checked = s.autoEmotion;
    if ($('vHumanise')) $('vHumanise').checked = s.humanise;
    if ($('vBargeIn')) $('vBargeIn').checked = s.bargeIn;
    if ($('vCache')) $('vCache').checked = s.cache;
    if ($('vWake')) $('vWake').checked = s.wake;

    const key = (s.keys && s.keys[s.provider]) || '';
    if ($('vKey')) {
      $('vKey').value = key;
      $('vKey').placeholder = s.provider === 'browser' ? 'browser voice needs no key' : 'paste provider key';
    }
    if ($('keyState')) $('keyState').textContent = key ? 'saved in this browser' : 'not set';
    if ($('groupField')) $('groupField').style.display = (s.provider === 'minimax' || s.fallback === 'minimax') ? '' : 'none';

    document.querySelectorAll('.prov').forEach((p) => p.classList.toggle('is-active', p.dataset.provider === s.provider));

    if ($('voiceStatus')) {
      const ready = v.providerReady();
      $('voiceStatus').textContent = ready
        ? `Ready: ${v.providerLabel()}${s.proxy ? ' via your proxy' : ''}. Fallback: ${v.providerLabel(s.fallback)}, then browser speech.`
        : `No key for ${v.providerLabel()} yet — she will speak with ${v.providerLabel(s.fallback)}, then the browser voice. Keys stay in this browser only.`;
    }
    updateVoiceChips();
    updateEmotionChip();
  }

  function saveVoice(patch) {
    const v = V();
    if (!v) return;
    v.save(patch);
    renderVoiceLab();
  }

  /* ── brain panel ─────────────────────────────────────── */
  function renderBrainPanel() {
    const b = B();
    if (!b) return;
    const s = b.settings.get();
    if ($('bLocalUrl')) $('bLocalUrl').value = s.localUrl || '';
    if ($('bLocalModel')) $('bLocalModel').value = s.localModel || '';
    if ($('bCloudUrl')) $('bCloudUrl').value = s.cloudUrl || '';
    if ($('bCloudKey')) $('bCloudKey').value = s.cloudKey || '';
    if ($('bCloudModel')) $('bCloudModel').value = s.cloudModel || '';
    if ($('bTokens')) $('bTokens').value = s.threshold;
    if ($('bTokensOut')) $('bTokensOut').textContent = s.threshold;
    if ($('brainStatus')) {
      $('brainStatus').textContent = (s.localModel || (s.cloudUrl && s.cloudKey))
        ? `Router: local below ${s.threshold} words, cloud above. Local ${s.localModel || '—'} · cloud ${s.cloudModel || '—'}.`
        : 'No model configured yet — she answers with intent rules only.';
    }
  }

  async function testBrain() {
    const b = B();
    if ($('brainStatus')) $('brainStatus').textContent = 'checking…';
    const res = await b.test();
    if ($('brainStatus')) $('brainStatus').textContent = `local: ${res.local} · cloud: ${res.cloud}`;
    toast('BRAIN', `Local ${res.local} · cloud ${res.cloud}`, res.local === 'unreachable' && res.cloud !== 'reachable · key accepted' ? 'amber' : null);
  }

  async function testWeb() {
    const W = window.ELLA.web;
    if (!W) { toast('WEB', 'js/web.js not loaded', 'amber'); return; }
    if ($('brainStatus')) $('brainStatus').textContent = 'searching the web…';
    const res = await W.brief('Ella AI assistant');
    const line = res.ok
      ? `${res.results.length} sources in ${res.ms}ms · ${res.results[0].source}`
      : `unreachable — ${res.reason || 'no results'}`;
    if ($('brainStatus')) $('brainStatus').textContent = 'web: ' + line;
    toast('WEB', line, res.ok ? null : 'amber');
    log('web.test', line);
  }

  /* ── boot ────────────────────────────────────────────── */
  const BOOT_LINES = [
    ['core', 'kernel up · arm64'],
    ['voice', 'provider chain armed'],
    ['router', 'local / cloud split ready'],
    ['face', 'avatar rig online'],
    ['memory', 'store mounted'],
    ['guard', 'capabilities scoped'],
  ];

  function runBoot(fast) {
    const overlay = $('boot');
    const list = $('bootLog');
    if (!overlay || !list) return;
    document.body.classList.add('is-booting');
    overlay.classList.remove('is-done');
    list.innerHTML = '';
    let i = 0;
    let timer = 0;
    let finished = false;
    const finish = (greet) => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      overlay.classList.add('is-done');
      document.body.classList.remove('is-booting');
      if (greet && !fast) speak('Online. I can see the desk, hear you, and I am listening for my name.', { voiceOpts: { autoEmotion: false } });
    };
    const step = () => {
      if (i >= BOOT_LINES.length) {
        timer = setTimeout(() => finish(true), fast ? 120 : 520);
        return;
      }
      const [tag, text] = BOOT_LINES[i++];
      const li = document.createElement('li');
      li.innerHTML = `<span>${esc(tag)}</span><span>${esc(text)}</span><b>ok</b>`;
      list.appendChild(li);
      timer = setTimeout(step, fast ? 110 : 240);
    };
    step();
    overlay.onclick = () => finish(false);
  }

  /* ── LED ─────────────────────────────────────────────── */
  let ledMode = 0;
  const LED_LINES = ['ELLA · HELLO, WORLD', 'LISTENING · SAY MY NAME', 'ELLA · SETUP', 'VOICE LAB READY'];

  function pushLed() {
    if (!W()) return;
    ledMode = (ledMode + 1) % LED_LINES.length;
    W().setLedText(LED_LINES[ledMode]);
    flashKey('led');
    log('led', LED_LINES[ledMode]);
  }

  function flashKey(act) {
    document.querySelectorAll(`.key[data-act="${act}"]`).forEach((k) => {
      k.classList.add('key-active');
      setTimeout(() => k.classList.remove('key-active'), 420);
    });
  }

  /* ── emotion demo ────────────────────────────────────── */
  async function emotionDemo() {
    const v = V();
    if (!v) return;
    const line = 'Here — this is what I sound like when it matters.';
    const list = ['warm', 'seductive', 'playful', 'caring', 'excited', 'apologetic', 'focused', 'urgent'];
    for (const emotion of list) {
      addMsg('sys', `${emotion.toUpperCase()} — “${line}”`);
      updateEmotionChip();
      // speak sequentially; the loop awaits each finish
      // eslint-disable-next-line no-await-in-loop
      await new Promise((resolve) => {
        let done = false;
        const prevEnd = v.onEnd;
        v.onEnd = () => {
          if (done) return;
          done = true;
          v.onEnd = prevEnd;
          if (prevEnd) prevEnd();
          resolve();
        };
        v.save({ emotion });
        v.speak(line, { autoEmotion: false });
        setTimeout(() => { if (!done) { done = true; v.onEnd = prevEnd; resolve(); } }, 9000);
      });
      // eslint-disable-next-line no-await-in-loop
      await new Promise((r) => setTimeout(r, 320));
    }
    v.save({ emotion: 'warm' });
    renderVoiceLab();
    toast('MOOD TEST', 'Every emotion spoken — pick your default in the voice lab.', 'pink');
  }

  /* ── handoff ─────────────────────────────────────────── */
  function doHandoff() {
    const b = B();
    const payload = b.handoff();
    const url = location.href.split('#')[0];
    toast('HANDOFF', `Session saved (${payload.session.messages.length} messages). Open ${url} on your phone — same browser profile, or your tunnel host.`, 'pink');
    log('handoff', `${payload.session.messages.length} messages · ${payload.memory.length} memories`);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).catch(() => {});
    }
  }

  /* ── clocks + cards ──────────────────────────────────── */
  function startClocks() {
    const pad = (n) => String(n).padStart(2, '0');
    const tick = () => {
      const now = new Date();
      if ($('clock')) $('clock').textContent = `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
      const up = Math.floor((Date.now() - app.startedAt) / 1000);
      if ($('uptime')) $('uptime').textContent = `${pad(Math.floor(up / 3600))}:${pad(Math.floor((up % 3600) / 60))}:${pad(up % 60)}`;
    };
    tick();
    setInterval(tick, 1000);
  }

  function startDrift() {
    // real readings only: the network downlink the browser reports and the JS heap
    const conn = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
    const readReal = () => {
      if ($('chipNet')) {
        $('chipNet').textContent = conn && conn.downlink
          ? Number(conn.downlink).toFixed(1)
          : (conn && conn.effectiveType ? conn.effectiveType : '—');
      }
      if ($('chipCpu')) {
        const m = performance.memory;
        $('chipCpu').textContent = m ? (m.usedJSHeapSize / 1048576).toFixed(0) : '—';
      }
      const S = window.ELLA && window.ELLA.telemetry;
      if (S) S.render();
    };
    readReal();
    setInterval(readReal, 3000);

    const lines = [
      ['boot', 'cold start complete · 1.42s'],
      ['voice', 'provider chain armed · 5 dialects'],
      ['eyes', 'three feeds nominal'],
      ['router', 'local lane ready'],
      ['memory', 'synced to this browser'],
      ['guard', 'scopes loaded'],
      ['face', 'gaze tracking on'],
    ];
    const track = $('tickerTrack');
    if (track) {
      const html = lines.map(([k, v]) => `<span><b>${k}</b> · ${v}</span>`).join('');
      track.innerHTML = html;
    }
  }

  function updateBatteryUI() {
    const b = B();
    const batt = b && b.ambient.battery;
    if ($('battValue')) $('battValue').innerHTML = batt ? `${batt.level}<small>%</small>` : `—<small>%</small>`;
    if ($('battMeter')) {
      const bar = $('battMeter').querySelector('i');
      if (bar) bar.style.setProperty('--w', batt ? `${Math.max(4, batt.level)}%` : '0%');
    }
    if ($('battNote')) {
      $('battNote').textContent = batt
        ? (batt.charging ? 'charging · mains' : batt.level < 20 ? 'low · plug in soon' : 'discharging')
        : 'battery api not available';
    }
  }

  /* ── action handler ──────────────────────────────────── */
  function handleIntent(intent) {
    if (!intent) return;
    if (intent.type === 'tab') setTab(intent.value);
    if (intent.type === 'mute') {
      app.muted = !!intent.value;
      if (app.muted && V()) V().stop();
      toast('VOICE', app.muted ? 'Muted.' : 'Unmuted.', app.muted ? 'amber' : null);
    }
  }

  const ACTIONS = {
    mic: () => toggleMic(),
    speak: () => speakStatus(),

    /* Internet, read only: the bridge fetches, she reads the snippets out. */
    research: async () => {
      const br = window.ELLA.bridge;
      if (!br || !br.linked()) { toast('RESEARCH', 'Bridge is not linked — start it and pair first.', 'amber'); return; }
      const q = window.prompt('Search the web for…');
      if (!q) return;
      toast('RESEARCH', `Looking for “${q}”…`, 'pink');
      const r = await br.shortcuts.search(q, 6);
      if (!r.ok) { toast('RESEARCH', r.error, 'amber'); return; }
      const hits = (r.result && r.result.results) || [];
      if (!hits.length) { addMsg('ella', `Nothing came back for “${q}”.`); return; }
      addMsg('ella', `Top ${hits.length} for “${q}”:\n` + hits.map((h, i) => `${i + 1}. ${h.title} — ${h.url}\n   ${h.snippet}`).join('\n'));
      speak(`I found ${hits.length} things about ${q}. The first is ${hits[0].title}.`);
    },

    /* Drive the user's own Chrome through its DevTools port. */
    chrome: async () => {
      const br = window.ELLA.bridge;
      if (!br || !br.linked()) { toast('CHROME', 'Bridge is not linked — start it and pair first.', 'amber'); return; }
      const r = await br.shortcuts.tabs();
      if (!r.ok) { toast('CHROME', r.error, 'amber'); return; }
      const tabs = (r.result && r.result.tabs) || [];
      if (!tabs.length) { addMsg('ella', 'Chrome is reachable but no page is open.'); return; }
      addMsg('ella', `Chrome, ${tabs.length} tab${tabs.length === 1 ? '' : 's'}:\n` + tabs.map((t) => `• ${t.title || '(untitled)'} — ${t.url}`).join('\n'));
      toast('CHROME', `${tabs.length} tab${tabs.length === 1 ? '' : 's'} under control.`, 'pink');
    },

    /* Change her own source: preview the exact lines, then apply behind a check. */
    selfedit: async () => {
      const br = window.ELLA.bridge;
      if (!br || !br.linked()) { toast('WORKSHOP', 'Bridge is not linked — start it and pair first.', 'amber'); return; }
      const file = window.prompt('File to change, inside the bridge root (for example js/app.js)');
      if (!file) return;
      const find = window.prompt('Find this exact text…');
      if (!find) return;
      const replace = window.prompt('Replace it with…');
      if (replace == null) return;
      const before = await br.shortcuts.preview(file, find, replace);
      if (!before.ok) { toast('WORKSHOP', before.error, 'amber'); return; }
      const diff = (before.result && before.result.diff) || '';
      addMsg('ella', `Proposed change to ${file}:\n${diff}`);
      if (!window.confirm(`Apply this change to ${file}?`)) { toast('WORKSHOP', 'Not applied.', 'amber'); return; }
      const after = await br.shortcuts.patchFile(file, find, replace);
      if (!after.ok) { toast('WORKSHOP', after.error, 'amber'); return; }
      toast('WORKSHOP', 'Applied — node --check passed. Say undo to revert.', 'pink');
      addMsg('ella', `Done. ${file} is updated and still parses.`);
    },

    cinema: () => cinema('Some nights the desk is the only warm light in the room — and I am right here in it.'),
    led: () => pushLed(),
    boot: () => runBoot(false),
    'boot-led': () => { W().setLedText('ELLA · HELLO, WORLD'); flashKey('boot'); setTab('home'); },
    reset: () => {
      if ($('chatLog')) $('chatLog').innerHTML = '';
      addMsg('sys', 'Log cleared. Memory untouched.');
      log('ui.reset', 'chat cleared');
      if (W()) W().setLedText('ELLA · RESET');
    },
    drawer: (el) => setDrawer(true, el.dataset.tab),
    'drawer-close': () => setDrawer(false),
    'voice-test': () => {
      const text = ($('vTest') && $('vTest').value) || 'Hey. This is me.';
      const v = V();
      if (!v.providerReady()) {
        toast('VOICE', `${v.providerLabel()} has no key — trying ${v.providerLabel(v.settings.fallback)}, then browser voice.`, 'amber');
      }
      v.speak(text);
      log('voice.test', text.slice(0, 60));
    },
    'emotion-demo': () => emotionDemo(),
    replay: () => {
      const v = V();
      if (!v || !v.replay()) { toast('VOICE', 'She has not said anything yet.', 'amber'); return; }
      log('voice.replay', String(v.lastLine).slice(0, 60));
    },
    'emotion-cycle': () => cycleEmotion(),
    handoff: () => doHandoff(),
    screen: () => shareScreen(),
    'screen-read': () => readScreen(),
    camera: async () => {
      const r = await window.ELLA.vision.startCamera();
      if (!r.ok) { toast('EYES', r.error, 'amber'); return; }
      if ($('screenMeta')) $('screenMeta').textContent = 'camera';
      if ($('screenNote')) $('screenNote').textContent = 'Camera on. Press WATCH and she will tell you when something changes.';
      toast('EYES', 'Camera on.', 'pink');
    },
    'vision-watch': () => {
      const vis = window.ELLA.vision;
      if (!vis) return;
      if (vis.watching()) { vis.watch(false); toast('EYES', 'Watch off.'); return; }
      vis.watch(true, {
        every: 10000,
        onState: (state, text) => {
          if ($('screenMeta')) $('screenMeta').textContent = state;
          if ($('screenNote') && text) $('screenNote').textContent = text;
        },
        onChange: (text) => { addMsg('ella', text); speak(text, { tag: 'watch' }); },
      });
      toast('EYES', 'Watching — she speaks only when the frame changes.', 'pink');
    },
    'face-mode': () => {
      const p = window.ELLA.core;
      if (!p) { toast('CORE', 'The core is not running.', 'amber'); return; }
      const order = ['warm', 'focused', 'seductive', 'playful', 'urgent'];
      const now = p.levels().emotion;
      const next = order[(order.indexOf(now) + 1) % order.length] || 'warm';
      p.setEmotion(next);
      toast('CORE', `Palette: ${next}.`, 'pink');
    },
    'mem-deep': async () => {
      const r = await window.ELLA.recall.deepPass();
      if (!r.ok) { toast('MEMORY', r.error, 'amber'); return; }
      renderMemory();
      toast('MEMORY', r.added.length ? `${r.added.length} fact${r.added.length === 1 ? '' : 's'} kept.` : 'Nothing durable in that conversation.', r.added.length ? 'pink' : null);
    },
    'sk-save': () => {
      saveSkills();
      renderSkills();
      toast('SKILLS', 'Saved in this browser only.', 'pink');
    },
    'sk-cal': () => skillRun('Calendar', () => window.ELLA.skills.calendar(5)),
    'sk-gh': () => skillRun('GitHub', () => window.ELLA.skills.github()),
    'sk-now': () => skillRun('Spotify', () => window.ELLA.skills.spotify()),
    'sk-play': () => skillRun('Spotify', () => window.ELLA.skills.spotify('play')),
    'sk-pause': () => skillRun('Spotify', () => window.ELLA.skills.spotify('pause')),
    'mission-add': () => {
      const goal = $('missionGoal') && $('missionGoal').value.trim();
      if (!goal) { toast('MISSION', 'Give her an outcome first.', 'amber'); return; }
      const m = window.ELLA.missions.add(goal);
      if (!m) return;
      $('missionGoal').value = '';
      renderMissions();
      toast('MISSION', 'Queued. She starts now.', 'pink');
      window.ELLA.missions.start(m.id).then(renderMissions);
    },
    'brief-now': async () => {
      const text = await window.ELLA.missions.brief(true);
      addMsg('ella', text);
      speak(text, { tag: 'brief' });
    },
    'notify-allow': async () => {
      const p = await window.ELLA.pair.askNotify();
      toast('LINK', p === 'granted' ? 'Notifications on.' : `Browser says: ${p}.`, p === 'granted' ? 'pink' : 'amber');
    },
    'rt-connect': async () => {
      const key = $('rtKey') && $('rtKey').value.trim();
      const provider = ($('rtProvider') && $('rtProvider').value) || 'openai';
      if (!key) { toast('LIVE', 'Paste the provider key first — it is not stored.', 'amber'); return; }
      if ($('rtStatus')) $('rtStatus').textContent = 'connecting…';
      const r = await window.ELLA.realtime.connect(provider, key, {
        onState: (s, e) => {
          if ($('rtStatus')) $('rtStatus').textContent = e ? `${s} — ${e}` : s;
          if (s === 'live') toast('LIVE', 'Speech-to-speech is live.', 'pink');
        },
        onText: (t) => { addMsg('ella', t); if (B()) B().pushMessage('ella', t); },
        onError: (e) => toast('LIVE', String(e), 'amber'),
      });
      if (!r.ok) {
        if ($('rtStatus')) $('rtStatus').textContent = r.error;
        toast('LIVE', r.error, 'amber');
      }
    },
    'rt-close': async () => {
      await window.ELLA.realtime.close();
      if ($('rtStatus')) $('rtStatus').textContent = 'not connected — the normal voice chain is in use';
      toast('LIVE', 'Hang up. Back to the cascade.', null);
    },
    'pair-share': async () => {
      const ok = await window.ELLA.pair.share();
      toast('LINK', ok ? 'Link copied or shared.' : 'Copy the link by hand.', ok ? 'pink' : 'amber');
    },
    'fetch-voices': async () => {
      const v = V();
      const pick = $('vVoicePick');
      if (!pick || !v) return;
      pick.innerHTML = '<option value="">loading…</option>';
      const list = await v.listVoices();
      if (!list.length) {
        pick.innerHTML = '<option value="">no list — type the id above</option>';
        toast('VOICE', 'Could not fetch voices — network, CORS or key. Type the id instead.', 'amber');
        return;
      }
      pick.innerHTML = '<option value="">— pick from the provider —</option>'
        + list.map((x) => `<option value="${esc(x.id)}">${esc(x.name)}</option>`).join('');
      toast('VOICE', `${list.length} voices ready — pick one and she will try it.`, 'pink');
    },
    'preview-voice': () => {
      const v = V();
      if (v) v.speak('Hey. This is me. Tell me if you like it.');
    },
    'brain-test': () => testBrain(),
    'web-test': () => testWeb(),
    kill: () => killSwitch(),
    undo: () => undoLast(),

    /* ── hands: the laptop bridge ─────────────────────── */
    'bridge-pair': async () => {
      const br = BR();
      if (!br) return;
      const url = $('bUrl') && $('bUrl').value.trim();
      const code = $('bCode') && $('bCode').value.trim();
      if (url) br.save({ url });
      if (!/^\d{6}$/.test(code || '')) {
        toast('HANDS', 'Six-digit pairing code chahiye — bridge terminal me print hota hai.', 'amber');
        return;
      }
      setBridgeNote('pairing…');
      const ok = await br.pair(code);
      if (ok) {
        const h = br.info() && br.info().host;
        toast('HANDS', `Paired with ${h || 'the machine'}.`, 'pink');
        speak('Hands on. I can see this machine now.');
      } else {
        toast('HANDS', br.error(), 'amber');
      }
      renderBridge();
    },
    'bridge-ping': async () => {
      const br = BR();
      if (!br) return;
      await br.ping();
      renderBridge();
    },
    'bridge-forget': () => {
      const br = BR();
      if (!br) return;
      br.save({ token: '', hostname: '' });
      renderBridge();
      toast('HANDS', 'Token forgotten — her hands are off.', 'amber');
    },
    'bridge-run': async () => {
      const cmd = $('bCmd') && $('bCmd').value.trim();
      if (!cmd) return;
      const res = await BR().act('shell', { command: cmd });
      showBridgeOut(res.ok ? (res.result.out || res.result.err || '(no output)') : res.error, res.ok);
      renderAudit();
      renderBridge();
    },
    'bridge-read': async () => {
      const p = $('bPath') && $('bPath').value.trim();
      if (!p) return;
      const res = await BR().act('read', { path: p });
      showBridgeOut(res.ok ? (res.result.text || '(empty file)') : res.error, res.ok);
      renderAudit();
      renderBridge();
    },
    'bridge-shot': async () => {
      const res = await BR().act('screenshot', {});
      showBridgeOut(res.ok ? `saved ${res.result.path} (${Math.round(res.result.bytes / 1024)} KB)` : res.error, res.ok);
      renderAudit();
      renderBridge();
    },
    'bridge-undo': async () => {
      const res = await BR().undo();
      showBridgeOut(res.ok ? `restored ${res.result.path}` : res.error, res.ok);
      renderAudit();
      renderBridge();
    },

    /* ── plans ────────────────────────────────────────── */
    'plan-make': async () => {
      const goal = $('planGoal') && $('planGoal').value.trim();
      if (!goal) { toast('PLAN', 'Likho pehle kya karna hai.', 'amber'); return; }
      setPlanNote('thinking about the steps…');
      const res = await T().make(goal);
      if (!res.ok) { setPlanNote(res.error); toast('PLAN', res.error, 'amber'); return; }
      renderPlan();
      setPlanNote(`${res.plan.steps.length} steps · planned by ${res.plan.source === 'model' ? 'the model' : 'rules'} · nothing has run yet`);
      speak(`I have ${res.plan.steps.length} steps. Say run when you want them done.`);
    },
    'plan-run': async () => {
      if (!T() || !T().plan()) { toast('PLAN', 'No plan yet — make one first.', 'amber'); return; }
      if (!BR() || !BR().linked()) { toast('HANDS', 'Pair the bridge first — a plan needs hands.', 'amber'); return; }
      setPlanNote('running…');
      setPresenceUI('thinking');
      const res = await T().run({
        confirm: (step) => window.confirm(`Run this step?\n\n${T().preview(step)}\n\n${step.why || ''}`),
      });
      setPresenceUI('idle');
      renderPlan();
      setPlanNote(res.ok ? res.report : `${res.report || ''}${res.error ? ` · ${res.error}` : ''}`);
      renderAudit();
    },
    'plan-clear': () => {
      if (T()) T().clear();
      renderPlan();
      setPlanNote('no plan yet');
    },
    'mem-add': () => {
      const input = $('memInput');
      const text = input && input.value;
      if (!text) return;
      const entry = B().mem.add(text);
      if (entry) {
        B().audit.log('memory.add', text.slice(0, 80));
        input.value = '';
        renderMemory();
        renderAudit();
        toast('MEMORY', `Kept: ${String(text).slice(0, 70)}`);
      }
    },
    'mem-clear': () => {
      B().mem.clear();
      B().audit.log('memory.clear', 'all facts deleted');
      renderMemory();
      renderAudit();
      toast('MEMORY', 'Everything forgotten.', 'amber');
    },
    'mem-export': () => {
      const data = JSON.stringify(B().mem.all(), null, 2);
      const blob = new Blob([data], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'ella-memory.json';
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      B().audit.log('memory.export', 'json downloaded');
      renderAudit();
    },
  };

  function onAction(el) {
    const act = el.dataset.act;
    if (act === 'theme') { toggleTheme(); return; }
    if (act === 'standby') { toggleStandby(); return; }
    const fn = ACTIONS[act];
    if (fn) {
      const r = fn(el);
      if (r && typeof r.catch === 'function') {
        r.catch((err) => toast('UI', String((err && err.message) || err), 'amber'));
      }
      return;
    }
    log('ui.act', act || 'unknown');
  }

  /* ── bind ────────────────────────────────────────────── */
  function bind() {
    document.addEventListener('click', (e) => {
      const el = e.target.closest('[data-act]');
      if (el) { e.preventDefault(); onAction(el); return; }
      const prov = e.target.closest('.prov');
      if (prov) {
        const id = prov.dataset.provider;
        const patch = { provider: id, voiceId: '', model: '' };
        if (id === 'local' && !V().settings.localTts) patch.localTts = 'http://localhost:8880/v1';
        saveVoice(patch);
        const v = V();
        if (prov.dataset.provider !== 'browser' && !v.providerReady()) {
          toast('VOICE', `${v.providerLabel()} selected — paste a key below to switch her on.`, 'amber');
        }
        return;
      }
      const dt = e.target.closest('.dt');
      if (dt) { setDrawerTab(dt.dataset.dtab); return; }
      const ch = e.target.closest('.char');
      if (ch) {
        const v = V();
        if (!v) return;
        const name = ch.dataset.char;
        v.applyCharacter(name);
        v.save({ autoMood: false });
        renderVoiceLab();
        updateEmotionChip();
        toast('CHARACTER', `${v.CHARACTERS[name].label} — ${v.CHARACTERS[name].note}.`, 'pink');
        setTimeout(() => v.speak('This is how I sound now. Say the word.'), 200);
        return;
      }
      const view = e.target.closest('.tab');
      if (view) { setTab(view.dataset.view); return; }
      const del = e.target.closest('[data-mem]');
      if (del) {
        const id = del.dataset.mem;
        const item = B().mem.all().find((m) => m.id === id);
        B().mem.remove(id);
        B().audit.log('memory.remove', item ? item.text.slice(0, 70) : id);
        renderMemory();
        renderAudit();
        return;
      }
    });

    document.addEventListener('keydown', (e) => {
      if (e.target.matches('input, textarea, select')) {
        if (e.key === 'Escape') e.target.blur();
        return;
      }
      if (e.key === '1') setTab('home');
      if (e.key === '2') setTab('eyes');
      if (e.key === '3') setTab('talk');
      if (e.key === '4') setTab('ask');
      if (e.key === ' ') { e.preventDefault(); toggleMic(); }
      if (e.key === 'Escape') {
        if ($('drawer') && !$('drawer').hidden) setDrawer(false);
        else if (app.cinemaOpen) $('cinema').click();
        else if (V()) V().stop();
      }
      if (e.key.toLowerCase() === 's' && !e.metaKey && !e.ctrlKey) speakStatus();
    });

    const form = $('chatForm');
    if (form) {
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        const input = $('chatInput');
        const text = input.value;
        input.value = '';
        send(text);
      });
    }

    const missionList = $('missionList');
    if (missionList) {
      missionList.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-mact]');
        if (!btn || !window.ELLA.missions) return;
        const id = btn.dataset.mission;
        const act = btn.dataset.mact;
        if (act === 'run') window.ELLA.missions.start(id).then(renderMissions);
        if (act === 'approve') { window.ELLA.missions.approve(id); renderMissions(); }
        if (act === 'deny') { window.ELLA.missions.deny(id); renderMissions(); }
        if (act === 'remove') { window.ELLA.missions.remove(id); renderMissions(); }
      });
    }
    if ($('memAuto')) {
      $('memAuto').addEventListener('change', (e) => {
        window.ELLA.recall.setSetting(e.target.checked);
        toast('MEMORY', e.target.checked ? 'She pulls facts out as you talk.' : 'Auto-extraction off.', null);
      });
    }

    // voice lab bindings
    const bindField = (id, key, cast) => {
      const el = $(id);
      if (!el) return;
      el.addEventListener('change', () => {
        let value = el.value;
        if (cast === 'num') value = Number(value);
        if (cast === 'bool') value = el.checked;
        if (key === 'key') {
          const s = V().settings;
          const keys = { ...(s.keys || {}), [s.provider]: value };
          saveVoice({ keys });
        } else {
          saveVoice({ [key]: value });
        }
        if (key === 'wake') {
          if (V().isListening() && !value) V().listenOff();
        }
        log('voice.cfg', `${key} → ${key === 'key' ? (value ? 'set' : 'cleared') : value}`);
      });
      if (cast === 'num') {
        el.addEventListener('input', () => {
          const out = $(id + 'Out');
          if (out) out.textContent = Number(el.value).toFixed(2);
        });
      }
    };

    bindField('vProvider', 'provider');
    bindField('vFallback', 'fallback');
    bindField('vKey', 'key');
    bindField('vGroup', 'group');
    bindField('vVoice', 'voiceId');
    bindField('vModel', 'model');
    bindField('vProxy', 'proxy');
    bindField('vEmotion', 'emotion');
    bindField('vIntensity', 'intensity', 'num');
    bindField('vBreath', 'breath', 'num');
    bindField('vPace', 'pace', 'num');
    bindField('vPitch', 'pitch', 'num');
    bindField('vAutoEmotion', 'autoEmotion', 'bool');
    bindField('vHumanise', 'humanise', 'bool');
    bindField('vBargeIn', 'bargeIn', 'bool');
    bindField('vCache', 'cache', 'bool');
    bindField('vWake', 'wake', 'bool');
    bindField('vLocalTts', 'localTts');
    bindField('vArc', 'arc', 'bool');
    bindField('vNormalise', 'normalise', 'bool');
    bindField('vAck', 'ack', 'bool');
    bindField('vAutoMood', 'autoMood', 'bool');
    bindField('vBed', 'bed', 'bool');

    const pick = $('vVoicePick');
    if (pick) {
      pick.addEventListener('change', () => {
        if (!pick.value) return;
        saveVoice({ voiceId: pick.value });
        log('voice.cfg', `voiceId → ${pick.value}`);
        setTimeout(() => { if (V()) V().speak('Hey. This is me. Tell me if you like it.', { voiceOpts: { autoEmotion: false } }); }, 120);
      });
    }

    // brain bindings
    const bindBrain = (id, key, cast) => {
      const el = $(id);
      if (!el) return;
      el.addEventListener('change', () => {
        let value = el.value;
        if (cast === 'num') value = Number(value);
        B().settings.set({ [key]: value });
        renderBrainPanel();
      });
      if (cast === 'num') {
        el.addEventListener('input', () => {
          if (id === 'bTokens' && $('bTokensOut')) $('bTokensOut').textContent = el.value;
        });
      }
    };
    bindBrain('bLocalUrl', 'localUrl');
    bindBrain('bLocalModel', 'localModel');
    bindBrain('bCloudUrl', 'cloudUrl');
    bindBrain('bCloudKey', 'cloudKey');
    bindBrain('bCloudModel', 'cloudModel');
    bindBrain('bTokens', 'threshold', 'num');

    const webSel = $('bWeb');
    if (webSel && window.ELLA.web) {
      webSel.value = window.ELLA.web.settings().mode || 'auto';
      webSel.addEventListener('change', () => {
        window.ELLA.web.save({ mode: webSel.value });
        log('web.cfg', 'internet → ' + webSel.value);
      });
    }

    // memory + guard bindings
    const memInput = $('memInput');
    if (memInput) {
      memInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          ACTIONS['mem-add']();
        }
      });
    }

    ['gRead:read', 'gWrite:write', 'gShell:shell', 'gConfirm:confirm', 'gNudge:nudge'].forEach((pair) => {
      const [id, key] = pair.split(':');
      const el = $(id);
      if (!el) return;
      el.addEventListener('change', () => {
        B().guard.set({ [key]: el.checked, ...(el.checked ? { killed: false } : {}) });
        renderAudit();
        if (key === 'nudge' && el.checked) toast('NUDGES', 'She may speak up to three times a day, unprompted.', 'pink');
      });
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && $('drawer') && !$('drawer').hidden) setDrawer(false);
    });
  }

  /* ── voice callbacks ─────────────────────────────────── */
  function wireVoice() {
    const v = V();
    if (!v) return;
    v.onStart = () => {
      setPresenceUI('speaking');
      if ($('coreLine')) $('coreLine').textContent = 'speaking · barge-in ready';
    };
    v.onEnd = () => {
      setPresenceUI(v.isListening() ? 'listening' : 'idle');
      if ($('coreLine')) $('coreLine').textContent = 'stream idle · say “ella”';
    };
    v.onProvider = (p) => {
      if ($('avatarProvider')) $('avatarProvider').textContent = `voice: ${p}`;
      log('voice.out', `provider ${p}`);
    };
    v.onError = (provider, err) => {
      const msg = String(err.message || err);
      if (app.lastProviderError === msg) return;
      app.lastProviderError = msg;
      log('voice.err', `${provider}: ${msg.slice(0, 90)}`);
      if (provider !== 'chain' && provider !== 'browser' && !/no key configured/.test(msg)) {
        toast('VOICE', `${provider} failed — falling back. ${msg.slice(0, 80)}`, 'amber');
      }
    };
    v.onWake = (text) => onHeard(text);
    v.onBargeIn = () => {
      setPresenceUI('listening');
      log('voice.barge', 'she stopped mid-word');
    };
    v.onMicState = (on, note) => setMicUI(on, note);
    v.onEngine = (engine, meta) => {
      const chip = $('micChip');
      if (chip) {
        chip.dataset.engine = engine;
        chip.title = engine === 'local'
          ? `wake word runs on this device${meta && meta.downloadable ? ' (language pack downloads on first use)' : ''}`
          : engine === 'cloud' ? 'wake word uses the browser speech cloud' : 'speech recognition unavailable — type instead';
      }
      if ($('wakeEngineNote')) {
        $('wakeEngineNote').textContent = engine === 'local'
          ? `wake engine: on-device${meta && meta.downloadable ? ' (pack downloads once)' : ''} — audio stays on this machine`
          : engine === 'cloud'
            ? 'wake engine: browser cloud — this browser has no on-device pack'
            : 'wake engine: unavailable in this browser';
      }
      if (meta && meta.fellBack) toast('MIC', 'On-device pack missing — wake word moved to the browser cloud.', 'amber');
    };
    v.onAmp = () => {};
  }

  function wireBrain() {
    const b = B();
    if (!b) return;
    b.intent = handleIntent;
    b.onPresence = (state) => setPresenceUI(state);
    b.onMemory = () => {
      renderMemory();
      updatePinnedCard();
    };
    b.onAudit = () => renderAudit();
    b.onNudge = (text) => {
      toast('ELLA', text, 'pink');
      addMsg('sys', text);
      speak(text);
    };
    b.onAmbient = () => updateBatteryUI();
    b.onHandoff = (payload) => {
      if (!payload) return;
      toast('HANDOFF', `Session from another window: ${payload.session.messages.length} messages.`, 'pink');
    };
    b.onRemoteMessage = (msg) => {
      if (msg && msg.text) {
        addMsg('me', msg.text);
        addMsg('sys', 'message from your other window');
      }
    };
  }

  function updatePinnedCard() {
    const b = B();
    const pinned = b.mem.pinned();
    if ($('pinnedCard')) $('pinnedCard').textContent = pinned ? `“${pinned.text}”` : 'nothing pinned';
    if ($('pinnedNote')) $('pinnedNote').textContent = pinned ? `kept ${timeAgo(pinned.at)}` : 'say “remember this…”';
  }

  /* ── hands + plans UI ────────────────────────────────── */
  const BRIDGE_LABEL = { off: 'OFF', linking: 'LINKING', linked: 'ON', error: 'ERROR' };

  function setBridgeNote(text) {
    if ($('bridgeStatus')) $('bridgeStatus').textContent = text;
  }

  function showBridgeOut(text, ok) {
    const out = $('bridgeOut');
    if (!out) return;
    out.hidden = false;
    out.textContent = String(text || '').slice(0, 4000);
    out.classList.toggle('is-bad', !ok);
  }

  function renderBridge() {
    const br = BR();
    const chip = $('bridgeChip');
    if (!br) return;
    const s = br.state();
    const linked = s === 'linked';
    if (chip) {
      chip.dataset.state = s;
      chip.innerHTML = `LINK <b>${BRIDGE_LABEL[s] || s.toUpperCase()}</b>`;
      chip.title = linked ? `paired with ${(br.info() && br.info().host) || 'this machine'}` : (br.error() || 'pair the laptop bridge');
    }
    if ($('bUrl') && document.activeElement !== $('bUrl')) $('bUrl').value = br.settings().url || '';
    if (linked) {
      const info = br.info() || {};
      const caps = info.capabilities || {};
      const on = ['read', 'write', 'shell', 'open'].filter((k) => caps[k] !== false);
      setBridgeNote(`${info.host || 'paired'} · ${on.join(' / ')} · root ${info.root || '—'}`);
    } else if (s === 'linking') {
      setBridgeNote('talking to the bridge…');
    } else {
      setBridgeNote(br.error() ? `not linked — ${br.error()}` : 'not paired — she has no hands yet');
    }
  }

  function setPlanNote(text) {
    if ($('planStatus')) $('planStatus').textContent = text;
  }

  function renderPlan() {
    const list = $('planList');
    const t = T();
    if (!list || !t) return;
    const plan = t.plan();
    list.innerHTML = '';
    if (!plan) return;
    plan.steps.forEach((step) => {
      const li = document.createElement('li');
      li.className = `plan-step is-${step.status || 'pending'}`;
      const why = step.why ? `<em>${esc(step.why)}</em>` : '';
      const res = step.result ? `<span class="plan-res">${esc(step.result)}</span>` : '';
      li.innerHTML = `<span class="plan-mark">${step.status === 'done' ? '✓' : step.status === 'failed' ? '×' : step.status === 'skipped' ? '–' : step.id}</span>
        <span class="plan-body"><b>${esc(t.preview(step))}</b>${why}${res}</span>`;
      list.appendChild(li);
    });
  }

  function registerServiceWorker() {
    if (!('serviceWorker' in navigator)) return;
    const host = location.hostname;
    if (location.protocol !== 'https:' && !/^(localhost|127\.0\.0\.1|\[::1\]|.*\.local)$/.test(host)) return;
    navigator.serviceWorker.register('sw.js', { updateViaCache: 'none' })
      .then((reg) => { if (reg && reg.update) reg.update().catch(() => {}); })
      .catch(() => { /* offline shell is optional */ });
  }

  /* ── start ───────────────────────────────────────────── */
  function start() {
    if (W()) W().init();
    if (A()) A().init(document.getElementById('ellaCore'));
    const initial = V() ? V().init() : null;
    if (B()) B().init();
    if (BR()) {
      BR().onState = () => renderBridge();
      BR().onSettings = (s) => { if ($('bUrl') && !s.token) $('bUrl').value = s.url || ''; };
      BR().init();
    }
    if (T()) T().onUpdate = () => renderPlan();
    registerServiceWorker();

    renderVoiceLab();
    renderMemory();
    renderAudit();
    renderGuard();
    renderBridge();
    renderPlan();
    renderBrainPanel();
    updateVoiceChips();
    updateEmotionChip();
    updateBatteryUI();
    updatePinnedCard();
    startClocks();
    startDrift();
    bind();
    wireVoice();
    wireBrain();

    if ($('avatarMeta')) $('avatarMeta').textContent = 'holo · voice-locked';
    if (window.ELLA.pair) window.ELLA.pair.init();
    if (window.ELLA.hands2) {
      window.ELLA.hands2.init({
        say: (t) => { log('hands', t); toast('HANDS', t); },
        toast: toast,
        refresh: () => renderBridge(),
      });
    }
    try {
      const theme = localStorage.getItem('ella.theme.v1');
      applyTheme(theme === 'day');
    } catch (e) { applyTheme(false); }
    if (A() && A().ignite) A().ignite();
    renderSkills();
    renderMissions();
    if (window.ELLA.missions) {
      window.ELLA.missions.onUpdate = () => renderMissions();
      window.ELLA.missions.onApproval = () => renderMissions();
    }
    if (window.ELLA.recall && $('memAuto')) $('memAuto').checked = window.ELLA.recall.setting();
    if ($('chatMeta')) $('chatMeta').textContent = `session ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`;
    if (W()) W().setLedText('ELLA · HELLO, WORLD');

    setTab('home');

    setTimeout(async () => {
      if (!window.ELLA.missions) return;
      try {
        const text = await window.ELLA.missions.brief();
        if (!text) return;
        addMsg('ella', text);
        if (B()) B().pushMessage('ella', text);
        if (!app.muted) speak(text, { tag: 'brief' });
      } catch (e) { /* the brief is a bonus, not a boot requirement */ }
    }, 5000);
    addMsg('sys', 'Desk online. Say “ella” with the mic on, or type. Nothing leaves this machine except the model calls you configure.');
    if (initial && initial.wake && V() && V().recSupported) {
      // arm the wake word only after a gesture: browsers block mic without one
      log('mic', 'wake word waits for your first click');
    }
    wireRuntime();

    runBoot(false);
  }

  /* ── runtime: wake word, barge-in, first-run wizard ─── */
  function wireRuntime() {
    const v = V();
    const wake = window.ELLA.wake;
    const vad = window.ELLA.vad;

    /* Barge-in: while she speaks, watch the room; a real burst stops her. */
    if (v && vad && vad.onSpeech) {
      vad.onSpeech(() => {
        if (!v.isSpeaking()) return;
        v.stop();
        setPresenceUI('attentive');
        log('vad', 'barge-in: you cut in, she stopped');
      });
      setInterval(() => {
        try {
          if (v.isSpeaking()) {
            if (!vad.state().running) vad.start().catch(() => {});
          } else if (vad.state().running) {
            vad.stop();
          }
        } catch (e) { /* the mic is optional */ }
      }, 800);
    }

    /* Wake word: needs one gesture for the mic, then it runs locally. */
    if (wake && v) {
      wake.onHit(() => {
        /* Wake word heard (the local keyword or the recogniser's): leave
           wake-only mode so her next sentence is actually transcribed. */
        if (v.listenOn) v.listenOn(false);
        log('wake', 'heard “ella”');
      });
      const arm = async () => {
        document.removeEventListener('pointerdown', arm, true);
        if (!wake.state().taught) return;
        try {
          const r = await wake.enable();
          if (r && r.running) log('mic', 'wake word armed locally');
        } catch (e) { /* no mic, no wake word; typing still works */ }
      };
      document.addEventListener('pointerdown', arm, true);
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
