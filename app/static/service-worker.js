const STATIC_CACHE = 'walking-bus-static-v1';

importScripts('/static/js/push-device.js');
const CACHE_VERSION = 'v41'; // Increment this when you update your service worker

const PUSH_ICON = '/static/icons/walkbus-192.png';
const PUSH_BADGE = '/static/icons/bus-simple-solid.png';
const URLS_TO_CACHE = [
    PUSH_ICON,
    PUSH_BADGE,
    '/static/icons/walkbus-512.png'
];

// Installation handler
self.addEventListener('install', (event) => {
    console.log('[SW] Install event triggered');
    event.waitUntil(
        Promise.all([
            caches.open(STATIC_CACHE).then(cache => {
                console.log('[SW] Caching static resources');
                // Ein fehlendes Symbol darf das Push-Update nicht blockieren.
                return Promise.allSettled(URLS_TO_CACHE.map(url => cache.add(url)));
            }),
            self.skipWaiting()
        ]).then(() => console.log('[SW] Installation complete'))
    );
});


self.addEventListener('activate', (event) => {
    event.waitUntil(
        Promise.all([
            self.clients.claim(),
            self.registration.navigationPreload?.enable(),
            checkAndRestoreSubscription()
        ])
    );
});


// Message handler for token storage and removal
self.addEventListener('message', (event) => {
    console.log('[SW] Received message event:', event.data?.type);

    switch (event.data?.type) {
        case 'CHECK_SUBSCRIPTION':
            // Execute subscription check and send result back through MessageChannel
            event.waitUntil(
                checkAndRestoreSubscription().then(hasSubscription => {
                    // Send result back through the provided MessageChannel port
                    event.ports[0].postMessage({
                        type: 'SUBSCRIPTION_STATUS',
                        hasSubscription: hasSubscription
                    });
                })
            );
            break;
        
        case 'CHECK_VERSION':
            // New version check case
            event.ports[0].postMessage({
                type: 'VERSION_INFO',
                version: CACHE_VERSION
            });
            break;

        case 'SKIP_WAITING':
            console.log('[SW] Skip waiting command received');
            self.skipWaiting();
            break;

        default:
            console.log('[SW] Unknown message type received:', event.data?.type);
    }
});

// triggered in base.html
self.addEventListener('periodicsync', (event) => {
    console.log('[SW][SYNC] Received sync event', event);
    if (event.tag === 'keep-alive') {
        event.waitUntil(
            // Dummy Response ohne echten Netzwerkaufruf
            Promise.resolve(new Response('', {
                status: 204,
                statusText: 'No Content'
            }))
        );
    }
});


// Push message handler
self.addEventListener('push', (event) => {
    let payload;
    try {
        payload = event.data.json();
    } catch {
        payload = {title: 'Walking Bus', body: event.data?.text() || 'App öffnen'};
    }

    const options = {
        body: payload.body,
        icon: PUSH_ICON,
        badge: PUSH_BADGE,
        data: payload.data || {},
        tag: payload.tag,
        renotify: Boolean(payload.tag),
        requireInteraction: payload.requireInteraction,
        actions: payload.actions
    };

    event.waitUntil(
        self.registration.showNotification(payload.title, options)
            .then(() => console.log('[PUSH][SUCCESS] Notification shown successfully'))
            .catch(error => console.error('[PUSH][ERROR] Failed to show notification:', error))
    );
});

self.addEventListener('notificationclick', (event) => {
    event.notification.close();
    const data = event.notification.data;
    
    // Handle only toggle_status action
    if (event.action === 'toggle_status') {
        event.waitUntil(handleStatusToggle(data));
    } else if (!event.action) {
        // Only open/focus app when main notification is clicked (no action)
        event.waitUntil(
            clients.matchAll({type: 'window', includeUncontrolled: true}).then(windows => {
                // Die Startseite gehört zum Offline-Worker, nicht zum Push-Worker.
                const home = windows.find(client => new URL(client.url).pathname === '/');
                return home ? home.focus() : clients.openWindow('/');
            })
        );
    }
    // Any other action (like 'okay') just closes the notification with no further action
});

async function participationRequest(url, options) {
    const response = await fetchWithAuth(url, options);
    if (response.status === 401) throw new Error('Anmeldung prüfen');
    if (response.status === 404) throw new Error('Teilnehmer nicht gefunden');
    if (response.status === 409) {
        const {error} = await response.json();
        throw new Error(error || 'Fahrt oder Status geändert');
    }
    if (!response.ok) throw new Error('Server nicht verfügbar');
    return response.json();
}

