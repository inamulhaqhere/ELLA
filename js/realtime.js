/* ELLA · realtime — speech-to-speech instead of the STT → LLM → TTS cascade:
   OpenAI Realtime and Gemini Live over a websocket, PCM in and PCM out. */
(function () {
  'use strict';

  const TAP = `
class Tap extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Float32Array(0); }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    const merged = new Float32Array(this.buf.length + ch.length);
    merged.set(this.buf); merged.set(ch, this.buf.length);
    this.buf = merged;
    if (this.buf.length >= 2048) {
      this.port.postMessage(this.buf.slice(0));
      this.buf = new Float32Array(0);
    }
    return true;
  }
}
registerProcessor('ella-tap', Tap);`;

  const settings = () => {
    try { return JSON.parse(localStorage.getItem('ella.realtime.v1')) || {}; } catch (e) { return {}; }
  };
  const save = (patch) => {
    try { localStorage.setItem('ella.realtime.v1', JSON.stringify(Object.assign(settings(), patch))); } catch (e) { /* ignore */ }
  };

  let ws = null, mic = null, ctx = null, tapNode = null, src = null, live = false;
  let outCtx = null, playAt = 0, sources = [];
  let handler = {};
  let lastTranscript = '';

  function b64(int16) {
    const bytes = new Uint8Array(int16.buffer);
    let s = '';
    for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return btoa(s);
  }
  function fromB64(str) {
    const bin = atob(str);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new Int16Array(bytes.buffer);
  }
  function floatTo16(f) {
    const out = new Int16Array(f.length);
    for (let i = 0; i < f.length; i++) {
      const s = Math.max(-1, Math.min(1, f[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out;
  }

  async function startMic() {
    if (mic) return;
    mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    ctx = new AudioContext({ sampleRate: 24000 });
    const blob = new Blob([TAP], { type: 'application/javascript' });
    await ctx.audioWorklet.addModule(URL.createObjectURL(blob));
    tapNode = new AudioWorkletNode(ctx, 'ella-tap');
    src = ctx.createMediaStreamSource(mic);
    src.connect(tapNode);
    tapNode.port.onmessage = (e) => onPcm(floatTo16(e.data));
  }

  function stopMic() {
    try { mic && mic.getTracks().forEach((t) => t.stop()); } catch (e) { /* ignore */ }
    try { ctx && ctx.close(); } catch (e) { /* ignore */ }
    mic = null; ctx = null; tapNode = null; src = null;
  }

  function onPcm(int16) {
    if (!ws || !live) return;
    const payload = b64(int16);
    if (handler.provider === 'gemini') {
      send({ realtimeInput: { mediaChunks: [{ mimeType: 'audio/pcm;rate=24000', data: payload }] } });
    } else {
      send({ type: 'input_audio_buffer.append', audio: payload });
    }
  }

  /* ── playback queue ─────────────────────────────────── */
  function play(int16, rate) {
    if (!outCtx) outCtx = new AudioContext();
    const r = rate || 24000;
    const buf = outCtx.createBuffer(1, int16.length, r);
    const ch = buf.getChannelData(0);
    for (let i = 0; i < int16.length; i++) ch[i] = int16[i] / 32768;
    const node = outCtx.createBufferSource();
    node.buffer = buf;
    node.connect(outCtx.destination);
    const now = outCtx.currentTime;
    if (playAt < now + 0.02) playAt = now + 0.02;
    node.start(playAt);
    playAt += buf.duration;
    sources.push(node);
    node.onended = () => { sources = sources.filter((s) => s !== node); };
  }

  function flush() {
    for (const s of sources) { try { s.stop(); } catch (e) { /* ignore */ } }
    sources = [];
    playAt = 0;
  }

  function send(obj) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj));
  }

  function emit(state, extra) {
    if (handler.onState) handler.onState(state, extra);
  }

  /* ── providers ──────────────────────────────────────── */
  async function connect(provider, key, h) {
    handler = Object.assign({ provider }, h || {});
    if (!key) return { ok: false, error: 'No API key for the realtime model.' };
    await close();
    try { await startMic(); } catch (err) {
      return { ok: false, error: `Microphone refused: ${err.message || err}` };
    }
    const brain = window.ELLA && window.ELLA.brain;
    const persona = brain && brain.systemPrompt ? brain.systemPrompt() : 'You are Ella, a calm, warm personal assistant.';

    if (provider === 'gemini') {
      ws = new WebSocket(`wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1alpha.GenerativeService.BidiGenerateContent?key=${encodeURIComponent(key)}`);
      ws.onopen = () => {
        send({
          setup: {
            model: 'models/gemini-2.0-flash-exp',
            generationConfig: { responseModalities: ['AUDIO'] },
            systemInstruction: { parts: [{ text: persona }] },
          },
        });
        live = true;
        emit('live');
      };
    } else {
      // browser demo mode: the key travels in the subprotocol, no server needed
      const url = 'wss://api.openai.com/v1/realtime?model=gpt-4o-realtime-preview';
      ws = new WebSocket(url, ['realtime', `openai-insecure-api-key.${key}`, 'openai-beta.realtime-v1']);
      ws.onopen = () => {
        send({
          type: 'session.update',
          session: {
            modalities: ['audio', 'text'],
            instructions: persona,
            voice: 'shimmer',
            input_audio_format: 'pcm16',
            output_audio_format: 'pcm16',
            turn_detection: { type: 'semantic_vad' },
          },
        });
        live = true;
        emit('live');
      };
    }

    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch (e) { return; }
      if (handler.provider === 'gemini') {
        const srv = msg.serverContent;
        if (srv) {
          if (srv.interrupted) { flush(); emit('interrupted'); }
          const parts = (srv.modelTurn && srv.modelTurn.parts) || [];
          for (const p of parts) {
            if (p.inlineData && p.inlineData.data) play(fromB64(p.inlineData.data), 24000);
            if (p.text) { lastTranscript = p.text; emit('text', p.text); }
          }
        }
        return;
      }
      if (msg.type === 'response.audio.delta' && msg.delta) play(fromB64(msg.delta), 24000);
      if (msg.type === 'response.audio_transcript.done' && msg.transcript) {
        lastTranscript = msg.transcript;
        emit('text', msg.transcript);
      }
      if (msg.type === 'input_audio_buffer.speech_started') { flush(); emit('interrupted'); }
      if (msg.type === 'error') emit('error', msg.error && msg.error.message);
    };
    ws.onerror = () => emit('error', 'socket error — key, network or model access');
    ws.onclose = () => { live = false; emit('closed'); };

    return { ok: true };
  }

  async function close() {
    live = false;
    flush();
    try { ws && ws.close(); } catch (e) { /* ignore */ }
    ws = null;
    stopMic();
    return { ok: true };
  }

  function sendText(text) {
    if (!ws || !live) return false;
    if (handler.provider === 'gemini') {
      send({ clientContent: { turns: [{ role: 'user', parts: [{ text: String(text) }] }], turnComplete: true } });
    } else {
      send({ type: 'conversation.item.create', item: { type: 'message', role: 'user', content: [{ type: 'input_text', text: String(text) }] } });
      send({ type: 'response.create' });
    }
    return true;
  }

  window.ELLA = window.ELLA || {};
  window.ELLA.realtime = {
    connect, close, sendText, interrupt: flush,
    live: () => live,
    lastText: () => lastTranscript,
    save, settings,
  };
})();
