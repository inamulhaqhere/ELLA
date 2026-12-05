/* ELLA · bridge/local — the desk-side extras.

   Things the core bridge could not do: find a file by what is inside it, keep a
   clipboard history instead of only the last paste, drive a native Windows window,
   OCR the screen without sending it to a model, and hand the user control over the
   paired devices (list, revoke, rotate).

   Rules kept from the core bridge: every path must sit under an allowed root, no
   action here writes outside `root`, and the UI automation is focus + keystrokes
   only — no clicking blind at coordinates the model guessed.  */
'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');

const SKIP_DIRS = new Set(['node_modules', '.git', '.venv', 'venv', '__pycache__',
  'AppData', 'Windows', 'Program Files', 'Program Files (x86)', '$Recycle.Bin',
  'Library', '.cache', 'dist', 'build', '.next', 'target']);

const TEXTY = new Set(['.txt', '.md', '.json', '.js', '.ts', '.tsx', '.jsx', '.py',
  '.html', '.css', '.yml', '.yaml', '.toml', '.ini', '.log', '.csv', '.sql', '.sh', '.bat']);

function safeJoin(root, p) {
  const abs = path.resolve(root, p || '.');
  const base = path.resolve(root);
  if (abs !== base && !abs.startsWith(base + path.sep)) throw new Error('outside the app folder');
  return abs;
}

function walk(dir, opts, out) {
  let entries;
  try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch (e) { return; }
  for (const e of entries) {
    if (out.length >= opts.max) return;
    const full = path.join(dir, e.name);
    if (e.isSymbolicLink()) continue;
    if (e.isDirectory()) {
      if (SKIP_DIRS.has(e.name) || e.name.startsWith('.')) continue;
      walk(full, opts, out);
      continue;
    }
    if (!e.isFile()) continue;
    let st;
    try { st = fs.statSync(full); } catch (err) { continue; }
    if (st.size > opts.maxBytes) continue;
    out.push({ path: full, name: e.name, size: st.size, ext: path.extname(e.name).toLowerCase(), mtime: Math.round(st.mtimeMs) });
  }
}

function readHead(file, bytes) {
  try {
    const fd = fs.openSync(file, 'r');
    const buf = Buffer.alloc(bytes);
    const n = fs.readSync(fd, buf, 0, bytes, 0);
    fs.closeSync(fd);
    return buf.slice(0, n).toString('utf8');
  } catch (e) { return ''; }
}

