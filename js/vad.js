/* ELLA · vad — voice activity detection and barge-in.

   One job: tell the difference between "the room is quiet" and "the owner is
   talking", fast enough to stop ELLA mid-sentence. Energy alone fails on a fan
   or a TV, so the noise floor adapts while nothing is being said, and a speech
   burst has to last longer than a syllable before it counts.

   Exposes: ELLA.vad.start(streamOrNull), .stop(), .state(), .onSpeech(fn),
   .onSilence(fn), and fires `ella.evolve.barge` when it interrupts her.
*/
(function () {
  'use strict';
  const CFG = {
    frameMs: 20,
    speechDb: 8,          // dB above the adaptive floor
    minSpeechMs: 240,     // shorter than this is a cough, not a sentence
    endSilenceMs: 700,
    floorRise: 0.05,      // how fast the floor follows quiet
    floorDrop: 0.002,
  };

  let ctx = null;
  let analyser = null;
  let source = null;
  let raf = 0;
  let running = false;
  let floor = -60;
  let speechSince = 0;
  let silenceSince = 0;
  let speaking = false;
  let peakDb = -100;
  const speechCbs = [];
  const silenceCbs = [];

  function dbFrom(buf) {
    let sum = 0;
    for (let i = 0; i < buf.length; i += 1) {
      const v = (buf[i] - 128) / 128;
      sum += v * v;
    }
    const rms = Math.sqrt(sum / Math.max(1, buf.length));
    return 20 * Math.log10(rms + 1e-8);
  }

  function frame(buf) {
    if (!running) return;
    const db = dbFrom(buf);
    peakDb = Math.max(peakDb * 0.98, db);
    const hot = db > floor + CFG.speechDb;
    const now = performance.now();
    if (!hot) {
      // Quiet: let the floor drift up slowly, down quickly, never past the room.
      const delta = (db - floor) * (db > floor ? CFG.floorRise : CFG.floorDrop);
      floor += delta;
    }
    if (hot) {
      silenceSince = 0;
      if (!speechSince) speechSince = now;
      if (!speaking && now - speechSince >= CFG.minSpeechMs) {
        speaking = true;
        speechCbs.forEach((fn) => { try { fn({ db, floor }); } catch (_) {} });
        if (typeof window !== 'undefined' && window.ella && window.ella.evolve) {
          try { window.dispatchEvent(new CustomEvent('ella.evolve.barge', { detail: { db, floor } })); } catch (_) {}
        }
      }
    } else {
      speechSince = 0;
      if (speaking) {
        if (!silenceSince) silenceSince = now;
        if (now - silenceSince >= CFG.endSilenceMs) {
          speaking = false;
          silenceSince = 0;
          silenceCbs.forEach((fn) => { try { fn({ db, floor }); } catch (_) {} });
        }
      }
    }
    raf = requestAnimationFrame(() => frame(buf));
  }

  async function start(stream) {
    if (running) return state();
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return { ok: false, error: 'no WebAudio' };
    ctx = ctx || new Ctx();
    if (ctx.state === 'suspended') { try { await ctx.resume(); } catch (_) {} }
    let mic = stream;
    if (!mic) {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        return { ok: false, error: 'no microphone' };
      }
      mic = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    }
    source = ctx.createMediaStreamSource(mic);
    analyser = ctx.createAnalyser();
    analyser.fftSize = 1024;
    analyser.smoothingTimeConstant = 0.4;
    source.connect(analyser);
    const buf = new Uint8Array(analyser.fftSize);
    running = true;
    floor = -60;
    const tick = () => {
      if (!running) return;
      analyser.getByteTimeDomainData(buf);
      frame(buf);
    };
    raf = requestAnimationFrame(tick);
    return { ok: true, ...state() };
  }

  function stop() {
    running = false;
    speaking = false;
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    try { if (source) source.disconnect(); } catch (_) {}
    source = null;
    analyser = null;
    return { ok: true, running: false };
  }

  function state() {
    return {
      running, speaking, floor: Number(floor.toFixed(1)),
      peakDb: Number(peakDb.toFixed(1)), threshold: Number((floor + CFG.speechDb).toFixed(1)),
      config: { ...CFG },
    };
  }

  function onSpeech(fn) { if (typeof fn === 'function') speechCbs.push(fn); return () => {
    const i = speechCbs.indexOf(fn); if (i >= 0) speechCbs.splice(i, 1);
  }; }
  function onSilence(fn) { if (typeof fn === 'function') silenceCbs.push(fn); return () => {
    const i = silenceCbs.indexOf(fn); if (i >= 0) silenceCbs.splice(i, 1);
  }; }

  window.ELLA = window.ELLA || {};
  window.ELLA.vad = { start, stop, state, onSpeech, onSilence, config: CFG };
})();
