// Tabi's service worker: keeps the trip readable with no signal (abroad, on a plane).
// The app's files come from the cache straight away and are refreshed in the background. Data (the trip,
// places, bookings, costs) comes from the server when it answers within a few seconds, otherwise from the last
// copy. Changes need signal.
const VERSION = 'tabi-v5';
const SHELL = ['/', '/app.js', '/styles.css', '/suite.js', '/suite.css', '/manifest.webmanifest', '/icon-192.png', '/icon-512.png', '/vendor/leaflet/leaflet.js', '/vendor/leaflet/leaflet.css'];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).catch(() => {}).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== VERSION && k !== `${VERSION}-data`).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

function timeout(ms) { return new Promise((_, reject) => setTimeout(() => reject(new Error('slow')), ms)); }

async function networkFirst(req, cacheName, wait) {
  const cache = await caches.open(cacheName);
  try {
    const res = await Promise.race([fetch(req), timeout(wait)]);
    if (res.ok) cache.put(req, res.clone());
    return res;
  } catch {
    const hit = await cache.match(req, { ignoreVary: true });
    if (hit) return hit;
    return new Response(JSON.stringify({ error: 'You\'re offline.', offline: true }),
      { status: 503, headers: { 'Content-Type': 'application/json' } });
  }
}

async function staleWhileRevalidate(req) {
  const cache = await caches.open(VERSION);
  const hit = await cache.match(req, { ignoreSearch: req.url.includes('/app.js') || req.url.includes('/styles.css') });
  const fresh = fetch(req).then((res) => { if (res.ok) cache.put(req, res.clone()); return res; }).catch(() => hit);
  return hit || fresh;
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin) return;
  if (url.pathname === '/api/geocode' || url.pathname === '/api/update') return;  // live only
  if (url.pathname.startsWith('/api/')) {
    event.respondWith(networkFirst(req, `${VERSION}-data`, 5000));
    return;
  }
  if (req.mode === 'navigate') {
    // The page itself: fresh if possible (it may redirect to the login), otherwise the saved copy.
    event.respondWith(fetch(req).then((res) => {
      if (res.ok && !res.redirected && url.pathname === '/') caches.open(VERSION).then((c) => c.put('/', res.clone()));
      return res;
    }).catch(async () => (await caches.match('/')) || Response.error()));
    return;
  }
  event.respondWith(staleWhileRevalidate(req));
});
