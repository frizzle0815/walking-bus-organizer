const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const base = fs.readFileSync('app/static/js/base.js', 'utf8');
function section(start, end) {
    const from = base.indexOf(start);
    const to = base.indexOf(end, from);
    assert.ok(from >= 0 && to > from, `Missing PWA section: ${start} … ${end}`);
    return base.slice(from, to);
}
const script = section('let pushRegistration;', 'window.PWAManager =') +
    section('let indicatorRequest', 'async function reloadCorePagesforiOS');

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
        update: async () => calls.push('update'),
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
        window: {location: {reload: () => calls.push('reload')}},
        localStorage: {getItem: () => 'v1', setItem: (_, value) => calls.push(value)},
        reloadCorePagesforiOS: () => calls.push('refresh'),
        document: {querySelector: () => ({classList: {toggle: (_, disabled) => calls.push(disabled)}})}
    };
    vm.runInNewContext(script, context);
    return {context, calls, registration, worker};
}

test('PWA startup shares registration, checks once and keeps explicit push refresh', async () => {
    const {context, calls} = setup();
    await Promise.all([context.startPushWorker(), context.registerServiceWorker()]);
    await context.updateNotificationIndicator();
    assert.deepEqual(calls.sort(), ['/static/service-worker.js', 'update', 'keep-alive', 'CHECK_VERSION',
        'v2', 'refresh', 'CHECK_SUBSCRIPTION', false, 'CHECK_SUBSCRIPTION', false].sort());
});

test('switching to a new service worker reloads the page once', () => {
    const {context, calls} = setup();
    context.navigator.serviceWorker.dispatchEvent(new Event('controllerchange'));
    context.navigator.serviceWorker.dispatchEvent(new Event('controllerchange'));
    assert.deepEqual(calls, ['reload']);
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
    assert.deepEqual(calls, ['/static/service-worker.js', 'SKIP_WAITING']);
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


test('Resuming an online PWA checks the menu registration separately from push', async () => {
    const {context, calls, registration} = setup();
    context.navigator.serviceWorker.controller = {};
    context.navigator.serviceWorker.getRegistration = async scope => {
        calls.push(scope);
        return registration;
    };
    context.navigator.onLine = false;
    await context.checkMenuUpdate();
    context.navigator.onLine = true;
    context.document.hidden = true;
    await context.checkMenuUpdate();
    assert.deepEqual(calls, []);
    context.document.hidden = false;
    await context.checkMenuUpdate();
    assert.deepEqual(calls, ['/', 'update']);
});
