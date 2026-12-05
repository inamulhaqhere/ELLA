#!/usr/bin/env node
/* ELLA · bridge — the hands. A zero-dependency local HTTP agent that lets the
   HUD (and your phone, on the same network) actually touch this machine.

   No package.json, no npm install: `node bridge/ella-bridge.js`.
   Every call needs a token minted from the 6-digit pairing code printed at start. */
'use strict';

const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');
const crypto = require('crypto');
const { spawn } = require('child_process');

const VERSION = '1.0.0';

/* ── options ─────────────────────────────────────────── */
function parseArgs(argv) {
  const o = {
    port: 7842,
    host: '127.0.0.1',
    code: '',
    root: path.join(os.homedir(), 'ella'),
    shell: true,
    write: true,
    writeAny: false,
    allowAny: false,
    open: true,
    web: true,
    browser: true,
    cdpPort: 9222,
    ttlHours: 24,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    const next = () => argv[++i];
    if (a === '--port') o.port = Number(next()) || o.port;
    else if (a === '--host') o.host = String(next());
    else if (a === '--lan') o.host = '0.0.0.0';
    else if (a === '--code') o.code = String(next());
    else if (a === '--root') o.root = path.resolve(String(next()));
    else if (a === '--no-shell') o.shell = false;
    else if (a === '--no-write') o.write = false;
    else if (a === '--write-any') o.writeAny = true;
    else if (a === '--allow-any') o.allowAny = true;
    else if (a === '--no-open') o.open = false;
    else if (a === '--no-web') o.web = false;
    else if (a === '--no-browser') o.browser = false;
    else if (a === '--cdp-port') o.cdpPort = Number(next()) || o.cdpPort;
    else if (a === '--help' || a === '-h') o.help = true;
  }
  if (!/^\d{6}$/.test(o.code)) o.code = String(Math.floor(100000 + Math.random() * 900000));
  return o;
}

const opt = parseArgs(process.argv.slice(2));

if (opt.help) {
  process.stdout.write([
    'ELLA bridge — local hands for the HUD',
    '',
    '  node bridge/ella-bridge.js [options]',
    '',
    '  --port 7842        port to listen on',
    '  --host <addr>      bind address (default 127.0.0.1)',
    '  --lan              bind 0.0.0.0 so your phone can reach it',
    '  --code <6 digits>  fixed pairing code (default random)',
    '  --root <dir>       the only folder she may write to',
    '  --no-shell         disable the shell action',
    '  --no-write         disable the write action',
    '  --write-any        allow writes anywhere (not recommended)',
    '  --allow-any        run any command, not just the allow-list',
    '  --no-open          disable launching apps and URLs',
    '  --no-web           disable internet search and fetch',
    '  --no-browser       disable driving Chrome over DevTools',
    '  --cdp-port 9222    Chrome debug port (start chrome with --remote-debugging-port=9222)',
    '',
  ].join('\n'));
  process.exit(0);
}

const ROOT = opt.root;
try { fs.mkdirSync(ROOT, { recursive: true }); } catch (e) { /* read-only root is fine */ }

/* ── pairing + tokens ────────────────────────────────── */
const TOKENS = new Map();   // token -> { at, ip }
const UNDO = new Map();     // id -> { kind, path, before, at }
const FAILS = new Map();    // ip -> { count, first }

function mint(ip) {
  const token = crypto.randomBytes(24).toString('hex');
  TOKENS.set(token, { at: Date.now(), ip });
  return token;
}

function tokenOk(token) {
  const rec = TOKENS.get(token);
  if (!rec) return false;
  if (Date.now() - rec.at > opt.ttlHours * 3600e3) { TOKENS.delete(token); return false; }
  return true;
}

function sameCode(given) {
  const a = Buffer.from(String(given || ''));
  const b = Buffer.from(opt.code);
  return a.length === b.length && crypto.timingSafeEqual(a, b);
}

function rateLimited(ip) {
  const rec = FAILS.get(ip);
  if (!rec) return false;
  if (Date.now() - rec.first > 60e3) { FAILS.delete(ip); return false; }
  return rec.count >= 6;
}

function noteFail(ip) {
  const rec = FAILS.get(ip);
  if (!rec || Date.now() - rec.first > 60e3) FAILS.set(ip, { count: 1, first: Date.now() });
  else rec.count++;
}

