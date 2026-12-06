/* ELLA · CDP — drive the user's own Chrome, with no dependencies.

   Chrome exposes a DevTools endpoint on --remote-debugging-port. From there it
   speaks WebSocket, so this file implements just enough of RFC 6455 to be a
   client (masked text frames, ping/pong, close) and then the handful of CDP
   methods that actually do work: list tabs, attach, navigate, read, click, type,
   press keys, screenshot.

   Nothing here decides what is allowed. The bridge does that, checks the audit
   and asks the person before a click that writes something. */
'use strict';

const net = require('net');
const http = require('http');
const crypto = require('crypto');

/* ── a tiny websocket client ─────────────────────────── */
function parseUrl(u) {
  const url = new URL(u);
  if (url.protocol !== 'ws:') throw new Error(`unsupported devtools url: ${url.protocol}`);
  return { host: url.hostname, port: Number(url.port || 80), path: url.pathname + (url.search || '') };
}

class WS {
  constructor(sock) {
    this.sock = sock;
    this.buf = Buffer.alloc(0);
    this.frag = [];
    this.onmessage = null;
    this.onclose = null;
    this.closed = false;
    sock.on('data', (d) => this._feed(d));
    sock.on('close', () => this._dead());
    sock.on('error', () => this._dead());
  }

  static connect(rawUrl, timeoutMs) {
    const { host, port, path } = parseUrl(rawUrl);
    return new Promise((resolve, reject) => {
      const sock = net.connect({ host, port });
      const key = crypto.randomBytes(16).toString('base64');
      let handshook = false;
      const timer = setTimeout(() => { try { sock.destroy(); } catch (e) { /* ignore */ } reject(new Error('devtools handshake timed out')); }, timeoutMs || 5000);
      sock.on('error', (e) => { clearTimeout(timer); reject(e); });
      sock.on('connect', () => {
        sock.write(
          `GET ${path} HTTP/1.1\r\n` +
          `Host: ${host}:${port}\r\n` +
          'Upgrade: websocket\r\n' +
          'Connection: Upgrade\r\n' +
          `Sec-WebSocket-Key: ${key}\r\n` +
          'Sec-WebSocket-Version: 13\r\n\r\n',
        );
      });
      let head = Buffer.alloc(0);
      const onData = (d) => {
        head = Buffer.concat([head, d]);
        const end = head.indexOf('\r\n\r\n');
        if (end < 0) return;
        const text = head.slice(0, end).toString('latin1');
        if (!/^HTTP\/1\.1 101/i.test(text)) {
          clearTimeout(timer);
          sock.removeListener('data', onData);
          sock.destroy();
          reject(new Error(`devtools refused the upgrade: ${text.split('\r\n')[0]}`));
          return;
        }
        const accept = /sec-websocket-accept:\s*(\S+)/i.exec(text);
        const want = crypto.createHash('sha1').update(key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
        if (accept && accept[1] !== want) {
          clearTimeout(timer);
          sock.destroy();
          reject(new Error('devtools handshake key mismatch'));
          return;
        }
        clearTimeout(timer);
        handshook = true;
        sock.removeListener('data', onData);
        const ws = new WS(sock);
        const rest = head.slice(end + 4);
        if (rest.length) ws._feed(rest);
        resolve(ws);
      };
      sock.on('data', onData);
      sock.once('close', () => { if (!handshook) { clearTimeout(timer); reject(new Error('devtools closed during handshake')); } });
    });
  }

  _dead() {
    if (this.closed) return;
    this.closed = true;
    if (this.onclose) this.onclose();
  }

  _feed(chunk) {
    this.buf = Buffer.concat([this.buf, chunk]);
    for (;;) {
      const b = this.buf;
      if (b.length < 2) return;
      const fin = (b[0] & 0x80) !== 0;
      const op = b[0] & 0x0f;
      const masked = (b[1] & 0x80) !== 0;
      let len = b[1] & 0x7f;
      let off = 2;
      if (len === 126) {
        if (b.length < 4) return;
        len = b.readUInt16BE(2);
        off = 4;
      } else if (len === 127) {
        if (b.length < 10) return;
        const big = b.readBigUInt64BE(2);
        if (big > 64n * 1024n * 1024n) { this.close(); return; }
        len = Number(big);
        off = 10;
      }
      let mask = null;
      if (masked) {
        if (b.length < off + 4) return;
        mask = b.slice(off, off + 4);
        off += 4;
      }
      if (b.length < off + len) return;
      let payload = b.slice(off, off + len);
      if (mask) {
        payload = Buffer.from(payload);
        for (let i = 0; i < payload.length; i++) payload[i] ^= mask[i % 4];
      }
      this.buf = b.slice(off + len);

      if (op === 0x8) { this.close(); return; }
      if (op === 0x9) { this._frame(0xA, payload); continue; }
      if (op === 0xA) continue;
      if (op === 0x0 || op === 0x1) {
        this.frag.push(payload);
        if (fin) {
          const full = Buffer.concat(this.frag);
          this.frag = [];
          const text = full.toString('utf8');
          if (this.onmessage) this.onmessage(text);
        }
      }
    }
  }

  _frame(op, payload) {
    if (this.closed) return;
    const mask = crypto.randomBytes(4);
    const len = payload.length;
    let head;
    if (len < 126) {
      head = Buffer.alloc(2);
      head[1] = 0x80 | len;
    } else if (len < 65536) {
      head = Buffer.alloc(4);
      head[1] = 0x80 | 126;
      head.writeUInt16BE(len, 2);
    } else {
      head = Buffer.alloc(10);
      head[1] = 0x80 | 127;
      head.writeBigUInt64BE(BigInt(len), 2);
    }
    head[0] = 0x80 | op;
    const body = Buffer.from(payload);
    for (let i = 0; i < body.length; i++) body[i] ^= mask[i % 4];
    this.sock.write(Buffer.concat([head, mask, body]));
  }

  send(text) { this._frame(0x1, Buffer.from(text, 'utf8')); }

  close() {
    if (this.closed) return;
    try { this._frame(0x8, Buffer.alloc(0)); } catch (e) { /* ignore */ }
    try { this.sock.destroy(); } catch (e) { /* ignore */ }
    this._dead();
  }
}

/* ── devtools over that socket ───────────────────────── */
function httpJson(url, timeoutMs) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, (res) => {
      let body = '';
      res.setEncoding('utf8');
      res.on('data', (d) => { if (body.length < 1e6) body += d; });
      res.on('end', () => {
        try { resolve(JSON.parse(body)); } catch (e) { reject(new Error(`devtools sent no json (${url})`)); }
      });
    });
    req.on('error', (e) => reject(new Error(`cannot reach Chrome at ${url}: ${e.message}`)));
    req.setTimeout(timeoutMs || 5000, () => req.destroy(new Error('devtools did not answer')));
  });
}

