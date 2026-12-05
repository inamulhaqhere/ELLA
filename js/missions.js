/* ELLA · missions — goals that run while you are away, an approval queue for
   anything risky, and the morning brief that tells you what happened. */
(function () {
  'use strict';

  const K = 'ella.missions.v1';
  const K_BRIEF = 'ella.brief.v1';
  const pending = new Map();   // missionId → resolve(approved)

  const read = () => { try { return JSON.parse(localStorage.getItem(K)) || []; } catch (e) { return []; } };
  const write = (list) => { try { localStorage.setItem(K, JSON.stringify(list)); } catch (e) { /* ignore */ } };

  const api = { onUpdate: null, onApproval: null };

  function all() { return read(); }
  function get(id) { return read().find((m) => m.id === id) || null; }
  function update(id, patch) {
    const list = read().map((m) => (m.id === id ? Object.assign({}, m, patch, { at: Date.now() }) : m));
    write(list);
    if (api.onUpdate) api.onUpdate(list);
    return get(id);
  }
  function add(goal) {
    const m = { id: `j${Date.now().toString(36)}`, goal: String(goal || '').trim(), status: 'queued', steps: [], report: '', at: Date.now() };
    if (!m.goal) return null;
    write([m].concat(read()).slice(0, 30));
    if (api.onUpdate) api.onUpdate(read());
    return m;
  }
  function remove(id) {
    pending.delete(id);
    write(read().filter((m) => m.id !== id));
    if (api.onUpdate) api.onUpdate(read());
  }

  function notify(title, body) {
    const s = window.ELLA && window.ELLA.pair;
    if (s && s.notify) { s.notify(title, body); return; }
    if (typeof Notification === 'undefined' || Notification.permission !== 'granted') return;
    try { new Notification(title, { body, icon: 'icons/icon-192.png' }); } catch (e) { /* ignore */ }
  }

  /* Risky step while you are not looking? Queue it and wait for a tap. */
  function confirm(mission, step) {
    if (!document.hidden) return Promise.resolve(true);
    update(mission.id, { status: 'waiting', report: `waiting on approval: ${step.text || step.kind}` });
    notify('ELLA needs a yes', `${mission.goal} — ${step.text || step.kind}`);
    if (api.onApproval) api.onApproval(mission.id, step);
    return new Promise((resolve) => {
      pending.set(mission.id, resolve);
    });
  }

  function approve(id) {
    const r = pending.get(id);
    if (!r) { update(id, { status: 'queued', report: 'resume to run it again' }); return false; }
    pending.delete(id);
    r(true);
    update(id, { status: 'running', report: 'approved, running' });
    return true;
  }
  function deny(id) {
    const r = pending.get(id);
    if (r) { pending.delete(id); r(false); }
    update(id, { status: 'paused', report: 'step refused' });
    return true;
  }

  async function start(id) {
    const m = get(id);
    if (!m) return { ok: false, error: 'no mission' };
    const tasks = window.ELLA && window.ELLA.tasks;
    if (!tasks) return { ok: false, error: 'planner not loaded' };
    update(id, { status: 'planning', report: '' });
    let plan = null;
    try {
      plan = await tasks.make(m.goal);
    } catch (err) {
      update(id, { status: 'failed', report: `planning failed: ${err.message || err}` });
      return { ok: false, error: err };
    }
    if (!plan || !plan.steps || !plan.steps.length) {
      update(id, { status: 'failed', report: 'could not turn that into steps' });
      return { ok: false, error: 'no steps' };
    }
    update(id, { status: 'running', steps: plan.steps.map((s) => ({ text: s.text || s.kind, kind: s.kind, status: 'todo' })) });
    tasks.onUpdate = (p) => {
      if (p) update(id, { steps: p.steps.map((s) => ({ text: s.text || s.kind, kind: s.kind, status: s.status })) });
    };
    let res;
    try {
      res = await tasks.run({ confirm: (step) => confirm(m, step) });
    } catch (err) {
      update(id, { status: 'failed', report: `run failed: ${err.message || err}` });
      return { ok: false, error: err };
    }
    const ok = res && res.ok;
    update(id, {
      status: ok ? 'done' : 'failed',
      report: (res && res.report) || (res && res.error) || '',
    });
    notify(ok ? 'ELLA finished' : 'ELLA stopped short', `${m.goal} — ${(res && (res.report || res.error)) || ''}`);
    return res || { ok: false };
  }

  /* ── morning brief ──────────────────────────────────── */
  async function brief(force) {
    const today = new Date().toISOString().slice(0, 10);
    let last = null;
    try { last = JSON.parse(localStorage.getItem(K_BRIEF)); } catch (e) { last = null; }
    if (!force && last && last.day === today) return last.text;
    const hour = new Date().getHours();
    if (!force && hour < 5) return '';

    const bits = [];
    bits.push(`Good ${hour < 12 ? 'morning' : hour < 18 ? 'afternoon' : 'evening'}. ${new Date().toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' })}.`);

    const skills = window.ELLA && window.ELLA.skills;
    if (skills) {
      try {
        const cal = await skills.calendar(3);
        if (cal.ok && cal.text && !/Nothing on your calendar/.test(cal.text)) bits.push(cal.text);
        const gh = await skills.github();
        if (gh.ok && gh.text && !/Nothing open/.test(gh.text)) bits.push(gh.text);
      } catch (e) { /* skills are optional */ }
    }

    const waiting = read().filter((m) => m.status === 'waiting' || m.status === 'paused');
    if (waiting.length) bits.push(`${waiting.length} mission${waiting.length === 1 ? '' : 's'} waiting for your yes.`);
    const done = read().filter((m) => m.status === 'done');
    if (done.length) bits.push(`Last mission: ${done[0].goal} — ${done[0].report || 'done'}.`);

    const brain = window.ELLA && window.ELLA.brain;
    if (brain && brain.mem) {
      const fresh = brain.mem.all().filter((x) => Date.now() - x.at < 864e5).length;
      if (fresh) bits.push(`I learned ${fresh} new fact${fresh === 1 ? '' : 's'} about you since yesterday.`);
    }
    const text = bits.join(' ');
    try { localStorage.setItem(K_BRIEF, JSON.stringify({ day: today, text, at: Date.now() })); } catch (e) { /* ignore */ }
    return text;
  }

  function clearBrief() { try { localStorage.removeItem(K_BRIEF); } catch (e) { /* ignore */ } }

  window.ELLA = window.ELLA || {};
  window.ELLA.missions = Object.assign(api, {
    all, get, add, remove, start, approve, deny, brief, clearBrief, notify,
    waiting: () => read().filter((m) => m.status === 'waiting' || m.status === 'paused'),
  });
})();