/* ── safety ──────────────────────────────────────────── */
const SECRET = /(^|\/)(\.ssh|\.aws|\.gnupg|\.password-store)(\/|$)|\.env(\.|$)|(^|\/)id_(rsa|ed25519|ecdsa)(\.|$)|\.(pem|key|p12|pfx)$/i;

const ALLOWED = new RegExp('^(' + [
  'ls', 'cat', 'head', 'tail', 'wc', 'file', 'stat', 'pwd', 'whoami', 'id', 'date', 'uname',
  'df', 'du', 'free', 'uptime', 'ps', 'top -bn1', 'lscpu', 'lsblk', 'ip a', 'nmcli', 'nproc',
  'git (status|log|diff|branch|show|remote|add|commit)', 'npm (run|test|ls|--version)',
  'node --version', 'python3? --version', 'pip3? list', 'echo', 'which', 'find \\.', 'rg ',
  'systemctl status', 'journalctl -n', 'curl -sI', 'hostname', 'env \\| grep -c',
].join('|') + ')');

const DESTRUCTIVE = /\b(rm\s+-[a-z]*[rf]|rm\s+--recursive|rm\s+\/|mkfs|dd\s+if=|shutdown|reboot|halt|poweroff|chmod\s+-R\s+777|:\s*\(\s*\)\s*\{|>\/dev\/|sudo|su\s+-|killall|pkill\s+-9)\b/i;

const APPS = new Set(['code', 'firefox', 'google-chrome', 'chromium', 'nautilus', 'gnome-terminal',
  'x-terminal-emulator', 'vlc', 'spotify', 'slack', 'notion', 'obsidian', 'gedit']);

function inRoot(p) {
  const r = path.resolve(p);
  const base = path.resolve(ROOT);
  return r === base || r.startsWith(base + path.sep);
}

function safeRead(p) {
  const r = path.resolve(p);
  if (SECRET.test(r)) throw new Error('refused: looks like a secret file');
  return r;
}

function stamp() {
  return new Date().toISOString().slice(11, 19);
}

function log(action, detail) {
  process.stdout.write(`[${stamp()}] ${action}  ${detail}\n`);
}

/* ── actions ─────────────────────────────────────────── */
function sh(cmd, args, timeoutMs) {
  return new Promise((resolve) => {
    const child = spawn(cmd, args, { cwd: os.homedir(), env: process.env });
    let out = '';
    let err = '';
    const timer = setTimeout(() => { try { child.kill('SIGKILL'); } catch (e) { /* ignore */ } }, timeoutMs || 20000);
    child.stdout.on('data', (d) => { if (out.length < 400000) out += d; });
    child.stderr.on('data', (d) => { if (err.length < 40000) err += d; });
    child.on('error', (e) => { clearTimeout(timer); resolve({ code: -1, out: '', err: e.message }); });
    child.on('close', (code) => { clearTimeout(timer); resolve({ code, out, err }); });
  });
}

/* ── internet, read-only and deliberately narrow ─────── */
function publicUrl(raw) {
  let u;
  try { u = new URL(String(raw)); } catch (e) { throw new Error('that is not a url'); }
  if (!/^https?:$/.test(u.protocol)) throw new Error('refused: only http(s) urls');
  const host = u.hostname.toLowerCase();
  if (host === 'localhost' || host.endsWith('.local') || host.endsWith('.internal') || host.endsWith('.home.arpa')) {
    throw new Error('refused: local addresses are not reachable through the web action');
  }
  if (host === '::1' || host === '[::1]' || host === '0.0.0.0') throw new Error('refused: loopback address');
  const v4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (v4) {
    const [a, b] = [Number(v4[1]), Number(v4[2])];
    const priv = a === 0 || a === 10 || a === 127
      || (a === 169 && b === 254) || (a === 192 && b === 168) || (a === 172 && b >= 16 && b <= 31);
    if (priv) throw new Error('refused: private address');
  }
  return u;
}

function fetchText(raw, opts) {
  const o = opts || {};
  const hops = o.hops || 0;
  const max = o.max || 200000;
  const u = publicUrl(raw);
  const lib = u.protocol === 'https:' ? require('https') : http;
  return new Promise((resolve, reject) => {
    const req = lib.get(u, {
      headers: {
        'user-agent': 'Mozilla/5.0 (compatible; ELLA-bridge/1.0; local assistant)',
        accept: 'text/html,application/xhtml+xml,application/json,text/plain;q=0.9,*/*;q=0.5',
        'accept-language': 'en,hi;q=0.8',
      },
    }, (res) => {
      if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location && hops < 4) {
        res.resume();
        resolve(fetchText(new URL(res.headers.location, u).toString(), { ...o, hops: hops + 1 }));
        return;
      }
      let body = '';
      res.setEncoding('utf8');
      res.on('data', (d) => { if (body.length < max) body += d; });
      res.on('end', () => resolve({ url: u.toString(), status: res.statusCode, type: String(res.headers['content-type'] || ''), body: body.slice(0, max) }));
    });
    req.on('error', (e) => reject(new Error(`fetch failed: ${e.message}`)));
    req.setTimeout(o.timeout || 12000, () => req.destroy(new Error('fetch timed out')));
  });
}

