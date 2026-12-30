const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readApp} = require('./support');

const source = readApp('static/offline-worker.js');
const origin = 'https://bus.test';
const legacyURL = origin + '/offline-worker.js';

async function worker({script = legacyURL + '?v=new', active = null, legacyCache = false,
                       windows = [{id: 'page'}, {id: 'legacy'}]} = {}) {
    const listeners = {}, calls = [], deleted = [], entries = new Map();
    const cache = {
        add: request => entries.set(request.url, new Response('offline')),
        put: (path, response) => entries.set(path, response),
        match: path => entries.get(path)?.clone()
    };
    const self = {
        location: {origin, href: script}, navigator: {onLine: true},
        registration: {active: active && {scriptURL: active}},
        addEventListener: (event, fn) => { listeners[event] = fn; },
        clients: {matchAll: async () => windows},
        skipWaiting() { self.activated = true; }
    };
    const caches = {
        open: () => cache, match: cache.match,
        has: async key => legacyCache && key === 'walking-bus-offline',
        keys: async () => ['walking-bus-offline', 'walking-bus-menu-old', 'walking-bus-menu-new', 'walking-bus-static-v1'],
        delete: key => deleted.push(key)
    };
    const fetch = async (target, options) => {
        calls.push({target, options});
        if (!self.navigator.onLine) throw Error('offline');
        if (typeof target !== 'string') return new Response('network');
        const headers = {'Content-Type': 'text/html', 'X-WB-Shell': 'new'};
        if (target === '/calendar') headers['X-WB-Expires'] = String(Date.now() + 60000);
        if (target === '/share') headers['Cache-Control'] = 'private, no-store';
        if (target === '/companions') delete headers['X-WB-Shell'];
        return new Response('shell', {headers});
    };
    const menuCache = {version: 'new', pages: ['/', '/teilnehmer', '/calendar', '/share', '/companions'], assets: []};
    vm.runInNewContext(source, {
        self, menuCache, caches, fetch, URL, Request: class { constructor(url) { this.url = url; } }
    });
    let pending;
    const waitUntil = promise => { pending = promise; };
    listeners.install({waitUntil});
    await pending;
    listeners.activate({waitUntil});
    await pending;
    async function visit(path, options = {}) {
        const request = {method: 'GET', mode: 'navigate', url: origin + path, referrer: origin + '/', ...options};
        let result;
        listeners.fetch({request, respondWith: promise => { result = promise; }});
        return (await result)?.text();
    }
    async function activate() {
        listeners.message({data: {type: 'ACTIVATE_MENU'}, source: {id: 'page'}, waitUntil});
        await pending;
    }
    return {calls, entries, deleted, visit, self, activate};
}

test('Preload is anonymous, requires explicit permission and preserves the push cache', async () => {
    const {calls, entries, deleted} = await worker();
    assert.ok(calls.every(({options}) => options.credentials === 'omit' && options.redirect === 'error'));
    assert.deepEqual([...entries.keys()].sort(), ['/', '/calendar', '/static/offline.html', '/teilnehmer']);
    assert.deepEqual(deleted, ['walking-bus-offline', 'walking-bus-menu-old']);
});

test('Only internal menu navigation uses the cache. Calendar refreshes after midnight', async () => {
    const {calls, entries, visit} = await worker();
    calls.length = 0;
    assert.equal(await visit('/teilnehmer'), 'shell');
    assert.equal(await visit('/calendar'), 'shell');
    assert.equal(calls.length, 0);
    entries.set('/calendar', new Response('yesterday', {headers: {'X-WB-Expires': '1'}}));
    assert.equal(await visit('/calendar'), 'shell');
    assert.equal(calls.length, 1);
    assert.equal(await visit('/teilnehmer', {cache: 'reload'}), 'network');
    assert.equal(await visit('/', {referrer: ''}), 'network');
    assert.equal(await visit('/teilnehmer?v=1'), 'network');
    assert.equal(await visit('/admin'), undefined);
    assert.equal(await visit('/verwaltung'), undefined);
    assert.equal(await visit('/pwa-login/example'), 'network');
    assert.equal(await visit('/notifications'), undefined);
    assert.equal(await visit('/api/stations'), undefined);
    assert.equal(await visit('/', {method: 'POST'}), undefined);
    assert.equal(await visit('/', {mode: 'cors'}), undefined);
});

test('Offline PWA startup and dashboard use the read-only view', async () => {
    const {self, visit} = await worker();
    self.navigator.onLine = false;
    assert.equal(await visit('/pwa-login/example'), 'offline');
    assert.equal(await visit('/'), 'offline');
});

test('Only the first unversioned v1.07b upgrade takes over a single dashboard automatically', async () => {
    const legacy = {script: legacyURL, active: legacyURL, legacyCache: true, windows: [{url: origin + '/'}]};
    assert.ok((await worker(legacy)).self.activated);
    for (const change of [
        {active: null}, {legacyCache: false}, {script: legacyURL + '?v=new'}, {active: legacyURL + '?v=old'},
        {windows: []}, {windows: [...legacy.windows, ...legacy.windows]},
        {windows: [{url: origin + '/pwa-login/example'}]}, {windows: [{url: origin + '/calendar'}]}
    ]) {
        assert.ok(!(await worker({...legacy, ...change})).self.activated);
    }
});

test('An older open tab cannot be forced to reload during a save', async () => {
    const {self, activate} = await worker();
    assert.ok(!self.activated);
    await activate();
    assert.ok(!self.activated);
    self.clients.matchAll = async () => [{id: 'page'}];
    await activate();
    assert.ok(self.activated);
});
