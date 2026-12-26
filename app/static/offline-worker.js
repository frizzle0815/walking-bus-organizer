// Keep push subscriptions on the existing /static/ registration. Cache only
// the generic read-only fallback, never authenticated responses or PWA links.
const cacheName = 'walking-bus-offline';
const fallback = '/static/offline.html';
self.addEventListener('install', event => {
    event.waitUntil(caches.open(cacheName).then(cache => cache.add(fallback)));
});

self.addEventListener('fetch', event => {
    const url = new URL(event.request.url);
    if (event.request.mode !== 'navigate' || event.request.method !== 'GET' ||
        url.origin !== self.location.origin ||
        !(url.pathname === '/' || url.pathname.startsWith('/pwa-login/'))) return;
    event.respondWith(fetch(event.request).catch(() => caches.match(fallback)));
});