function stripTags(s) {
  return String(s)
    .replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#x27;|&#39;/g, "'")
    .replace(/\s+/g, ' ')
    .trim();
}

function htmlToText(html) {
  return stripTags(String(html).replace(/<\/(p|div|li|h[1-6]|tr)>/gi, '\n</$1>').replace(/<br\s*\/?>/gi, '\n'));
}

function titleOf(html) {
  const m = /<title[^>]*>([\s\S]*?)<\/title>/i.exec(String(html));
  return m ? stripTags(m[1]).slice(0, 200) : '';
}

function unwrap(href) {
  const s = String(href).replace(/&amp;/g, '&');
  const m = /[?&]uddg=([^&]+)/.exec(s);
  if (m) { try { return decodeURIComponent(m[1]); } catch (e) { return s; } }
  if (s.startsWith('//')) return `https:${s}`;
  return s;
}

function parseResults(html, limit) {
  const out = [];
  const link = /<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>([\s\S]*?)<\/a>/gi;
  const snippet = /class="[^"]*result__snippet[^"]*"[^>]*>([\s\S]*?)<\/a>/gi;
  const snippets = [];
  let sm;
  while ((sm = snippet.exec(html))) snippets.push(stripTags(sm[1]));
  let m;
  while ((m = link.exec(html)) && out.length < limit) {
    const url = unwrap(m[1]);
    const title = stripTags(m[2]);
    if (!url || !title) continue;
    out.push({ title, url, snippet: snippets[out.length] || '' });
  }
  return out;
}

/* ── a small line diff, so a patch can be read before it lands ── */
function lineDiff(before, after) {
  const A = String(before).split('\n');
  const B = String(after).split('\n');
  let start = 0;
  while (start < A.length && start < B.length && A[start] === B[start]) start++;
  let tail = 0;
  while (tail < A.length - start && tail < B.length - start && A[A.length - 1 - tail] === B[B.length - 1 - tail]) tail++;
  const ctx = 3;
  const from = Math.max(0, start - ctx);
  const out = [];
  for (let i = from; i < start; i++) out.push(`  ${A[i]}`);
  for (let i = start; i < A.length - tail; i++) out.push(`- ${A[i]}`);
  for (let i = start; i < B.length - tail; i++) out.push(`+ ${B[i]}`);
  const to = Math.min(A.length, A.length - tail + ctx);
  for (let i = A.length - tail; i < to; i++) out.push(`  ${A[i]}`);
  return out.join('\n');
}

