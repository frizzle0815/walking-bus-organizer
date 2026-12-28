const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('app/static/offline-worker.js', 'utf8');
const origin = 'https://bus.test';

async function worker() {
    const listeners = {}, calls = [], deleted = [], entries = new Map();
    const cache = {
        add: request => entries.set(request.url, new Response('offline')),
        put: (path, response) => entries.set(path, response),
        match: path => entries.get(path)?.clone()
    };
    const self = {
        location: {origin}, navigator: {onLine: true},
        addEventListener: (event, fn) => { listeners[event] = fn; },
        skipWaiting() {}
    };
    const caches = {
        open: () => cache, match: cache.match,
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
    const menuCache = {version: 'new', pages: ['/', '/admin', '/calendar', '/share', '/companions'], assets: []};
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
    return {calls, entries, deleted, visit, self};
}

test('Preload is anonymous, requires explicit permission and preserves the push cache', async () => {
    const {calls, entries, deleted} = await worker();
    assert.ok(calls.every(({options}) => options.credentials === 'omit' && options.redirect === 'error'));
    assert.deepEqual([...entries.keys()].sort(), ['/', '/admin', '/calendar', '/static/offline.html']);
    assert.deepEqual(deleted, ['walking-bus-offline', 'walking-bus-menu-old']);
});

test('Only internal menu navigation uses the cache. Calendar refreshes after midnight', async () => {
    const {calls, entries, visit} = await worker();
    calls.length = 0;
    assert.equal(await visit('/admin'), 'shell');
    assert.equal(await visit('/calendar'), 'shell');
    assert.equal(calls.length, 0);
    entries.set('/calendar', new Response('yesterday', {headers: {'X-WB-Expires': '1'}}));
    assert.equal(await visit('/calendar'), 'shell');
    assert.equal(calls.length, 1);
    assert.equal(await visit('/admin', {cache: 'reload'}), 'network');
    assert.equal(await visit('/', {referrer: ''}), 'network');
    assert.equal(await visit('/admin?v=1'), 'network');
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
