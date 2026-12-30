const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readApp} = require('./support');

function setup() {
    const key = 'AQI';
    const calls = [];
    let device;
    const manager = {
        getSubscription: async () => device,
        subscribe: async () => {
            calls.push('subscribe');
            device = {
                endpoint: 'https://example.invalid/device',
                options: {applicationServerKey: new Uint8Array([1, 2])},
                unsubscribe: async () => { calls.push('unsubscribe'); device = null; },
                toJSON: () => ({endpoint: device.endpoint, keys: {auth: 'auth', p256dh: 'public'}})
            };
            return device;
        }
    };
    const registration = {pushManager: manager};
    const handlers = {};
    const context = vm.createContext({
        console, btoa, URL, importScripts() {},
        document: new EventTarget(),
        self: {registration, addEventListener(type, fn) { handlers[type] = fn; }},
        Notification: {permission: 'granted'},
        fetch: async (url, options) => {
            if (options.method === 'POST') calls.push(JSON.parse(options.body));
            return {ok: true, text: async () => key, json: async () => context.server};
        }
    });
    vm.runInContext(readApp('static/js/push-device.js'), context);
    vm.runInContext(readApp('static/service-worker.js'), context);
    vm.runInContext(readApp('static/js/notifications.js'), context, {filename: 'notifications.js'});
    context.page = vm.runInContext('new NotificationManager()', context);
    Object.assign(context.page, {registration, publicKey: key});
    return {context, calls, manager, handlers};
}