const actions = {
  /* ── internet ───────────────────────────────────────── */
  async web(args) {
    if (!opt.web) throw new Error('refused: the web action is disabled (--no-web)');
    const act = String(args.act || 'search');
    if (act === 'search') {
      const q = String(args.q || '').trim();
      if (!q) throw new Error('search needs a query');
      const limit = Math.min(Math.max(Number(args.limit) || 6, 1), 12);
      const r = await fetchText(`https://html.duckduckgo.com/html/?q=${encodeURIComponent(q)}`, { max: 400000 });
      if (r.status !== 200) throw new Error(`search failed: HTTP ${r.status}`);
      return { query: q, results: parseResults(r.body, limit) };
    }
    if (act === 'fetch') {
      const r = await fetchText(String(args.url || ''), { max: Math.min(Math.max(Number(args.max) || 24000, 500), 120000) });
      const text = /json/.test(r.type) ? r.body : htmlToText(r.body);
      return { url: r.url, status: r.status, type: r.type, bytes: r.body.length, title: titleOf(r.body), text: text.slice(0, 24000) };
    }
    throw new Error(`unknown web act: ${act}`);
  },

  /* ── the user's own Chrome ──────────────────────────── */
  async browser(args) {
    if (!opt.browser) throw new Error('refused: browser control is disabled (--no-browser)');
    const act = String(args.act || 'tabs');
    let Devtools;
    try { ({ Devtools } = require('./cdp')); } catch (e) { throw new Error('bridge/cdp.js is missing next to the bridge'); }
    let d;
    try {
      d = await Devtools.attach(opt.host === '0.0.0.0' ? '127.0.0.1' : opt.host, opt.cdpPort);
    } catch (e) {
      throw new Error(`${e.message} — start Chrome with --remote-debugging-port=${opt.cdpPort} and keep a tab open`);
    }
    try {
      if (act === 'tabs') return { tabs: await d.tabs() };
      if (act === 'goto') {
        const url = String(args.url || '');
        if (!/^https?:\/\//i.test(url)) throw new Error('goto needs an http(s) url');
        return await d.goto(url);
      }
      if (act === 'read') return { text: await d.read(args.limit) };
      if (act === 'click') {
        const r = await d.click(args.selector);
        if (!r || !r.ok) throw new Error((r && r.why) || 'click failed');
        return r;
      }
      if (act === 'type') {
        const r = await d.type(args.selector, args.text, args.submit);
        if (!r || !r.ok) throw new Error((r && r.why) || 'type failed');
        return r;
      }
      if (act === 'key') return await d.key(args.key);
      if (act === 'shot') {
        const r = await d.shot('shot', !!args.full);
        const dir = path.join(ROOT, 'shots');
        fs.mkdirSync(dir, { recursive: true });
        const file = path.join(dir, `shot-${Date.now()}.png`);
        const bytes = Buffer.from(r.base64 || '', 'base64');
        fs.writeFileSync(file, bytes);
        return { path: file, bytes: bytes.length };
      }
      throw new Error(`unknown browser act: ${act}`);
    } finally {
      d.close();
    }
  },

  /* ── her own source ─────────────────────────────────── */
  async patch(args) {
    if (!opt.write) throw new Error('refused: write is disabled on this bridge');
    const p = path.resolve(String(args.path || ''));
    if (!opt.writeAny && !inRoot(p)) throw new Error(`refused: writes stay inside ${ROOT}`);
    if (SECRET.test(p)) throw new Error('refused: that looks like a secret file');
    const before = fs.existsSync(p) ? fs.readFileSync(p, 'utf8') : '';
    let after;
    if (args.text != null) {
      after = String(args.text);
    } else if (args.find != null) {
      const find = String(args.find);
      if (!before.includes(find)) throw new Error('that text is not in the file any more — re-read it first');
      after = before.replace(find, String(args.replace == null ? '' : args.replace));
    } else {
      throw new Error('patch needs either text, or find + replace');
    }
    const diff = lineDiff(before, after);
    if (String(args.act || 'preview') !== 'apply') {
      return { path: p, changed: before !== after, willCheck: /\.(js|mjs|cjs)$/.test(p), diff };
    }
    if (before === after) return { path: p, changed: false, diff: '' };
    const id = crypto.randomBytes(6).toString('hex');
    UNDO.set(id, { kind: 'patch', path: p, before, at: Date.now() });
    fs.mkdirSync(path.dirname(p), { recursive: true });
    fs.writeFileSync(p, after);
    if (/\.(js|mjs|cjs)$/.test(p)) {
      const r = await sh(process.execPath, ['--check', p], 10000);
      if (r.code !== 0) {
        fs.writeFileSync(p, before);
        UNDO.delete(id);
        throw new Error(`refused: that change would break the syntax, so it was rolled back — ${(r.err || '').split('\n')[0]}`);
      }
    }
    /* The test gate: a change that breaks the suite is not a change, it is a
       rollback in progress. Same undo record, so it is also reversible by hand. */
    let test = null;
    if (args.test) {
      test = await actions.shell({ command: String(args.test), cwd: path.dirname(p) });
      if (test.code !== 0) {
        fs.writeFileSync(p, before);
        UNDO.delete(id);
        const tail = String(test.out || test.err || '').trim().split('\n').slice(-12).join('\n');
        throw new Error(`rolled back: ${String(args.test)} failed (exit ${test.code})\n${tail}`);
      }
    }
    return { path: p, changed: true, undoId: id, diff, test: test ? { code: test.code, tail: String(test.out || '').trim().split('\n').slice(-6).join('\n') } : null };
  },

  status() {
    return {
      host: os.hostname(),
      platform: `${os.type()} ${os.release()} ${os.arch()}`,
      uptime: Math.round(os.uptime()),
      root: ROOT,
      capabilities: { read: true, write: opt.write, shell: opt.shell, open: opt.open, web: opt.web, browser: opt.browser },
      load: os.loadavg().map((n) => Math.round(n * 100) / 100),
      memory: { free: os.freemem(), total: os.totalmem() },
      version: VERSION,
    };
  },

  list(args) {
    const dir = safeRead(args.path || os.homedir());
    const entries = fs.readdirSync(dir, { withFileTypes: true }).slice(0, 300).map((d) => {
      let size = 0;
      try { size = d.isFile() ? fs.statSync(path.join(dir, d.name)).size : 0; } catch (e) { /* ignore */ }
      return { name: d.name, dir: d.isDirectory(), size };
    });
    return { path: dir, entries };
  },

  read(args) {
    const p = safeRead(args.path);
    const st = fs.statSync(p);
    if (st.isDirectory()) return actions.list(args);
    if (st.size > 1024 * 1024) throw new Error(`refused: ${st.size} bytes is too big to read in one go`);
    return { path: p, bytes: st.size, text: fs.readFileSync(p, 'utf8') };
  },

  write(args) {
    if (!opt.write) throw new Error('refused: write is disabled on this bridge');
    const p = path.resolve(args.path);
    if (!opt.writeAny && !inRoot(p)) throw new Error(`refused: writes stay inside ${ROOT}`);
    const before = fs.existsSync(p) ? fs.readFileSync(p, 'utf8') : null;
    fs.mkdirSync(path.dirname(p), { recursive: true });
    fs.writeFileSync(p, String(args.text == null ? '' : args.text));
    const id = crypto.randomBytes(6).toString('hex');
    UNDO.set(id, { kind: before === null ? 'create' : 'overwrite', path: p, before, at: Date.now() });
    if (UNDO.size > 40) UNDO.delete(UNDO.keys().next().value);
    return { path: p, created: before === null, undoId: id };
  },

  undo(args) {
    const rec = UNDO.get(args.id);
    if (!rec) throw new Error('nothing to undo for that id');
    if (rec.kind === 'create') {
      try { fs.unlinkSync(rec.path); } catch (e) { /* already gone */ }
    } else {
      fs.writeFileSync(rec.path, rec.before);
    }
    UNDO.delete(args.id);
    return { path: rec.path, restored: rec.kind === 'overwrite', removed: rec.kind === 'create' };
  },

  shell(args) {
    if (!opt.shell) throw new Error('refused: shell is disabled on this bridge');
    const command = String(args.command || '').trim();
    if (!command) throw new Error('shell needs a command');
    if (DESTRUCTIVE.test(command)) throw new Error(`refused: "${command.slice(0, 60)}" looks destructive`);
    if (!opt.allowAny && !ALLOWED.test(command)) {
      throw new Error(`refused: "${command.slice(0, 60)}" is not on the allow-list (start the bridge with --allow-any to change that)`);
    }
    const cwd = args.cwd && fs.existsSync(path.resolve(args.cwd)) ? path.resolve(args.cwd) : ROOT;
    return new Promise((resolve) => {
      const child = spawn('/bin/sh', ['-lc', command], { cwd, env: process.env });
      let out = '';
      let err = '';
      const timer = setTimeout(() => { try { child.kill('SIGKILL'); } catch (e) { /* ignore */ } }, 20000);
      child.stdout.on('data', (d) => { if (out.length < 200000) out += d; });
      child.stderr.on('data', (d) => { if (err.length < 40000) err += d; });
      child.on('error', (e) => { clearTimeout(timer); resolve({ code: -1, out: '', err: e.message }); });
      child.on('close', (code) => {
        clearTimeout(timer);
        resolve({ command, cwd, code, out: out.slice(0, 200000), err: err.slice(0, 20000) });
      });
    });
  },

  open(args) {
    if (!opt.open) throw new Error('refused: open is disabled on this bridge');
    const target = String(args.target || '').trim();
    if (!target) throw new Error('open needs a target');
    const isUrl = /^https?:\/\//i.test(target);
    const isApp = APPS.has(target);
    if (!isUrl && !isApp && !inRoot(target)) throw new Error('refused: open a URL, a known app, or a path inside the bridge root');
    const opener = process.platform === 'darwin' ? 'open' : (process.platform === 'win32' ? 'cmd' : 'xdg-open');
    const argv = process.platform === 'win32' ? ['/c', 'start', '', target] : [target];
    const child = spawn(opener, argv, { detached: true, stdio: 'ignore' });
    child.unref();
    return { opened: target };
  },

  async screenshot(args) {
    const dir = path.join(os.homedir(), '.ella', 'shots');
    fs.mkdirSync(dir, { recursive: true });
    const file = path.resolve(args.path || path.join(dir, `shot-${Date.now()}.png`));
    const tries = [
      ['gnome-screenshot', ['-f', file]],
      ['scrot', ['-o', file]],
      ['import', ['-window', 'root', file]],
      ['grim', [file]],
      ['screencapture', ['-x', file]],
    ];
    for (const pair of tries) {
      const cmd = pair[0];
      const argv = pair[1];
      const res = await sh(cmd, argv, 8000);
      if (res.code === 0 && fs.existsSync(file) && fs.statSync(file).size > 0) {
        return { path: file, bytes: fs.statSync(file).size };
      }
    }
    throw new Error('no screenshot tool found (install gnome-screenshot, scrot or grim)');
  },

  async notify(args) {
    const title = String(args.title || 'ELLA').slice(0, 80);
    const body = String(args.body || '').slice(0, 300);
    if (process.platform === 'darwin') {
      await sh('osascript', ['-e', `display notification ${JSON.stringify(body)} with title ${JSON.stringify(title)}`], 5000);
    } else {
      const res = await sh('notify-send', [title, body], 5000);
      if (res.code !== 0) throw new Error('notify-send is not installed');
    }
    return { shown: true };
  },
};

/* The second pair of hands lives in its own file: the signed-in sites, the
   desktop errands, and her own repository. Same token, same audit. */
Object.assign(actions, require('./extra.js')({ opt, ROOT, sh, inRoot }));
Object.assign(actions, require('./local.js')({ opt, ROOT, sh, TOKENS }));

/* ── http ────────────────────────────────────────────── */
function cors(req, res) {
  const origin = req.headers.origin;
  if (origin) res.setHeader('Access-Control-Allow-Origin', origin);
  else res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Headers', 'content-type, authorization');
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Private-Network', 'true');
  res.setHeader('Vary', 'Origin');
  res.setHeader('Cache-Control', 'no-store');
}

function send(res, code, body) {
  const text = typeof body === 'string' ? body : JSON.stringify(body);
  res.writeHead(code, { 'content-type': typeof body === 'string' ? 'text/html; charset=utf-8' : 'application/json' });
  res.end(text);
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on('data', (d) => {
      size += d.length;
      if (size > 2 * 1024 * 1024) { reject(new Error('body too large')); req.destroy(); return; }
      chunks.push(d);
    });
    req.on('end', () => {
      if (!chunks.length) return resolve({});
      try { resolve(JSON.parse(Buffer.concat(chunks).toString('utf8'))); } catch (e) { reject(new Error('bad json')); }
    });
    req.on('error', reject);
  });
}

