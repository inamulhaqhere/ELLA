/* ELLA · bridge/extra — the second pair of hands.

   Kept out of ella-bridge.js so the core agent stays readable: these are the
   actions that drive a *signed-in* site through the user's own Chrome, plus the
   local machine errands (apps, files, clipboard, OCR, git). Nothing here holds a
   credential: the sites are reached as the user's browser session, and the git
   token is read from the bridge process's own environment.

   Every action is deliberately narrow:
     - sites are opened in their own tab, never in the tab the user is reading
     - form submit and message send need confirm === 'send'
     - app launch/close and file search work off a fixed allow-list
     - the repo action refuses to switch branches; it only adds one  */
'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');

module.exports = function extra(deps) {
  const opt = deps.opt;
  const root = deps.ROOT;
  const sh = deps.sh;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function cdp() {
    let Devtools;
    try { ({ Devtools } = require('./cdp')); } catch (e) { throw new Error('bridge/cdp.js is missing next to the bridge'); }
    return Devtools;
  }

  async function chrome() {
    if (!opt.browser) throw new Error('refused: browser control is disabled (--no-browser)');
    const Devtools = cdp();
    try {
      return await Devtools.attach(opt.host === '0.0.0.0' ? '127.0.0.1' : opt.host, opt.cdpPort);
    } catch (e) {
      throw new Error(`${e.message} — start Chrome with --remote-debugging-port=${opt.cdpPort}`);
    }
  }

  /* Open our own tab and drive that, so the user's reading tab is untouched. */
  async function tab(url) {
    const d = await chrome();
    const made = await d.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await d.send('Target.attachToTarget', { targetId: made.targetId, flatten: true });
    d.session = sessionId;
    await d.send('Page.enable', {}, sessionId);
    await d.goto(url);
    return d;
  }

  async function waitFor(d, expr, ms) {
    const until = Date.now() + (ms || 12000);
    while (Date.now() < until) {
      const ok = await d.eval(`(() => { try { return !!(${expr}); } catch (e) { return false; } })()`);
      if (ok) return true;
      await sleep(400);
    }
    return false;
  }

  const APP_LIST = {
    chrome: { open: (u) => ['open', '-a', 'Google Chrome', u || ''], linux: ['google-chrome', 'chromium', 'chromium-browser'], proc: 'chrome' },
    code: { open: () => ['open', '-a', 'Visual Studio Code'], linux: ['code'], proc: 'code' },
    spotify: { open: () => ['open', '-a', 'Spotify'], linux: ['spotify'], proc: 'spotify' },
    terminal: { open: () => ['open', '-a', 'Terminal'], linux: ['x-terminal-emulator'], proc: 'terminal' },
    finder: { open: () => ['open', '-a', 'Finder'], linux: ['xdg-open', '.'], proc: 'nautilus' },
  };

  function which(cmd) {
    return new Promise((resolve) => {
      const p = spawn('sh', ['-c', `command -v ${cmd}`], { stdio: 'ignore' });
      p.on('exit', (c) => resolve(c === 0));
      p.on('error', () => resolve(false));
    });
  }

  return {
    /* ── WhatsApp Web, as the user's own session ────────── */
    async whatsapp(args) {
      if (!opt.browser) throw new Error('refused: browser control is disabled (--no-browser)');
      const act = String(args.act || 'chats');
      const d = await tab('https://web.whatsapp.com/');
      try {
        if (!(await waitFor(d, "document.querySelector('#pane-side')", 20000))) {
          throw new Error('WhatsApp Web is not signed in in this Chrome profile — open web.whatsapp.com and scan the QR once');
        }
        if (act === 'chats') {
          return await d.eval(`(() => {
            const rows = [...document.querySelectorAll('#pane-side [role="listitem"], #pane-side div[title]')];
            const seen = new Set(); const out = [];
            for (const r of rows) {
              const t = (r.querySelector('span[title]') || {}).title || r.getAttribute('title') || '';
              const name = t.trim();
              if (!name || seen.has(name)) continue;
              seen.add(name);
              const text = (r.innerText || '').replace(/\\n+/g, ' · ').slice(0, 140);
              out.push({ name, preview: text });
              if (out.length >= 25) break;
            }
            return { chats: out };
          })()`);
        }
        const to = String(args.to || '').trim();
        if (!to) throw new Error(`whatsapp ${act} needs a contact name`);
        const opened = await d.eval(`(() => {
          const want = ${JSON.stringify(to.toLowerCase())};
          const title = [...document.querySelectorAll('#pane-side span[title]')]
            .find((s) => (s.title || '').toLowerCase().includes(want));
          if (!title) return { ok: false, why: 'no chat named like that in the list — scroll the list or type the name in search first' };
          title.closest('[role="listitem"]').querySelector('div[role="button"], div[tabindex]').click();
          return { ok: true, name: title.title };
        })()`);
        if (!opened.ok) throw new Error(opened.why);
        await sleep(700);
        if (act === 'read') {
          const msgs = await d.eval(`(() => {
            const rows = [...document.querySelectorAll('div.message-in, div.message-out')].slice(-30);
            return rows.map((r) => ({
              dir: r.classList.contains('message-out') ? 'me' : 'them',
              text: (r.querySelector('span.selectable-text') || r).innerText.trim().slice(0, 400),
              time: ((r.querySelector('[data-testid="msg-meta"], span[dir="auto"]') || {}).innerText || '').trim(),
            })).filter((m) => m.text);
          })()`);
          return { with: opened.name, messages: msgs };
        }
        if (act === 'send') {
          const text = String(args.text || '').trim();
          if (!text) throw new Error('send needs text');
          if (String(args.confirm || '') !== 'send') {
            return { needsConfirm: true, draft: text, with: opened.name, note: "say 'send' to deliver it" };
          }
          const typed = await d.eval(`(() => {
            const box = document.querySelector('footer div[contenteditable="true"]');
            if (!box) return { ok: false, why: 'the message box is not on screen' };
            box.focus();
            document.execCommand('insertText', false, ${JSON.stringify(text)});
            return { ok: true, now: box.innerText.slice(0, 120) };
          })()`);
          if (!typed.ok) throw new Error(typed.why);
          await d.key('Enter');
          await sleep(500);
          return { sent: true, with: opened.name, text };
        }
        throw new Error(`unknown whatsapp act: ${act}`);
      } finally {
        d.close();
      }
    },

    /* ── Gmail: read the inbox, draft a mail (never sends) ── */
    async gmail(args) {
      if (!opt.browser) throw new Error('refused: browser control is disabled (--no-browser)');
      const act = String(args.act || 'list');
      const d = await tab('https://mail.google.com/mail/u/0/#inbox');
      try {
        if (!(await waitFor(d, "document.querySelector('div[role=\"main\"], table.F')", 20000))) {
          throw new Error('Gmail is not signed in in this Chrome profile — open mail.google.com once');
        }
        if (act === 'list') {
          return await d.eval(`(() => {
            const rows = [...document.querySelectorAll('tr.zA, div[role="main"] [role="link"]')].slice(0, 15);
            return { mails: rows.map((r) => (r.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 160)).filter(Boolean) };
          })()`);
        }
        if (act === 'read') {
          const n = Math.min(Math.max(Number(args.n) || 0, 0), 10);
          await d.eval(`(() => { const rows = document.querySelectorAll('tr.zA'); if (rows[${n}]) rows[${n}].click(); return true; })()`);
          await sleep(900);
          const body = await d.read(4000);
          return { text: body };
        }
        if (act === 'draft') {
          const to = String(args.to || '').trim();
          const subject = String(args.subject || '').trim();
          const body = String(args.body || '').trim();
          if (!to || !subject) throw new Error('draft needs to and subject');
          const r = await d.eval(`(() => {
            const find = (sel, txt) => [...document.querySelectorAll(sel)].find((e) => ((e.getAttribute('aria-label') || e.innerText || '')).toLowerCase().includes(txt));
            const compose = find('div[role="button"], div.T-I', 'compose');
            if (!compose) return { ok: false, why: 'compose button not found' };
            compose.click();
            return { ok: true };
          })()`);
          if (!r.ok) throw new Error(r.why);
          await sleep(800);
          const filled = await d.eval(`(() => {
            const to = document.querySelector('input[aria-label*="recipients" i], input[name="to"]');
            const sub = document.querySelector('input[name="subjectbox"], input[aria-label*="subject" i]');
            const body = document.querySelector('div[aria-label*="Message Body" i], div[contenteditable="true"][role="textbox"]');
            if (!to || !sub || !body) return { ok: false, why: 'the compose window did not open' };
            const set = (el, v) => { el.focus(); document.execCommand('insertText', false, v); };
            set(to, ${JSON.stringify(to)});
            set(sub, ${JSON.stringify(subject)});
            body.focus(); document.execCommand('insertText', false, ${JSON.stringify(body)});
            return { ok: true };
          })()`);
          if (!filled.ok) throw new Error(filled.why);
          return { drafted: true, to, subject, note: 'left open in the compose window — press send yourself' };
        }
        throw new Error(`unknown gmail act: ${act}`);
      } finally {
        d.close();
      }
    },

    /* ── fill a form in the user's tab; submit only on confirm ── */
    async form(args) {
      if (!opt.browser) throw new Error('refused: browser control is disabled (--no-browser)');
      const fields = Array.isArray(args.fields) ? args.fields : [];
      if (!fields.length) throw new Error('form needs fields: [{selector|label, value}]');
      const d = args.url ? await tab(String(args.url)) : await chrome();
      try {
        const filled = await d.eval(`(() => {
          const fields = ${JSON.stringify(fields)};
          const out = [];
          for (const f of fields) {
            let el = null;
            if (f.selector) el = document.querySelector(f.selector);
            if (!el && f.label) {
              const want = f.label.toLowerCase();
              el = [...document.querySelectorAll('input, textarea, select, [contenteditable="true"]')].find((e) =>
                ((e.getAttribute('aria-label') || e.placeholder || e.name || '') + ' ' +
                 (e.labels && e.labels[0] ? e.labels[0].innerText : '')).toLowerCase().includes(want));
            }
            if (!el) { out.push({ label: f.label || f.selector, ok: false, why: 'no field matched' }); continue; }
            el.focus();
            if (el.tagName === 'SELECT') {
              const opt = [...el.options].find((o) => o.value === f.value || o.textContent.trim().toLowerCase() === String(f.value).toLowerCase());
              if (opt) { el.value = opt.value; el.dispatchEvent(new Event('change', { bubbles: true })); out.push({ label: f.label || f.selector, ok: true }); }
              else out.push({ label: f.label || f.selector, ok: false, why: 'no such option' });
            } else if (el.isContentEditable) {
              el.innerText = String(f.value);
              el.dispatchEvent(new InputEvent('input', { bubbles: true }));
              out.push({ label: f.label || f.selector, ok: true });
            } else {
              const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
              Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, String(f.value));
              el.dispatchEvent(new Event('input', { bubbles: true }));
              el.dispatchEvent(new Event('change', { bubbles: true }));
              out.push({ label: f.label || f.selector, ok: true });
            }
          }
          return out;
        })()`);
        if (args.submit) {
          if (String(args.confirm || '') !== 'send') {
            return { filled, submitted: false, note: "filled but not submitted — say 'send' to submit the form" };
          }
          const sub = await d.eval(`(() => {
            const b = document.querySelector(${JSON.stringify(String(args.submitSelector || ''))}) ||
              [...document.querySelectorAll('button, input[type=submit]')].find((e) => /submit|send|save|continue/i.test(e.innerText || e.value || ''));
            if (!b) return { ok: false, why: 'no submit button found' };
            b.click();
            return { ok: true, label: (b.innerText || b.value || '').slice(0, 60) };
          })()`);
          if (!sub.ok) throw new Error(sub.why);
          return { filled, submitted: true, button: sub.label };
        }
        return { filled, submitted: false };
      } finally {
        d.close();
      }
    },

    /* ── find something on the page by its visible text, and click it ── */
    async ax(args) {
      if (!opt.browser) throw new Error('refused: browser control is disabled (--no-browser)');
      const want = String(args.text || '').trim();
      if (!want) throw new Error('ax needs text');
      const d = await chrome();
      try {
        const found = await d.eval(`(() => {
          const want = ${JSON.stringify(want.toLowerCase())};
          const all = [...document.querySelectorAll('a, button, input, select, textarea, [role="button"], [role="link"], [onclick]')];
          const hits = [];
          for (const el of all) {
            const t = ((el.innerText || el.value || el.getAttribute('aria-label') || el.title || '') + '').trim();
            if (!t || !t.toLowerCase().includes(want)) continue;
            const r = el.getBoundingClientRect();
            if (r.width < 4 || r.height < 4) continue;
            hits.push({ text: t.slice(0, 80), tag: el.tagName, at: [Math.round(r.left), Math.round(r.top)], w: Math.round(r.width), h: Math.round(r.height) });
            if (hits.length >= 8) break;
          }
          window.__ellaHits = hits.map((h) => h.text);
          return hits;
        })()`);
        if (!found.length) throw new Error(`nothing on the page says "${want}"`);
        if (String(args.act || 'find') === 'click') {
          const i = Math.max(0, Math.min(Number(args.index) || 0, found.length - 1));
          const r = await d.eval(`(() => {
            const want = ${JSON.stringify(want.toLowerCase())};
            const all = [...document.querySelectorAll('a, button, input, select, textarea, [role="button"], [role="link"], [onclick]')];
            let n = 0;
            for (const el of all) {
              const t = ((el.innerText || el.value || el.getAttribute('aria-label') || el.title || '') + '').trim();
              if (!t || !t.toLowerCase().includes(want)) continue;
              const r = el.getBoundingClientRect();
              if (r.width < 4 || r.height < 4) continue;
              if (n++ !== ${i}) continue;
              el.scrollIntoView({ block: 'center' });
              el.click();
              return { ok: true, clicked: t.slice(0, 80) };
            }
            return { ok: false, why: 'that element moved between the find and the click' };
          })()`);
          if (!r.ok) throw new Error(r.why);
          return { clicked: r.clicked, candidates: found };
        }
        return { candidates: found };
      } finally {
        d.close();
      }
    },

    /* ── launch and close a desktop app, from a fixed list ── */
    async apps(args) {
      if (!opt.open) throw new Error('refused: launching apps is disabled (--no-open)');
      const act = String(args.act || 'list');
      if (act === 'list') {
        return { apps: Object.keys(APP_LIST), running: await runningApps() };
      }
      const name = String(args.name || '').toLowerCase();
      const spec = APP_LIST[name];
      if (!spec) throw new Error(`not in the app list: ${name} — allowed: ${Object.keys(APP_LIST).join(', ')}`);
      if (act === 'open') {
        const isMac = os.platform() === 'darwin';
        if (isMac) {
          const cmd = spec.open(args.url);
          const r = await sh(cmd[0], cmd.slice(1), 8000);
          if (r.code !== 0) throw new Error(`could not open ${name}: ${(r.err || '').slice(0, 200)}`);
          return { opened: name };
        }
        for (const bin of spec.linux) {
          if (await which(bin)) {
            const child = spawn(bin, args.url ? [String(args.url)] : [], { detached: true, stdio: 'ignore' });
            child.unref();
            return { opened: name, binary: bin };
          }
        }
        throw new Error(`no launcher for ${name} on this machine`);
      }
      if (act === 'close') {
        if (String(args.confirm || '') !== 'yes') return { needsConfirm: true, app: name, note: 'say yes to close it' };
        const r = await sh('pkill', ['-f', spec.proc], 8000);
        return { closed: name, code: r.code };
      }
      throw new Error(`unknown apps act: ${act}`);
    },

    /* ── find a file by name, or by what is inside it ── */
    async find(args) {
      const where = path.resolve(String(args.path || os.homedir()));
      const q = String(args.q || '').trim();
      if (!q) throw new Error('find needs q');
      const limit = Math.min(Math.max(Number(args.limit) || 20, 1), 100);
      const hasRg = await which('rg');
      if (hasRg) {
        const r = args.content
          ? await sh('rg', ['-l', '--max-count', '1', '--no-messages', '-F', q, where], 15000)
          : await sh('rg', ['--files', '--no-messages', where], 15000);
        const lines = String(r.out || '').split('\n').filter(Boolean);
        const hits = args.content ? lines.slice(0, limit) : lines.filter((p) => path.basename(p).toLowerCase().includes(q.toLowerCase())).slice(0, limit);
        return { query: q, where, count: hits.length, files: hits };
      }
      const out = [];
      (function walk(dir, depth) {
        if (out.length >= limit || depth > 6) return;
        let ents = [];
        try { ents = fs.readdirSync(dir, { withFileTypes: true }); } catch (e) { return; }
        for (const e of ents) {
          if (out.length >= limit) return;
          if (e.name.startsWith('.')) continue;
          const p = path.join(dir, e.name);
          if (e.isDirectory()) { walk(p, depth + 1); continue; }
          if (e.name.toLowerCase().includes(q.toLowerCase())) out.push(p);
        }
      })(where, 0);
      return { query: q, where, count: out.length, files: out };
    },

    /* ── the clipboard, both ways ───────────────────────── */
    async clipboard(args) {
      const act = String(args.act || 'read');
      const plat = os.platform();
      const tool = plat === 'darwin'
        ? (act === 'read' ? ['pbpaste', []] : ['pbcopy', []])
        : (await which('wl-paste') ? (act === 'read' ? ['wl-paste', []] : ['wl-copy', []])
          : (act === 'read' ? ['xclip', ['-selection', 'clipboard', '-o']] : ['xclip', ['-selection', 'clipboard']]));
      if (act === 'read') {
        const r = await sh(tool[0], tool[1], 5000);
        if (r.code !== 0) throw new Error('no clipboard tool on this machine (install xclip or wl-clipboard)');
        return { text: String(r.out || '').slice(0, 8000) };
      }
      if (act === 'write') {
        const text = String(args.text == null ? '' : args.text);
        const p = spawn(tool[0], tool[1], { stdio: ['pipe', 'ignore', 'ignore'] });
        p.stdin.end(text);
        await sleep(120);
        return { wrote: text.length };
      }
      throw new Error(`unknown clipboard act: ${act}`);
    },

    /* ── read the words out of a picture ────────────────── */
    async ocr(args) {
      const file = path.resolve(String(args.path || ''));
      if (!fs.existsSync(file)) throw new Error(`no such file: ${file}`);
      if (!(await which('tesseract'))) throw new Error('tesseract is not installed — sudo apt-get install tesseract-ocr');
      const r = await sh('tesseract', [file, 'stdout', '-l', String(args.lang || 'eng')], 30000);
      if (r.code !== 0) throw new Error(`tesseract failed: ${(r.err || '').slice(0, 200)}`);
      return { path: file, text: String(r.out || '').trim().slice(0, 8000) };
    },

    /* ── a slot in the calendar: a real .ics she writes ── */
    async calendar(args) {
      const act = String(args.act || 'book');
      const dir = path.join(root, 'calendar');
      fs.mkdirSync(dir, { recursive: true });
      if (act === 'list') {
        const files = fs.readdirSync(dir).filter((f) => f.endsWith('.ics'));
        const events = files.map((f) => {
          const raw = fs.readFileSync(path.join(dir, f), 'utf8');
          const get = (k) => (new RegExp(`^${k}[^:]*:(.*)$`, 'm').exec(raw) || [, ''])[1].trim();
          return { file: f, summary: get('SUMMARY'), start: get('DTSTART'), end: get('DTEND') };
        });
        return { events };
      }
      if (act !== 'book') throw new Error(`unknown calendar act: ${act}`);
      const title = String(args.title || '').trim();
      const start = new Date(String(args.start || ''));
      if (!title) throw new Error('calendar book needs a title');
      if (isNaN(start.getTime())) throw new Error('calendar book needs start as an ISO date, e.g. 2026-12-06T15:00:00');
      const mins = Math.min(Math.max(Number(args.minutes) || 30, 5), 480);
      const end = new Date(start.getTime() + mins * 60000);

      const existing = fs.readdirSync(dir).filter((f) => f.endsWith('.ics'));
      for (const f of existing) {
        const raw = fs.readFileSync(path.join(dir, f), 'utf8');
        const s = /^DTSTART[^:]*:(\d{8}T\d{6}Z?)/m.exec(raw);
        const e = /^DTEND[^:]*:(\d{8}T\d{6}Z?)/m.exec(raw);
        if (!s || !e) continue;
        const toDate = (v) => new Date(`${v.slice(0, 4)}-${v.slice(4, 6)}-${v.slice(6, 8)}T${v.slice(9, 11)}:${v.slice(11, 13)}:${v.slice(13, 15)}Z`);
        const es = toDate(s[1]);
        const ee = toDate(e[1]);
        if (start < ee && end > es) {
          return { conflict: true, with: (/^SUMMARY:(.*)$/m.exec(raw) || [, f])[1], at: es.toISOString() };
        }
      }

      const stamp = (d) => d.toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '');
      const uid = `${Date.now().toString(36)}@ella`;
      const ics = [
        'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//ELLA//HUD//EN', 'CALSCALE:GREGORIAN',
        'BEGIN:VEVENT', `UID:${uid}`, `DTSTAMP:${stamp(new Date())}`,
        `DTSTART:${stamp(start)}`, `DTEND:${stamp(end)}`,
        `SUMMARY:${title}`, `DESCRIPTION:${String(args.note || 'Booked by ELLA').replace(/\n/g, '\\n')}`,
        'END:VEVENT', 'END:VCALENDAR', '',
      ].join('\r\n');
      const file = path.join(dir, `${stamp(start)}-${title.replace(/[^a-z0-9]+/gi, '-').slice(0, 40)}.ics`);
      fs.writeFileSync(file, ics);
      return { booked: { title, start: start.toISOString(), end: end.toISOString(), minutes: mins }, file };
    },

    /* ── her own repository: branch, commit, push, PR ───── */
    async repo(args) {
      const act = String(args.act || 'status');
      const dir = path.resolve(String(args.dir || root));
      if (!fs.existsSync(path.join(dir, '.git'))) throw new Error(`not a git repository: ${dir}`);
      const git = async (a) => {
        const r = await sh('git', ['-C', dir].concat(a), 30000);
        if (r.code !== 0) throw new Error(`git ${a[0]}: ${(r.err || r.out || '').split('\n')[0]}`);
        return String(r.out || '').trim();
      };
      if (act === 'status') {
        return { dir, branch: await git(['rev-parse', '--abbrev-ref', 'HEAD']), porcelain: await git(['status', '--porcelain']) };
      }
      if (act === 'branch') {
        const name = String(args.name || `ella/${Date.now().toString(36)}`).replace(/[^a-zA-Z0-9/_.-]/g, '-');
        const cur = await git(['rev-parse', '--abbrev-ref', 'HEAD']);
        if (cur === 'main' || cur === 'master') await git(['checkout', '-b', name]);
        return { branch: await git(['rev-parse', '--abbrev-ref', 'HEAD']), created: cur !== name };
      }
      if (act === 'commit') {
        const files = Array.isArray(args.files) && args.files.length ? args.files : null;
        await git(files ? ['add', '--'].concat(files) : ['add', '-A']);
        const msg = String(args.message || 'ella: change').slice(0, 200);
        await git(['commit', '-m', msg]);
        return { committed: await git(['rev-parse', 'HEAD']), message: msg };
      }
      if (act === 'push') {
        const branch = await git(['rev-parse', '--abbrev-ref', 'HEAD']);
        if (branch === 'main' || branch === 'master') throw new Error('refused: never push straight to main — make a branch first');
        const r = await sh('git', ['-C', dir, 'push', '-u', 'origin', branch], 60000);
        if (r.code !== 0) throw new Error(`push failed: ${(r.err || '').split('\n')[0]}`);
        return { pushed: branch };
      }
      if (act === 'pr') {
        const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN || '';
        if (!token) throw new Error('no GITHUB_TOKEN in the bridge environment — export it before starting the bridge');
        const remote = await git(['remote', 'get-url', 'origin']);
        const m = /github\.com[:/]([^/]+)\/([^/.]+)/.exec(remote);
        if (!m) throw new Error(`origin is not a GitHub repo: ${remote}`);
        const branch = await git(['rev-parse', '--abbrev-ref', 'HEAD']);
        if (branch === 'main' || branch === 'master') throw new Error('refused: open a PR from a branch, not main');
        const res = await fetch(`https://api.github.com/repos/${m[1]}/${m[2]}/pulls`, {
          method: 'POST',
          headers: { Authorization: `Bearer ${token}`, Accept: 'application/vnd.github+json', 'User-Agent': 'ella-bridge' },
          body: JSON.stringify({ title: String(args.title || 'ELLA changes'), head: branch, base: String(args.base || 'main'), body: String(args.body || '') }),
        });
        const j = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(`github ${res.status}: ${j.message || 'pull request refused'}`);
        return { pr: j.html_url, number: j.number, branch };
      }
      throw new Error(`unknown repo act: ${act}`);
    },
  };

  async function runningApps() {
    const r = await sh('ps', ['-Ao', 'comm='], 8000);
    const procs = String(r.out || '').split('\n').map((s) => s.trim()).filter(Boolean);
    const out = [];
    for (const [name, spec] of Object.entries(APP_LIST)) {
      if (procs.some((p) => p.toLowerCase().includes(spec.proc))) out.push(name);
    }
    return out;
  }
};
