/* ELLA · vision — a camera and a watch loop, feeding real frames to the vision model. */
(function () {
  'use strict';

  let cam = null, camVideo = null, watchTimer = 0, watching = false, lastSeen = '';
  const MAX_W = 1280;

  function screenVideo() {
    return (window.ELLA && window.ELLA.screenVideo) || null;
  }

  function activeVideo() {
    if (camVideo && camVideo.readyState >= 2 && camVideo.videoWidth) return { video: camVideo, kind: 'camera' };
    const sv = screenVideo();
    if (sv && sv.readyState >= 2 && sv.videoWidth) return { video: sv, kind: 'screen' };
    return null;
  }

  async function startCamera() {
    if (cam) return { ok: true };
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      return { ok: false, error: 'This browser has no camera API.' };
    }
    try {
      cam = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment', width: { ideal: 1280 } }, audio: false });
      camVideo = document.createElement('video');
      camVideo.srcObject = cam;
      camVideo.muted = true;
      camVideo.playsInline = true;
      await camVideo.play();
      cam.getVideoTracks()[0].onended = stopCamera;
      return { ok: true };
    } catch (err) {
      cam = null; camVideo = null;
      return { ok: false, error: err.name === 'NotAllowedError' ? 'Camera permission was refused.' : String(err.message || err) };
    }
  }

  function stopCamera() {
    if (cam) cam.getTracks().forEach((t) => t.stop());
    cam = null; camVideo = null;
  }

  function frame() {
    const a = activeVideo();
    if (!a) return null;
    const v = a.video;
    const scale = Math.min(1, MAX_W / (v.videoWidth || MAX_W));
    const c = document.createElement('canvas');
    c.width = Math.round((v.videoWidth || MAX_W) * scale);
    c.height = Math.round((v.videoHeight || 720) * scale);
    c.getContext('2d').drawImage(v, 0, 0, c.width, c.height);
    return { dataUrl: c.toDataURL('image/jpeg', 0.72), kind: a.kind };
  }

  const LOOK = 'Look at this frame. If it shows an error, quote the one core line and give the fix in one sentence. Otherwise say what you see in one short sentence.';

  async function look(question) {
    const f = frame();
    if (!f) return { ok: false, error: 'No camera or shared screen is on.' };
    const brain = window.ELLA && window.ELLA.brain;
    if (!brain) return { ok: false, error: 'Brain not loaded.' };
    try {
      let out = '';
      await brain.askImage(f.dataUrl, question || LOOK, (t) => { out += t; });
      lastSeen = out.trim();
      return { ok: true, text: lastSeen, kind: f.kind };
    } catch (err) {
      return { ok: false, error: String(err.message || err) };
    }
  }

  /* Watch: every `every` ms, look and only speak when the answer changes.
     Capped at 20 minutes so a forgotten tab cannot burn tokens all night. */
  function watch(on, opts) {
    const o = opts || {};
    if (!on) { watching = false; clearTimeout(watchTimer); return { watching: false }; }
    watching = true;
    const every = Math.max(4000, o.every || 10000);
    const until = Date.now() + (o.minutes || 20) * 60000;
    lastSeen = '';
    const tick = async () => {
      if (!watching) return;
      if (Date.now() > until) { watching = false; if (o.onState) o.onState('stopped', 'watch window ended'); return; }
      const res = await look(o.question);
      if (o.onState) o.onState(res.ok ? 'watching' : 'error', res.text || res.error);
      if (res.ok && res.text && res.text !== lastSeen && o.onChange) o.onChange(res.text);
      if (watching) watchTimer = setTimeout(tick, every);
    };
    tick();
    return { watching: true };
  }

  window.ELLA = window.ELLA || {};
  window.ELLA.vision = {
    startCamera, stopCamera, frame, look, watch,
    cameraOn: () => !!camVideo,
    watching: () => watching,
    last: () => lastSeen,
  };
})();
