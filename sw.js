/* ELLA · service worker — offline shell only. The bridge and model calls always
   go to the network; nothing private is ever cached. */
'use strict';

const CACHE = 'ella-shell-v4';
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
  'js/brain.js',
  'js/recall.js',
  'js/bridge.js',
  'js/hands2.js',
  'js/tasks.js',
  'js/skills.js',
  'js/missions.js',
  'js/vendor/qrcode.js',
  'js/pair.js',
  'js/app.js',
  'js/desk.js',
  'js/upgrades.js',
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

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;      // models, bridge, fonts: straight to network
  if (url.port && url.port !== '80' && url.port !== '443' && url.port !== '3000') return;

  e.respondWith(
    caches.match(req).then((hit) => {
      const net = fetch(req).then((res) => {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {});
        }
        return res;
      }).catch(() => hit);
      return hit || net;
    })
  );
});
