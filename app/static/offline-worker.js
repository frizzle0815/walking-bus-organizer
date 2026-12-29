// Flask liefert menuCache mit der Version und den erlaubten Pfaden.
// Der Push-Worker unter /static/ und seine Abonnements bleiben unabhängig.
const prefix = 'walking-bus-menu-';
const cacheName = prefix + menuCache.version;
const fallback = '/static/offline.html';
const legacyCache = 'walking-bus-offline';

async function upgradeLegacyDashboard() {
    // v1.07b lädt bei controllerchange neu, kennt aber ACTIVATE_MENU noch nicht.
    // Nur beim Update der alten Registrierung ohne ?v= einmalig übernehmen.
    const legacyURL = self.location.origin + '/offline-worker.js';
    if (self.location.href !== legacyURL || self.registration.active?.scriptURL !== legacyURL ||
        !await caches.has(legacyCache)) return;
    const windows = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    if (windows.length === 1 && new URL(windows[0].url).pathname === '/') {
        await self.skipWaiting();
    }
}

async function loadShell(path, cache) {
    const response = await fetch(path, {
        credentials: 'omit', cache: 'no-store', redirect: 'error', priority: 'low',
        headers: {'X-WB-Shell': menuCache.version}
    });
    if (response.status !== 200 || response.redirected ||
        response.headers.get('X-WB-Shell') !== menuCache.version ||
        !response.headers.get('Content-Type')?.startsWith('text/html') ||
        response.headers.get('Cache-Control')?.includes('no-store')) return null;
    await cache.put(path, response.clone());
    return response;
}

self.addEventListener('install', event => {
    event.waitUntil((async () => {
        const cache = await caches.open(cacheName);
        await cache.add(new Request(fallback, {cache: 'reload'}));
        // Versionsgebundene Dateien im HTTP-Cache vorwärmen. Fehler bei
        // einzelnen Seiten dürfen die Offline-Ansicht nicht blockieren.
        await Promise.allSettled([
            ...menuCache.pages.map(path => loadShell(path, cache)),
            ...menuCache.assets.map(async path => {
                const response = await fetch(path, {priority: 'low'});
                await response.arrayBuffer();
            })
        ]);
        await upgradeLegacyDashboard();
    })());
});

self.addEventListener('message', event => {
    if (event.data?.type === 'MENU_VERSION') {
        event.ports[0]?.postMessage({version: menuCache.version});
    }
    if (event.data?.type === 'ACTIVATE_MENU') {
        // Andere offene Fenster können noch die alte App ausführen.
        event.waitUntil((async () => {
            const windows = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
            if (windows.every(client => client.id === event.source.id)) await self.skipWaiting();
        })());
    }
});

self.addEventListener('activate', event => {
    event.waitUntil(caches.keys().then(keys => Promise.all(keys
        .filter(key => key === legacyCache || (key.startsWith(prefix) && key !== cacheName))
        .map(key => caches.delete(key)))));
});

async function navigate(request, path, useShell) {
    if (useShell && self.navigator.onLine !== false) {
        try {
            const cache = await caches.open(cacheName);
            const shell = await cache.match(path);
            if (shell && (path !== '/calendar' || Number(shell.headers.get('X-WB-Expires')) > Date.now())) {
                return shell;
            }
            const fresh = await loadShell(path, cache);
            if (fresh) return fresh;
        } catch { /* Bei Speicherfehlern normal navigieren. */ }
    }
    try {
        return await fetch(request);
    } catch (error) {
        const offline = await caches.match(fallback, {cacheName});
        if (offline) return offline;
        throw error;
    }
}

self.addEventListener('fetch', event => {
    const request = event.request;
    if (request.mode !== 'navigate' || request.method !== 'GET') return;
    const url = new URL(request.url);
    if (url.origin !== self.location.origin) return;
    const path = url.pathname;
    const menuPage = menuCache.pages.includes(path);
    if (!menuPage && !path.startsWith('/pwa-login/')) return;
    // Direkte Starts, Neuladen und Anmeldelinks gehen immer zum Server.
    const from = request.referrer && new URL(request.referrer);
    const fromMenu = from?.origin === self.location.origin &&
        (menuCache.pages.includes(from.pathname) || from.pathname === '/notifications');
    const useShell = menuPage && !url.search && fromMenu &&
        request.cache !== 'reload' && request.cache !== 'no-cache';
    event.respondWith(navigate(request, path, useShell));
});
