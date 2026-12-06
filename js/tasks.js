/* ELLA · tasks — outcome in, plan out, then run it one step at a time through
   the bridge (so every step hits the same guardrails and audit as a manual one). */
(function () {
  'use strict';

  const KEY = 'ella.brain.v1';
  let plan = null;            // { goal, source, steps, at }
  let running = false;

  const B = () => window.ELLA.brain;
  const BR = () => window.ELLA.bridge;

  /* kinds the bridge can actually carry out */
  const KINDS = ['list', 'read', 'write', 'shell', 'open', 'notify', 'screenshot', 'undo',
    'search', 'browser', 'whatsapp', 'gmail', 'find', 'clipboard'];

  const read = () => {
    try {
      const raw = localStorage.getItem(KEY);
      return raw ? JSON.parse(raw) : {};
    } catch (e) { return {}; }
  };

  function modelReady() {
    const cfg = read();
    return !!(cfg.cloudKey && cfg.cloudUrl) || !!(cfg.localUrl);
  }

  function speak(text) {
    if (window.ELLA.voice && window.ELLA.voice.speak) window.ELLA.voice.speak(text);
  }

  /* ── planning ─────────────────────────────────────── */
  async function askModel(goal) {
    const brain = B();
    if (!brain || !brain.ask) return '';
    const prompt = [
      'Plan this request as steps for a machine agent.',
      `Request: ${goal}`,
      '',
      'Reply with ONLY a JSON array, no prose, no code fences. Each item:',
      '{"kind":"list|read|write|shell|open|notify|screenshot|search|browser|whatsapp|gmail|find|clipboard","args":{...},"why":"short reason"}',
      'Rules: use "shell" only for read-only commands; use "write" with an absolute path under the home folder;',
      'use "search" with {q} to look something up on the web, "browser" with {act:"goto",url} to open a page,',
      '"find" with {q} to locate a file, "whatsapp" with {act:"send",to,text} to message someone,',
      '"gmail" with {act:"draft",to,subject,body} to write a mail, "clipboard" with {act:"read"|"write",text};',
      'use "list" before reading a folder you are unsure about; max 5 steps; never plan anything destructive.',
    ].join('\n');

    return new Promise((resolve) => {
      let text = '';
      const timer = setTimeout(() => resolve(text), 30000);
      brain.ask(prompt, {
        onToken: (t) => { text += t; },
        onDone: () => { clearTimeout(timer); resolve(text); },
        onError: () => { clearTimeout(timer); resolve(text); },
      }).catch(() => { clearTimeout(timer); resolve(text); });
    });
  }

  function parseSteps(text) {
    const raw = String(text || '');
    const start = raw.indexOf('[');
    const end = raw.lastIndexOf(']');
    if (start === -1 || end <= start) return null;
    let data;
    try { data = JSON.parse(raw.slice(start, end + 1)); } catch (e) { return null; }
    if (!Array.isArray(data) || !data.length) return null;
    const steps = data.slice(0, 5).map((s, i) => sanitise(s, i)).filter(Boolean);
    return steps.length ? steps : null;
  }

  function sanitise(s, i) {
    if (!s || KINDS.indexOf(s.kind) === -1) return null;
    const args = s.args && typeof s.args === 'object' ? s.args : {};
    if (s.kind === 'shell' && args.command) {
      const cmd = String(args.command);
      if (/\b(rm|mkfs|dd|shutdown|reboot|sudo|chmod\s+-R)\b/.test(cmd)) {
        return { id: i + 1, kind: 'notify', args: { title: 'plan stopped', body: `refused destructive step: ${cmd.slice(0, 60)}` }, why: 'destructive step removed', status: 'pending' };
      }
    }
    if (s.kind === 'write' && args.path) args.path = String(args.path).replace(/^~(?=\/|$)/, '');
    return { id: i + 1, kind: s.kind, args, why: String(s.why || '').slice(0, 120), status: 'pending' };
  }

  /* Deterministic fallback: a few everyday jobs, nothing invented. */
  function rulePlan(goal) {
    const g = String(goal || '').toLowerCase();
    const home = '/home';
    if (/(tidy|clean|sort|organis|organiz).*(download|desktop|folder)/.test(g)) {
      const folder = /desktop/.test(g) ? `${home}/Desktop` : `${home}/Downloads`;
      return [
        { kind: 'list', args: { path: folder }, why: `see what is in ${folder}` },
        { kind: 'notify', args: { title: 'ELLA', body: `I mapped ${folder}; tell me which files to move and I will write the script.` }, why: 'report before touching anything' },
      ];
    }
    const open = g.match(/(?:open|launch|khol)\s+(.+)$/);
    if (open) {
      const target = open[1].trim();
      if (/^(chrome|code|vs ?code|spotify|terminal|finder)$/i.test(target)) {
        return [{ kind: 'open', args: { target }, why: 'open what you named' }];
      }
      if (/\.[a-z]{2,}(\/|$)/i.test(target)) {
        return [{ kind: 'browser', args: { act: 'goto', url: /^https?:/i.test(target) ? target : `https://${target}` }, why: 'open the page in your Chrome' }];
      }
    }
    const find = g.match(/(?:find|search|dhundo|dhoondo)\s+(?:file\s+)?(?:named\s+|called\s+)?["“]?([\w.\- ]{2,60})["”]?\s*(?:file)?$/);
    if (find && /file|dhundo|dhoondo|find/.test(g)) {
      return [{ kind: 'find', args: { q: find[1].trim() }, why: `look for ${find[1].trim()}` }];
    }
    const search = g.match(/(?:search|google|look up|research|dhundo)\s+(?:for\s+)?(.{3,80})$/);
    if (search) return [{ kind: 'search', args: { q: search[1].trim() }, why: 'look it up, sources kept' }];
    const look = g.match(/(?:check|status|how is|dekho)\s+(?:the\s+)?(cpu|memory|disk|uptime|system)/);
    if (look) return [{ kind: 'shell', args: { command: look[1] === 'disk' ? 'df -h' : look[1] === 'memory' ? 'free -h' : look[1] === 'uptime' ? 'uptime' : 'ps aux --sort=-%cpu | head -8' }, why: `read ${look[1]}` }];
    return [];
  }

  async function make(goal) {
    const text = String(goal || '').trim();
    if (!text) return { ok: false, error: 'give her an outcome first' };
    let steps = null;
    let source = 'rules';
    if (modelReady()) {
      steps = parseSteps(await askModel(text));
      if (steps) source = 'model';
    }
    if (!steps) steps = rulePlan(text).map((s, i) => sanitise(s, i)).filter(Boolean);
    if (!steps || !steps.length) {
      plan = null;
      return { ok: false, error: 'no plan — connect a model in BRAIN, or name a job I know (tidy a folder, open an app, check cpu)' };
    }
    plan = { goal: text, source, steps, at: Date.now() };
    return { ok: true, plan };
  }

  /* ── running ──────────────────────────────────────── */
  const shortcutFor = {
    list: (a) => BR().shortcuts.ls(a.path),
    read: (a) => BR().shortcuts.read(a.path),
    write: (a) => BR().shortcuts.write(a.path, a.text),
    shell: (a) => BR().shortcuts.run(a.command),
    open: (a) => BR().shortcuts.open(a.target),
    notify: (a) => BR().shortcuts.notify(a.title, a.body),
    screenshot: () => BR().shortcuts.screenshot(),
    undo: () => BR().undo(),
    /* the newer hands go through the same door as a manual action */
    search: (a) => BR().act('web', { act: 'search', q: a.q }),
    browser: (a) => BR().act('browser', { act: a.act || 'goto', url: a.url, q: a.q }),
    whatsapp: (a) => BR().act('whatsapp', a),
    gmail: (a) => BR().act('gmail', a),
    find: (a) => BR().act('find', { q: a.q, path: a.path, content: a.content }),
    clipboard: (a) => BR().act('clipboard', a),
  };

  function preview(step) {
    if (step.kind === 'shell') return `$ ${step.args.command || ''}`;
    if (step.kind === 'write') return `write ${step.args.path || ''}`;
    if (step.kind === 'read' || step.kind === 'list') return `${step.kind} ${step.args.path || '~'}`;
    if (step.kind === 'open') return `open ${step.args.target || ''}`;
    if (step.kind === 'notify') return `tell you: ${step.args.body || ''}`;
    if (step.kind === 'search') return `search "${step.args.q || ''}"`;
    if (step.kind === 'browser') return `chrome ${step.args.act || 'goto'} ${step.args.url || step.args.q || ''}`;
    if (step.kind === 'whatsapp') return `whatsapp ${step.args.act || ''} ${step.args.to || ''}`;
    if (step.kind === 'gmail') return `gmail ${step.args.act || ''} ${step.args.to || ''}`;
    if (step.kind === 'find') return `find files "${step.args.q || ''}"`;
    if (step.kind === 'clipboard') return `clipboard ${step.args.act || 'read'}`;
    return step.kind;
  }

  /* A write or an open is the point of no return for a step: the HUD asks first. */
  function needsConfirm(step) {
    const guard = B() && B().guard ? B().guard.get() : { confirm: true };
    return guard.confirm && (step.kind === 'write' || step.kind === 'open');
  }

  async function run(opts) {
    const o = opts || {};
    if (!plan) return { ok: false, error: 'no plan to run' };
    if (running) return { ok: false, error: 'already running' };
    const bridge = BR();
    if (!bridge || !bridge.linked()) return { ok: false, error: 'she has no hands — pair the bridge first' };
    running = true;
    let failed = 0;
    try {
      for (const step of plan.steps) {
        step.status = 'running';
        if (api.onUpdate) api.onUpdate(plan);
        if (needsConfirm(step) && o.confirm && !(await o.confirm(step))) {
          step.status = 'skipped';
          if (api.onUpdate) api.onUpdate(plan);
          continue;
        }
        const fn = shortcutFor[step.kind];
        const res = fn ? await fn(step.args || {}) : { ok: false, error: `unknown step ${step.kind}` };
        step.status = res.ok ? 'done' : 'failed';
        step.result = res.ok ? summarise(res.result) : res.error;
        if (!res.ok) { failed++; if (o.stopOnFail !== false) break; }
        if (api.onUpdate) api.onUpdate(plan);
      }
    } finally {
      running = false;
    }
    const done = plan.steps.filter((s) => s.status === 'done').length;
    const report = `${done} of ${plan.steps.length} steps done${failed ? `, ${failed} failed` : ''}`;
    speak(report);
    if (api.onUpdate) api.onUpdate(plan);
    return { ok: failed === 0, report, plan };
  }

  function summarise(result) {
    if (!result) return '';
    if (typeof result === 'string') return result.slice(0, 200);
    if (result.text) return result.text.slice(0, 200);
    if (result.entries) return `${result.entries.length} entries`;
    if (result.out != null) return String(result.out || result.err || '').trim().slice(0, 200);
    if (result.path) return result.path;
    if (result.opened) return `opened ${result.opened}`;
    if (result.shown) return 'shown';
    return '';
  }

  function clear() {
    plan = null;
    if (api.onUpdate) api.onUpdate(null);
  }

  const api = {
    plan: () => plan,
    make,
    run,
    clear,
    running: () => running,
    preview,
    needsConfirm,
    onUpdate: null,
  };

  window.ELLA = window.ELLA || {};
  window.ELLA.tasks = api;
})();