test('Push-Worker lädt bei der Installation nur lokale Symbole', async () => {
    const {context, handlers} = setup();
    const urls = [];
    context.caches = {open: async () => ({add: async url => urls.push(url)})};
    context.self.skipWaiting = async () => {};
    let installation;
    handlers.install({waitUntil(promise) { installation = promise; }});
    await installation;
    assert.ok(urls.length > 0);
    for (const url of urls) assert.match(url, /^\/static\/icons\//);
});

test('Teilnehmerwechsel verwendet dasselbe Browser-Abo', async () => {
    const {context, calls} = setup();
    await context.page.subscribeUserToPush([1]);
    await context.page.subscribeUserToPush([2]);
    assert.deepEqual(calls.map(c => c.participantIds || c), ['subscribe', [1], [2]]);
    context.fetchWithAuth = async () => ({ok: false});
    await assert.rejects(context.page.subscribeUserToPush([1]));
});

test('Geräteabgleich registriert nur bei Bedarf und respektiert Abmeldungen', async () => {
    const {context, calls, manager} = setup();
    context.server = {participantIds: []};
    assert.equal(await context.checkAndRestoreSubscription(), false);
    assert.deepEqual(calls, []);
    context.server = {participantIds: [1], subscription: {id: 42, endpoint: 'old'}};
    await Promise.all([context.checkAndRestoreSubscription(), context.checkAndRestoreSubscription()]);
    assert.equal(calls.length, 2);
    assert.equal(calls[1].restoreId, 42);
    const saved = context.server.subscription;
    Object.assign(saved, (await manager.getSubscription()).toJSON(), {is_active: true});
    assert.equal(await context.checkAndRestoreSubscription(), true);
    assert.equal(calls.length, 2);
    Object.assign(saved, {is_active: false, last_error_code: 410});
    await context.checkAndRestoreSubscription();
    assert.deepEqual(calls.slice(2, 4), ['unsubscribe', 'subscribe']);
});

test('Testversand nutzt nur die erfolgreich gespeicherte Auswahl', async () => {
    const {context, calls} = setup();
    const page = context.page;
    await assert.rejects(page.sendTest());
    await page.subscribeUserToPush([1, 2]);
    const fetch = context.fetchWithAuth;
    context.fetchWithAuth = async () => ({ok: false});
    await assert.rejects(page.subscribeUserToPush([3]));
    context.fetchWithAuth = fetch;
    await page.sendTest();
    assert.deepEqual(calls.at(-1), {participantIds: [1, 2]});
    await page.unsubscribeFromPush();
    assert.equal(calls.at(-1), 'unsubscribe');
    await assert.rejects(page.sendTest());
});

test('Pausierte oder fehlende Registrierung erhält die Auswahl bis zur Reaktivierung', async () => {
    const {context, calls} = setup();
    const page = context.page;
    context.server = {participantIds: [2], subscription: {endpoint: 'old', is_active: true}};
    await page.loadExistingSubscriptions();
    assert.equal(page.needsRestore, true);
    assert.deepEqual([...page.ids], [2]);
    await assert.rejects(page.sendTest());
    await page.subscribeUserToPush([...page.ids]);
    assert.equal(page.needsRestore, false);
    context.server.subscription = {...calls.at(-1).subscription, is_active: false};
    await page.loadExistingSubscriptions();
    assert.equal(page.needsRestore, true);
    await assert.rejects(page.sendTest());
    context.server.subscription.is_active = true;
    await page.loadExistingSubscriptions();
    assert.equal(page.needsRestore, false);
    context.Notification.permission = 'denied';
    await assert.rejects(page.sendTest());
});

test('Push zeigt je Kind eine eigene Meldung mit App-Bild und öffnet die Startseite', async () => {
    const {context, handlers} = setup();
    const shown = [];
    context.self.registration.showNotification = async (title, options) => shown.push({title, ...options});
    let done;
    const waitUntil = promise => { done = promise; };
    for (const name of ['Mia', 'Jo']) {
        const payload = {title: name, tag: 'reminder-' + name, body: 'Start 07:20'};
        handlers.push({data: {json: () => payload}, waitUntil});
        await done;
    }
    assert.deepEqual(shown.map(m => m.tag), ['reminder-Mia', 'reminder-Jo']);
    assert.equal(shown[0].icon, '/static/icons/walkbus-192.png');
    assert.equal(shown[0].badge, '/static/icons/bus-simple-solid.png');
    handlers.push({data: {text: () => 'Info'}, waitUntil});
    await done;
    assert.equal(shown[2].renotify, false);

    let focused = false;
    context.clients = {matchAll: async ({includeUncontrolled}) => {
        assert.equal(includeUncontrolled, true);
        return [{url: 'https://example.test/admin'}, {url: 'https://example.test/', focus: () => { focused = true; }}];
    }};
    handlers.notificationclick({action: '', notification: {close() {}}, waitUntil});
    await done;
    assert.ok(focused);
});

test('Direkte Abmeldung bestätigt den aktuellen Stand oder weist auf einen Fehler hin', async () => {
    const {context} = setup();
    const shown = [];
    context.self.registration.showNotification = async (title, options) => shown.push({title, ...options});
    const data = {participantId: 7, participantName: 'Mia', date: '2026-09-07', currentStatus: true};
    let patch;
    context.fetchWithAuth = async (_, options) => {
        if (!options) return {ok: true, json: async () => ({status: true, version: 3})};
        patch = JSON.parse(options.body);
        return {ok: true};
    };
    await context.handleStatusToggle(data);
    assert.deepEqual(patch, {status: false, date: data.date, version: 3});
    assert.equal(shown[0].title, 'Mia');
    assert.equal(shown[0].body, 'Jetzt abgemeldet.');
    context.fetchWithAuth = async () => ({ok: false});
    await context.handleStatusToggle(data);
    assert.match(shown[1].body, /fehlgeschlagen/);
    assert.equal(shown[1].icon, '/static/icons/walkbus-192.png');
});

test('A background 401 during activation cannot log out an open PWA or unsubscribe it', async () => {
    const {context, calls, manager, handlers} = setup();
    const previous = await manager.subscribe();
    context.fetch = async () => ({status: 401, ok: false});
    context.self.clients = {
        claim: async () => {},
        matchAll: async () => [{postMessage: message => calls.push(message)}]
    };
    let pending;
    handlers.activate({waitUntil(task) { pending = task; }});
    await pending;
    assert.equal(await manager.getSubscription(), previous);
    assert.deepEqual(calls, ['subscribe']);
});