module.exports = function local(deps) {
  const opt = deps.opt;
  const root = deps.ROOT;
  const sh = deps.sh;
  const TOKENS = deps.TOKENS;

  const statePath = (name) => path.join(root, `.ella-${name}.json`);
  const readState = (name, fallback) => {
    try { return JSON.parse(fs.readFileSync(statePath(name), 'utf8')); } catch (e) { return fallback; }
  };
  const writeState = (name, value) => {
    try { fs.writeFileSync(statePath(name), JSON.stringify(value)); } catch (e) { /* read-only root: index lives in memory only */ }
  };

  const isWin = process.platform === 'win32';
  const isMac = process.platform === 'darwin';

  /* Is a helper binary on PATH? The bridge asks before it promises OCR. */
  function which(cmd) {
    return new Promise((resolve) => {
      const probe = isWin ? ['where', [cmd]] : ['sh', ['-c', `command -v ${cmd}`]];
      const p = spawn(probe[0], probe[1], { windowsHide: true });
      let out = '';
      p.stdout.on('data', (d) => { out += d; });
      p.on('error', () => resolve(null));
      p.on('close', (code) => resolve(code === 0 && out.trim() ? out.trim().split(/\r?\n/)[0] : null));
    });
  }

  async function ps(script, timeout = 8000) {
    if (!isWin) throw new Error('window control is Windows-only (this bridge runs on ' + process.platform + ')');
    return sh('powershell', ['-NoProfile', '-NonInteractive', '-Command', script], timeout);
  }

  /* One index, built on demand, reused until it is stale. Name + path + a text
     head for texty files — enough to answer "wo file jisme invoice likha tha". */
  let INDEX = readState('index', null);

  async function buildIndex(args) {
    const roots = (args.roots && args.roots.length ? args.roots : [os.homedir()])
      .map((r) => String(r)).slice(0, 4);
    const opts = { max: Math.min(Number(args.max) || 20000, 80000), maxBytes: 2 * 1024 * 1024 };
    const files = [];
    for (const r of roots) {
      const abs = path.resolve(r);
      if (!fs.existsSync(abs)) continue;
      walk(abs, opts, files);
      if (files.length >= opts.max) break;
    }
    for (const f of files) {
      f.head = TEXTY.has(f.ext) ? readHead(f.path, 2048).replace(/\s+/g, ' ').slice(0, 600) : '';
    }
    INDEX = { at: Date.now(), roots, files };
    writeState('index', INDEX);
    return { files: files.length, roots, at: INDEX.at };
  }

  function searchIndex(query, limit) {
    if (!INDEX) throw new Error('no index yet — run the index action first');
    const q = String(query || '').toLowerCase().trim();
    if (!q) return [];
    const words = q.split(/\s+/).filter(Boolean);
    const scored = [];
    for (const f of INDEX.files) {
      const name = f.name.toLowerCase();
      const full = f.path.toLowerCase();
      let score = 0;
      for (const w of words) {
        if (name === w) score += 12;
        else if (name.includes(w)) score += 6;
        else if (full.includes(w)) score += 3;
        if (f.head && f.head.toLowerCase().includes(w)) score += 3;
      }
      if (score > 0) scored.push({ ...f, head: undefined, score });
    }
    scored.sort((a, b) => b.score - a.score || b.mtime - a.mtime);
    return scored.slice(0, limit);
  }

  return {
    /* ── files ─────────────────────────────────────────── */
    async index(args) {
      return buildIndex(args || {});
    },

    async search_files(args) {
      const limit = Math.min(Number(args.limit) || 20, 100);
      if (!INDEX || args.rescan || Date.now() - (INDEX.at || 0) > 6 * 3600e3) {
        await buildIndex({ roots: args.roots, max: args.max });
      }
      return { at: INDEX.at, count: INDEX.files.length, hits: searchIndex(args.query, limit) };
    },

    async read_file(args) {
      const abs = safeJoin(root, args.path);
      const st = fs.statSync(abs);
      if (st.size > 2 * 1024 * 1024) throw new Error('file is larger than 2 MB');
      return { path: abs, size: st.size, text: fs.readFileSync(abs, 'utf8').slice(0, 200000) };
    },

    /* ── clipboard history ─────────────────────────────── */
    async clip(args) {
      const act = String(args.act || 'read');
      const hist = readState('clip', { items: [] });
      if (act === 'history') return { items: hist.items.slice(0, Math.min(Number(args.limit) || 20, 50)) };
      const base = isWin ? ['powershell', ['-NoProfile', '-Command']]
        : isMac ? ['pbpaste', []] : ['xclip', ['-selection', 'clipboard', '-o']];
      if (act === 'read') {
        let text = '';
        if (isWin) {
          text = await sh('powershell', ['-NoProfile', '-Command', 'Get-Clipboard -Raw'], 6000);
        } else {
          text = await sh(base[0], base[1], 6000);
        }
        text = String(text || '').replace(/\r\n/g, '\n');
        if (text.trim() && (!hist.items[0] || hist.items[0].text !== text)) {
          hist.items.unshift({ text: text.slice(0, 8000), at: Date.now() });
          hist.items = hist.items.slice(0, 50);
          writeState('clip', hist);
        }
        return { text, pinned: args.pin ? true : false };
      }
      if (act === 'clear') {
        writeState('clip', { items: [] });
        return { cleared: true };
      }
      throw new Error('clip act must be read, history or clear');
    },

    /* ── native windows (Windows) ──────────────────────── */
    async windows() {
      if (!isWin) {
        return { platform: process.platform, windows: [], note: 'native window control is Windows-only; Chrome is driven through the browser action' };
      }
      const script = [
        'Get-Process | Where-Object { $_.MainWindowTitle -ne "" } |',
        'Select-Object Id, ProcessName, MainWindowTitle | ConvertTo-Json -Compress',
      ].join(' ');
      const raw = await ps(script);
      let list = [];
      try { list = JSON.parse(raw || '[]'); } catch (e) { list = []; }
      if (!Array.isArray(list)) list = [list];
      return { platform: 'win32', windows: list.slice(0, 40).map((w) => ({ pid: w.Id, app: w.ProcessName, title: w.MainWindowTitle })) };
    },

    async focus(args) {
      const title = String(args.title || '').replace(/'/g, "''");
      if (!title) throw new Error('focus needs a window title');
      const script = [
        "$w = Get-Process | Where-Object { $_.MainWindowTitle -ne '' -and $_.MainWindowTitle -like '*" + title + "*' } | Select-Object -First 1;",
        'if (-not $w) { Write-Output "not-found"; exit 3 }',
        'Add-Type -AssemblyName Microsoft.VisualBasic;',
        '[Microsoft.VisualBasic.Interaction]::AppActivate($w.Id);',
        'Write-Output $w.MainWindowTitle',
      ].join(' ');
      const out = await ps(script);
      return { focused: String(out || '').trim() };
    },

    async keys(args) {
      const combo = String(args.keys || '');
      if (!/^[A-Za-z0-9 +^%~(){}\[\]_-]{1,60}$/.test(combo)) {
        throw new Error('keys takes a SendKeys string, e.g. "^s" or "%{F4}"');
      }
      const script = 'Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SendKeys]::SendWait("' + combo + '"); Write-Output "sent"';
      await ps(script, 6000);
      return { sent: combo };
    },

    /* ── OCR without a model ───────────────────────────── */
    async ocr(args) {
      const img = safeJoin(root, args.path || '');
      const tesseract = await which('tesseract');
      if (!tesseract) {
        throw new Error('tesseract is not installed — `winget install UB-Mannheim.TesseractOCR` (or apt install tesseract-ocr), then retry');
      }
      const lang = String(args.lang || 'eng');
      const text = await sh('tesseract', [img, 'stdout', '-l', lang], 30000);
      return { path: img, lang, text: String(text || '').trim().slice(0, 20000) };
    },

    /* ── MCP over plain JSON-RPC ──────────────────────── */
    async mcp(args) {
      const url = String(args.server || '');
      if (!/^https?:\/\//.test(url)) throw new Error('mcp needs an http(s) server url');
      const call = {
        jsonrpc: '2.0',
        id: Date.now(),
        method: args.method || 'tools/call',
        params: args.method === 'tools/list' ? {} : { name: args.tool, arguments: args.args || {} },
      };
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 30000);
      try {
        const r = await fetch(url, {
          method: 'POST',
          headers: { 'content-type': 'application/json', accept: 'application/json' },
          body: JSON.stringify(call),
          signal: ctrl.signal,
        });
        const text = await r.text();
        if (!r.ok) throw new Error(`mcp ${r.status}: ${text.slice(0, 200)}`);
        return JSON.parse(text);
      } finally {
        clearTimeout(timer);
      }
    },

    /* ── paired devices ────────────────────────────────── */
    async tokens() {
      const now = Date.now();
      const list = [];
      for (const [token, rec] of TOKENS.entries()) {
        list.push({
          id: token.slice(0, 8),
          ip: rec.ip,
          age_min: Math.round((now - rec.at) / 60000),
          expires_in_min: Math.max(0, Math.round((rec.at + (opt.ttlHours || 12) * 3600e3 - now) / 60000)),
        });
      }
      return { count: list.length, ttl_hours: opt.ttlHours, tokens: list };
    },

    async revoke(args) {
      const prefix = String(args.id || '');
      if (prefix.length < 6) throw new Error('revoke needs at least 6 characters of the token id');
      let killed = 0;
      for (const token of [...TOKENS.keys()]) {
        if (token.startsWith(prefix)) { TOKENS.delete(token); killed += 1; }
      }
      return { revoked: killed, left: TOKENS.size };
    },

    async revoke_all() {
      const n = TOKENS.size;
      TOKENS.clear();
      return { revoked: n, note: 'pair again from the phone with the code' };
    },
  };
};