async function handleStatusToggle(data) {
    if (!data) return;
    const {participantId, date, participantName, currentStatus} = data;
    const status = !currentStatus;
    const url = `/api/participation/${participantId}`;
    let title = 'Status geändert';
    let body;
    try {
        let version = data.version;
        // Bereits zugestellte ältere Erinnerungen enthalten noch keine Version.
        if (version == null) {
            const current = await participationRequest(`${url}/status?date=${date}`);
            version = current.version;
        }
        // Der Server prüft die Version unter der Bussperre. Gleiche Zielwerte
        // sind idempotent, spätere Änderungen werden nicht überschrieben.
        if (!Number.isSafeInteger(version) || typeof currentStatus !== 'boolean') {
            throw new Error('Veraltete Erinnerung');
        }
        const result = await participationRequest(url, {
            method: 'PATCH',
            body: JSON.stringify({date, version, status})
        });
        if (!result.success || result.status_today !== status) throw new Error('Status unbestätigt');
        body = `${participantName} ist jetzt: ${status ? 'Angemeldet ✅' : 'Abgemeldet ❌'}`;
    } catch (error) {
        title = 'Fehler ⚠️';
        const reason = error instanceof TypeError ? 'Verbindung unterbrochen'
            : error instanceof SyntaxError ? 'Antwort unklar' : error.message;
        body = `${participantName} · ${reason}. Bitte in der App prüfen.\n${self.location.host}`;
    }
    await self.registration.showNotification(title, {
        body,
        icon: PUSH_ICON,
        badge: PUSH_BADGE,
        tag: `status-change-${participantId}-${date}`,
        renotify: true
    });
}

function fetchWithAuth(url, options = {}) {
    return fetch(url, {
        ...options,
        credentials: 'same-origin',
        mode: 'same-origin',
        cache: 'no-store',
        headers: {
            ...options.headers,
            'Accept': 'application/json',
            'Content-Type': 'application/json'
        }
    });
}

let pendingSync;
function checkAndRestoreSubscription() {
    if (!pendingSync) {
        pendingSync = syncPushDevice().catch(error => {
            console.warn('[SW] Push-Abgleich fehlgeschlagen', error);
            return false;
        }).finally(() => { pendingSync = null; });
    }
    return pendingSync;
}

self.addEventListener('pushsubscriptionchange', event => {
    event.waitUntil(checkAndRestoreSubscription());
});

async function syncPushDevice() {
    if (!self.registration.pushManager || Notification.permission !== 'granted') return false;
    const url = '/api/notifications/subscription';
    const response = await fetchWithAuth(url);
    if (!response.ok) return false;
    const {subscription: saved, participantIds} = await response.json();
    // Never re-enable an explicitly deleted subscription.
    if (!saved || !participantIds?.length) return false;
    const key = await fetchWithAuth('/api/notifications/vapid-key');
    if (!key.ok) return false;
    const expired = [404, 410].includes(saved.last_error_code);
    const device = await ensurePushDevice(self.registration, await key.text(),
        expired ? saved.endpoint : null);
    const actual = device.toJSON();
    if (saved.is_active && saved.endpoint === actual.endpoint &&
        saved.keys.p256dh === actual.keys.p256dh && saved.keys.auth === actual.keys.auth) {
        return true;
    }
    const result = await fetchWithAuth(url, {
        method: 'POST',
        body: JSON.stringify({subscription: actual, restoreId: saved.id,
            previousEndpoint: saved.endpoint})
    });
    return result.ok;
}


// Modern static asset handling
async function handleStaticAsset(request) {
    const cache = await caches.open(STATIC_CACHE);
    const cachedResponse = await cache.match(request);
    
    if (cachedResponse) {
        return cachedResponse;
    }
    
    const networkResponse = await fetch(request);
    if (URLS_TO_CACHE.some(url => request.url.includes(url))) {
        await cache.put(request, networkResponse.clone());
    }
    return networkResponse;
}

// Fetch handler
self.addEventListener('fetch', event => {
    if (URLS_TO_CACHE.some(url => event.request.url.includes(url))) {
        event.respondWith(handleStaticAsset(event.request));
    }
});