function page() {
  const flag = (on) => (on ? 'on' : 'off');
  return `<!doctype html><meta charset="utf-8"><title>ELLA bridge</title>
<style>body{background:#05070c;color:#cfe9ff;font:14px/1.6 ui-monospace,monospace;padding:40px;max-width:640px}
b{color:#6ff0ff}h1{font-size:18px;letter-spacing:.2em}</style>
<h1>ELLA · BRIDGE</h1>
<p>running · v${VERSION} · ${os.hostname()}</p>
<p>root <b>${ROOT}</b></p>
<p>read <b>on</b> · write <b>${flag(opt.write)}</b> · shell <b>${flag(opt.shell)}</b> · open <b>${flag(opt.open)}</b></p>
<p>pairing needs the 6-digit code printed in the bridge terminal.</p>`;
}

const server = http.createServer(async (req, res) => {
  cors(req, res);
  const ip = (req.socket.remoteAddress || '').replace('::ffff:', '');
  const url = new URL(req.url, `http://${req.headers.host || 'localhost'}`);

  if (req.method === 'OPTIONS') { res.writeHead(204); res.end(); return; }

  if (req.method === 'GET' && url.pathname === '/') return send(res, 200, page());
  /* The HUD itself, served to the phone on the same LAN, so the phone gets the
     same hands instead of a second, weaker copy of her. */
  if (req.method === 'GET' && url.pathname.startsWith('/hud')) {
    const rel = decodeURIComponent(url.pathname.slice(4)) || '/index.html';
    const appDir = path.dirname(__dirname);
    const file = path.resolve(appDir, '.' + (rel === '/' ? '/index.html' : rel));
    if (!file.startsWith(appDir)) return send(res, 403, { ok: false, error: 'outside the app folder' });
    let body;
    try { body = fs.readFileSync(file); } catch (e) { return send(res, 404, { ok: false, error: 'not found' }); }
    const type = file.endsWith('.js') ? 'text/javascript'
      : file.endsWith('.css') ? 'text/css'
        : file.endsWith('.html') ? 'text/html'
          : file.endsWith('.json') || file.endsWith('.webmanifest') ? 'application/json'
            : file.endsWith('.svg') ? 'image/svg+xml'
              : file.endsWith('.png') ? 'image/png'
                : file.endsWith('.jpg') ? 'image/jpeg' : 'application/octet-stream';
    res.writeHead(200, { 'Content-Type': type, 'Cache-Control': 'no-store' });
    return res.end(body);
  }

  if (req.method === 'GET' && url.pathname === '/health') {
    return send(res, 200, {
      ok: true, name: 'ella-bridge', version: VERSION, host: os.hostname(),
      root: ROOT, pairRequired: true,
      capabilities: { read: true, write: opt.write, shell: opt.shell, open: opt.open, web: opt.web, browser: opt.browser },
    });
  }

  if (req.method !== 'POST') return send(res, 405, { ok: false, error: 'method not allowed' });

  let body;
  try { body = await readBody(req); } catch (e) { return send(res, 400, { ok: false, error: e.message }); }

  if (url.pathname === '/pair') {
    if (rateLimited(ip)) return send(res, 429, { ok: false, error: 'too many attempts, wait a minute' });
    if (!sameCode(body.code)) {
      noteFail(ip);
      log('pair.deny', `${ip} wrong code`);
      return send(res, 403, { ok: false, error: 'wrong code' });
    }
    FAILS.delete(ip);
    const token = mint(ip);
    log('pair.ok', ip);
    return send(res, 200, { ok: true, token, host: os.hostname(), root: ROOT });
  }

  if (url.pathname === '/action') {
    const token = String(body.token || (req.headers.authorization || '').replace(/^Bearer\s+/i, ''));
    if (!tokenOk(token)) return send(res, 401, { ok: false, error: 'not paired' });
    const action = String(body.action || '');
    const fn = actions[action];
    if (!fn) return send(res, 404, { ok: false, error: `unknown action ${action}` });
    try {
      const started = Date.now();
      const result = await fn(body.args || {});
      const ms = Date.now() - started;
      log(action, `${ms}ms`);
      return send(res, 200, { ok: true, action, ms, result });
    } catch (e) {
      log(`${action}.fail`, e.message);
      return send(res, 400, { ok: false, action, error: e.message });
    }
  }

  return send(res, 404, { ok: false, error: 'not found' });
});

