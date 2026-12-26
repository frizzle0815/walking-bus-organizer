const STATIC_CACHE = 'walking-bus-static-v1';

importScripts('/static/js/push-device.js');
const CACHE_VERSION = 'v37'; // Increment this when you update your service worker

const URLS_TO_CACHE = [
    '/static/icons/icon-192x192.png',
    '/static/icons/icon-512x512.png',
    'https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css',
    'https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js',
    'https://cdn.jsdelivr.net/npm/axios/dist/axios.min.js',
    'https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.1/css/all.min.css'
];

// Installation handler
self.addEventListener('install', (event) => {
    console.log('[SW] Install event triggered');
    event.waitUntil(
        Promise.all([
            caches.open(STATIC_CACHE).then(cache => {
                console.log('[SW] Caching static resources');
                return cache.addAll(URLS_TO_CACHE);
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
    console.log('[PUSH][START] Received push event', event);
    
    let payload;
    try {
        payload = event.data.json();
        console.log('[PUSH][PAYLOAD] Successfully parsed payload:', payload);
    } catch (e) {
        console.log('[PUSH][PARSE_ERROR] Failed to parse JSON, using text:', event.data.text());
        payload = {
            title: 'Walking Bus',
            body: event.data.text()
        };
    }
    
    const options = {
        body: payload.body,
        icon: '/static/icons/icon-192x192.png',
        badge: '/static/icons/bus-simple-solid.png',
        data: payload.data || {},
        tag: payload.tag,
        renotify: true,
        requireInteraction: payload.requireInteraction,
        actions: payload.actions
    };
    
    console.log('[PUSH][OPTIONS] Notification options:', options);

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
            clients.matchAll({type: 'window'}).then(windowClients => {
                if (windowClients.length > 0) {
                    windowClients[0].focus();
                } else {
                    clients.openWindow('/');
                }
            })
        );
    }
    // Any other action (like 'okay') just closes the notification with no further action
});

// Separate function for status toggle logic
async function handleStatusToggle(data) {
    if (!data) return;
    
    const { participantId, date, participantName, currentStatus: originalStatus } = data;
    const intendedStatus = !originalStatus;
    
    try {
        // Get current status first
        const currentStatusResponse = await fetchWithAuth(`/api/participation/${participantId}/status?date=${date}`);
        if (!currentStatusResponse.ok) throw new Error('Status nicht verfügbar');
        const { status: actualCurrentStatus } = await currentStatusResponse.json();
        
        // Only update if current status doesn't match intended status
        if (actualCurrentStatus !== intendedStatus) {
            const response = await fetchWithAuth(`/api/participation/${participantId}`, {
                method: 'PATCH',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({
                    date: date,
                    status: intendedStatus
                })
            });

            if (response.ok) {
                await fetchWithAuth('/api/trigger-update', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json'
                    },
                    body: JSON.stringify({ date: date })
                });
            } else {
                throw new Error('Status update failed');
            }
        }

        // Always show the current/intended status
        await self.registration.showNotification('Status geändert', {
            body: `${participantName} ist jetzt: ${intendedStatus ? 'Angemeldet ✅' : 'Abgemeldet ❌'}`,
            icon: '/static/icons/icon-192x192.png',
            badge: '/static/icons/bus-simple-solid.png',
            tag: `status-change-${participantId}-${Date.now()}`,
            requireInteraction: false,
            renotify: true
        });
        
    } catch (error) {
        await self.registration.showNotification('Fehler ⚠️', {
            body: `Status für ${participantName} konnte nicht geändert werden ⚠️ Bitte Änderung in der App durchführen.`,
            icon: '/static/icons/icon-192x192.png',
            badge: '/static/icons/bus-simple-solid.png',
            tag: `status-change-error-${participantId}-${Date.now()}`,
            requireInteraction: false,
            renotify: true
        });
    }
}



async function fetchWithAuth(url, options = {}) {
    console.log('[SW][FETCH] Starting authenticated request');
    
    const response = await fetch(url, {
        ...options,
        credentials: 'include',  // This ensures cookies are sent with the request
        headers: {
            ...options.headers,
            'Accept': 'application/json',
            'Content-Type': 'application/json'
        }
    });

    if (response.status === 401) {
        // Notify main thread about auth error
        const clients = await self.clients.matchAll();
        clients.forEach(client => {
            client.postMessage({
                type: 'AUTH_ERROR',
                status: 401
            });
        });
        throw new Error('[SW][FETCH] Authentication failed');
    }

    return response;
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
