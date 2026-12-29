const test = require('node:test');
const assert = require('node:assert/strict');
const {loadBase} = require('./support');

function setup() {
    const calls = [];
    const worker = new EventTarget();
    worker.state = 'activated';
    worker.postMessage = ({type}, ports) => {
        calls.push(type);
        ports?.[0].postMessage({type: 'VERSION_INFO', version: 'v2', hasSubscription: true});
    };
    const registration = Object.assign(new EventTarget(), {
        active: worker,
        periodicSync: {register: async name => calls.push(name)}
    });
    const context = {
        setTimeout, clearTimeout, MessageChannel, console,
        navigator: {
            serviceWorker: Object.assign(new EventTarget(), {
                register: async path => { calls.push(path); return registration; }
            }),
            permissions: {query: async () => ({state: 'granted'})}
        },
        window: Object.assign(new EventTarget(), {location: {reload: () => calls.push('reload')}}),
        localStorage: {getItem: () => 'v1', setItem: (_, value) => calls.push(value)},
        document: Object.assign(new EventTarget(), {
            documentElement: {dataset: {menuVersion: 'v1', pushVersion: 'push'}},
            getElementById: () => null,
            querySelector: () => ({classList: {toggle: (_, disabled) => calls.push(disabled)}})
        })
    };
    loadBase(context);
    return {context, calls, registration, worker};
}

test('PWA startup shares registration, checks once and keeps explicit push refresh', async () => {
    const {context, calls} = setup();
    await Promise.all([context.startPushWorker(), context.registerServiceWorker()]);
    await context.updateNotificationIndicator();
    assert.deepEqual(calls.sort(), ['/static/service-worker.js?v=push', 'keep-alive', 'CHECK_VERSION',
        'v2', 'CHECK_SUBSCRIPTION', false, 'CHECK_SUBSCRIPTION', false].sort());
});

function menu(path = '/') {
    const {context, calls, worker} = setup();
    context.navigator.serviceWorker.controller = worker;
    context.window.location.pathname = path;
    context.document.querySelector = () => null;
    context.watchMenuUpdates();
    return {context, calls, change: () => context.navigator.serviceWorker.dispatchEvent(new Event('controllerchange'))};
}

test('A matching page stays open, an outdated page reloads only once', async () => {
    const {context, calls, change} = menu();
    context.document.documentElement.dataset.menuVersion = 'v2';
    change();
    await new Promise(setImmediate);
    await new Promise(setImmediate);
    assert.deepEqual(calls, ['MENU_VERSION']);
    context.document.documentElement.dataset.menuVersion = 'v1';
    change();
    change();
    await new Promise(setImmediate);
    await new Promise(setImmediate);
    assert.equal(calls.filter(call => call === 'reload').length, 1);
});

test('Wait for a renewal and a save across a reconnect before reloading', async () => {
    const {context, calls, change} = menu();
    let finish, retry;
    context.window.tokenManager = {activity: new Promise(resolve => { finish = resolve; })};
    context.live = {savesInFlight: 1};
    const timer = context.setTimeout;
    context.setTimeout = (fn, delay) => delay === 500 ? (retry = fn) : timer(fn, delay);
    change();
    await new Promise(setImmediate);
    await new Promise(setImmediate);
    assert.equal(retry, undefined);
    finish();
    await new Promise(setImmediate);
    assert.deepEqual(calls, ['MENU_VERSION']);
    context.live.savesInFlight = 0;
    await retry();
    assert.deepEqual(calls, ['MENU_VERSION', 'reload']);
});

test('An open calendar edit survives activation and resume', async () => {
    const {context, calls, change} = menu('/calendar');
    context.document.dispatchEvent(new Event('input'));
    change();
    await new Promise(setImmediate);
    context.document.dispatchEvent(new Event('visibilitychange'));
    await new Promise(setImmediate);
    assert.deepEqual(calls, ['MENU_VERSION']);
});

test('first install activates once even if updatefound and startup observe the same worker', async () => {
    const {context, calls, registration, worker} = setup();
    worker.state = 'installing';
    registration.installing = worker;
    registration.active = null;
    const pending = context.registerServiceWorker();
    await new Promise(resolve => setImmediate(resolve));
    registration.dispatchEvent(new Event('updatefound'));
    worker.state = 'installed';
    worker.dispatchEvent(new Event('statechange'));
    registration.installing = null;
    registration.active = worker;
    worker.state = 'activated';
    worker.dispatchEvent(new Event('statechange'));
    assert.equal(await pending, registration);
    assert.deepEqual(calls, ['/static/service-worker.js?v=push', 'SKIP_WAITING']);
});

test('registration failure can be retried from push settings', async () => {
    const {context, registration} = setup();
    const service = context.navigator.serviceWorker;
    const register = service.register;
    service.register = async () => { throw Error('offline'); };
    await assert.rejects(context.registerServiceWorker(), /offline/);
    service.register = register;
    assert.equal(await context.registerServiceWorker(), registration);
});


test('Only an app page requests activation of the installed menu worker separately from push', async () => {
    const {context, calls, registration, worker} = setup();
    await context.checkMenuUpdate('build');
    assert.deepEqual(calls, []);
    context.document.getElementById = id => id === 'app-menu' ? {} : null;
    registration.installing = worker;
    worker.state = 'installing';
    await context.checkMenuUpdate('build');
    assert.deepEqual(calls, ['/offline-worker.js?v=build']);
    worker.state = 'installed';
    worker.dispatchEvent(new Event('statechange'));
    assert.deepEqual(calls, ['/offline-worker.js?v=build', 'ACTIVATE_MENU']);
});