/* Requiring this file (instead of running it) gives you the pure parts, so the
   search parser and the guards can be checked without opening a port. */
if (require.main !== module) {
  module.exports = { parseResults, publicUrl, htmlToText, lineDiff, stripTags, titleOf };
  return;
}

server.listen(opt.port, opt.host, () => {
  const ips = Object.values(os.networkInterfaces()).flat()
    .filter((n) => n && n.family === 'IPv4' && !n.internal).map((n) => n.address);
  process.stdout.write([
    '',
    '  ELLA · BRIDGE',
    `  listening   http://${opt.host}:${opt.port}`,
    opt.host === '0.0.0.0' && ips.length ? `  on your LAN ${ips.map((i) => `http://${i}:${opt.port}`).join('  ')}` : '',
    `  root        ${ROOT}`,
    `  write ${opt.write ? 'on' : 'off'} · shell ${opt.shell ? 'on' : 'off'} · open ${opt.open ? 'on' : 'off'}`,
    '',
    `  PAIRING CODE  ${opt.code}`,
    '',
    '  open the HUD → settings gear → HANDS, paste the address and this code.',
    '  ctrl-c to stop.',
    '',
  ].filter(Boolean).join('\n'));
});

process.on('SIGINT', () => {
  process.stdout.write('\n  bridge stopped.\n');
  process.exit(0);
});