class Devtools {
  constructor(ws) {
    this.ws = ws;
    this.id = 0;
    this.pending = new Map();
    this.session = null;
    ws.onmessage = (text) => this._onMessage(text);
    ws.onclose = () => {
      for (const [, p] of this.pending) p.reject(new Error('Chrome closed the devtools connection'));
      this.pending.clear();
    };
  }

  static async attach(host, port) {
    const base = `http://${host || '127.0.0.1'}:${port || 9222}`;
    const info = await httpJson(`${base}/json/version`);
    if (!info.webSocketDebuggerUrl) throw new Error('Chrome is running but exposes no browser websocket — start it with --remote-debugging-port=9222');
    const ws = await WS.connect(info.webSocketDebuggerUrl);
    return new Devtools(ws);
  }

  _onMessage(text) {
    let msg;
    try { msg = JSON.parse(text); } catch (e) { return; }
    if (msg.id && this.pending.has(msg.id)) {
      const p = this.pending.get(msg.id);
      this.pending.delete(msg.id);
      if (msg.error) p.reject(new Error(msg.error.message || 'devtools error'));
      else p.resolve(msg.result || {});
    }
  }

  send(method, params, sessionId, timeoutMs) {
    const id = ++this.id;
    const payload = { id, method, params: params || {} };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`devtools did not answer ${method}`));
      }, timeoutMs || 15000);
      this.pending.set(id, {
        resolve: (v) => { clearTimeout(timer); resolve(v); },
        reject: (e) => { clearTimeout(timer); reject(e); },
      });
      try { this.ws.send(JSON.stringify(payload)); } catch (e) { clearTimeout(timer); this.pending.delete(id); reject(e); }
    });
  }

  async page() {
    if (this.session) return this.session;
    const { targetInfos } = await this.send('Target.getTargets');
    const pages = (targetInfos || []).filter((t) => t.type === 'page');
    let target = pages[0];
    if (!target) {
      const made = await this.send('Target.createTarget', { url: 'about:blank' });
      target = { targetId: made.targetId };
    }
    const { sessionId } = await this.send('Target.attachToTarget', { targetId: target.targetId, flatten: true });
    this.session = sessionId;
    return sessionId;
  }

  async tabs() {
    const { targetInfos } = await this.send('Target.getTargets');
    return (targetInfos || []).filter((t) => t.type === 'page').map((t) => ({ id: t.targetId, url: t.url, title: t.title }));
  }

  async goto(url) {
    const s = await this.page();
    await this.send('Page.enable', {}, s);
    const r = await this.send('Page.navigate', { url: String(url) }, s);
    if (r.errorText) throw new Error(`navigation failed: ${r.errorText}`);
    return { url: String(url), frameId: r.frameId || null };
  }

  async eval(expression, awaitPromise) {
    const s = await this.page();
    const r = await this.send('Runtime.evaluate', {
      expression: String(expression),
      returnByValue: true,
      awaitPromise: !!awaitPromise,
      userGesture: true,
    }, s);
    if (r.exceptionDetails) {
      const d = r.exceptionDetails;
      throw new Error(`page threw: ${(d.exception && d.exception.description) || d.text || 'unknown'}`);
    }
    return r.result ? r.result.value : undefined;
  }

  async read(limit) {
    const max = Math.min(Math.max(Number(limit) || 6000, 200), 40000);
    return this.eval(`(() => { const t = (document.body && document.body.innerText) || ''; return t.replace(/\\n{3,}/g, '\\n\\n').slice(0, ${max}); })()`);
  }

  async click(selector) {
    const sel = JSON.stringify(String(selector || ''));
    return this.eval(`(() => {
      const el = document.querySelector(${sel});
      if (!el) return { ok: false, why: 'no element for that selector' };
      el.scrollIntoView({ block: 'center' });
      const r = el.getBoundingClientRect();
      el.click();
      return { ok: true, tag: el.tagName, text: (el.innerText || el.value || '').slice(0, 80), at: [Math.round(r.left), Math.round(r.top)] };
    })()`);
  }

  async type(selector, text, submit) {
    const sel = JSON.stringify(String(selector || ''));
    const val = JSON.stringify(String(text == null ? '' : text));
    return this.eval(`(() => {
      const el = document.querySelector(${sel});
      if (!el) return { ok: false, why: 'no element for that selector' };
      el.focus();
      const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const set = Object.getOwnPropertyDescriptor(proto, 'value').set;
      set.call(el, ${val});
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      ${submit ? "if (el.form && el.form.requestSubmit) el.form.requestSubmit(); else if (el.form) el.form.submit();" : ''}
      return { ok: true, value: (el.value || '').slice(0, 120) };
    })()`);
  }

  async key(name) {
    const s = await this.page();
    const map = {
      Enter: { key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: '\r' },
      Tab: { key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 },
      Escape: { key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 },
      Backspace: { key: 'Backspace', code: 'Backspace', windowsVirtualKeyCode: 8 },
    };
    const k = map[String(name || 'Enter')] || map.Enter;
    await this.send('Input.dispatchKeyEvent', { type: 'keyDown', ...k }, s);
    await this.send('Input.dispatchKeyEvent', { type: 'keyUp', ...k }, s);
    return { pressed: k.key };
  }

  async shot(file, full) {
    const s = await this.page();
    let clip;
    if (full) {
      const m = await this.send('Page.getLayoutMetrics', {}, s);
      const size = m.cssContentSize || m.contentSize;
      if (size) clip = { x: 0, y: 0, width: Math.ceil(size.width), height: Math.ceil(size.height), scale: 1 };
    }
    const r = await this.send('Page.captureScreenshot', clip ? { format: 'png', captureBeyondViewport: true, clip } : { format: 'png' }, s);
    return { base64: r.data, file };
  }

  close() { this.ws.close(); }
}

module.exports = { Devtools, WS, httpJson };
