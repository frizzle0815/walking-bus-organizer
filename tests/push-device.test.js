const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');

function setup() {
    const read = path => readFileSync(join(__dirname, '../app', path), 'utf8');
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
    const context = vm.createContext({
        console, btoa, importScripts() {},
        self: {registration, addEventListener() {}},
        Notification: {permission: 'granted'},
        fetch: async (url, options) => {
            if (options.method === 'POST') calls.push(JSON.parse(options.body));
            return {ok: true, text: async () => key, json: async () => context.server};
        }
    });
    vm.runInContext(read('static/js/push-device.js'), context);
    vm.runInContext(read('static/service-worker.js'), context);
    const script = read('static/js/notifications.js');
    vm.runInContext(script.slice(script.indexOf('class NotificationManager'),
        script.indexOf('// Create instance')) + 'this.page = new NotificationManager()', context);
    Object.assign(context.page, {registration, publicKey: key});
    return {context, calls, manager};
}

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
