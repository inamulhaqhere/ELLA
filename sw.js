/* ELLA · service worker — offline shell only. The bridge and model calls always
   go to the network; nothing private is ever cached. */
'use strict';

const CACHE = 'ella-shell-v6';
const SHELL = [
  './',
  'index.html',
  'css/app.css',
  'js/widgets.js',
  'js/telemetry.js',
  'js/voice.js',
  'js/realtime.js',
  'js/core.js',
  'js/core3d.js',
  'js/vision.js',
  'js/web.js',
  'js/brain.js',
  'js/recall.js',
  'js/bridge.js',
  'js/pc.js',
  'js/hands2.js',
  'js/tasks.js',
  'js/skills.js',
  'js/missions.js',
  'js/vendor/qrcode.js',
  'js/pair.js',
  'js/app.js',
  'js/desk.js',
  'js/upgrades.js',
  'js/evolve.js',
  'manifest.webmanifest',
  'icons/icon.svg',
  'icons/icon-192.png',
];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

/* Push: the server sends an empty tickle (no payload encryption needed), so the
   worker fetches what to show and raises a real notification from it. */
self.addEventListener('push', (event) => {
  event.waitUntil((async () => {
    let items = [];
    try {
      const r = await fetch('/api/push/pending', { cache: 'no-store' });
      items = (await r.json()).items || [];
    } catch (e) { items = []; }
    if (!items.length) {
      await self.registration.showNotification('ELLA', { body: 'Something needs you.', tag: 'ella' });
      return;
    }
    const shown = [];
    for (const n of items.slice(0, 5)) {
      shown.push(self.registration.showNotification(n.title || 'ELLA', {
        body: n.body || '',
        tag: n.tag || `ella-${n.id}`,
        icon: 'icons/icon-192.png',
        badge: 'icons/icon-192.png',
        data: { id: n.id },
        renotify: true,
      }));
    }
    await Promise.all(shown);
    try {
      await fetch('/api/push/ack', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ ids: items.map((n) => n.id) }),
      });
    } catch (e) { /* ack next time */ }
    const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    all.forEach((c) => c.postMessage({ type: 'push-pending' }));
  })());
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  event.waitUntil((async () => {
    const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const c of all) {
      if ('focus' in c) return c.focus();
    }
    if (self.clients.openWindow) return self.clients.openWindow('./');
    return undefined;
  })());
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;      // models, bridge, fonts: straight to network
  if (url.pathname.startsWith('/api/')) return;        // never cache state, spend or push queues
  if (url.port && url.port !== '80' && url.port !== '443' && url.port !== '3000') return;

  /* Network first: the cache is the offline copy, never the source of truth.
     Cache-first here meant every deploy kept serving the old app.js until the
     user cleared site data, so fixes never reached a browser that had loaded
     the page once. */
  e.respondWith((async () => {
    try {
      const res = await fetch(req, { cache: 'no-store' });
      if (res && res.ok) {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {});
      }
      return res;
    } catch (err) {
      const hit = await caches.match(req, { ignoreSearch: true });
      if (hit) return hit;
      if (req.mode === 'navigate') {
        const shell = await caches.match('index.html', { ignoreSearch: true });
        if (shell) return shell;
      }
      throw err;
    }
  })());
});
