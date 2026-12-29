const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readApp} = require('./support');

function client() {
    const values = new Map(), requests = [], replies = [], listeners = {};
    const localStorage = {
        setItem: (key, value) => values.set(key, value),
        getItem: key => values.get(key),
        removeItem: key => values.delete(key)
    };
    const addEventListener = (name, fn) => listeners[name] = fn;
    const context = {
        document: {addEventListener}, navigator: {}, localStorage, addEventListener,
        console, setTimeout, clearTimeout, AbortController,
        fetch: async (url, opts) => {
            requests.push({url, opts});
            const data = await replies.shift();
            if (data instanceof Error) throw data;
            if (data?.status === 401) return {status: 401, ok: false};
            return {ok: true, json: async () => data};
        }
    };
    context.window = context;
    const script = readApp('static/js/auth.js');
    vm.runInNewContext(script, context);
    return {context, manager: context.tokenManager, requests, replies, values, listeners};
}

test('Parallel and immediate API calls share the cookie probe, protected requests still run', async () => {
    const {context, manager, replies, requests, listeners} = client();
    replies.push({authenticated: true, auth_token: 'one'}, {}, {}, {});
    await Promise.all([context.fetchWithAuth('/a'), context.fetchWithAuth('/b')]);
    await context.fetchWithAuth('/c');
    assert.deepEqual(requests.map(r => r.url), ['/api/check-auth-cookie', '/a', '/b', '/c']);
    assert.ok(requests.slice(1).every(r => r.opts.headers.Authorization === 'Bearer one'));
    manager.storeToken('renewed');
    assert.equal(await manager.getToken(), 'renewed');
    context.document.hidden = true;
    listeners.visibilitychange();
    replies.push({authenticated: true, auth_token: 'two'});
    assert.equal(await manager.getToken(), 'two');
    manager.clearToken();
    replies.push({authenticated: false});
    assert.equal(await manager.getToken(), null);
});

test('Forced recovery restores the cookie from backup and network errors do not erase it', async () => {
    const {manager, values, replies, requests} = client();
    manager.storeToken('backup');
    replies.push({authenticated: false}, {success: true, auth_token: 'backup'});
    assert.equal(await manager.getToken({force: true}), 'backup');
    assert.equal(requests[1].url, '/api/check-auth-localstorage');
    replies.push(new Error('offline'));
    await assert.rejects(manager.getToken({force: true}), /offline/);
    assert.equal(values.get('auth_token'), 'backup');
    replies.push({authenticated: false}, {success: false});
    assert.equal(await manager.getToken({force: true}), null);
    assert.equal(values.has('auth_token'), false);
});

test('Late checks cannot undo renewal or restore a logged-out session', async () => {
    const {manager, replies, values} = client();
    replies.push({authenticated: true, auth_token: 'old'});
    const pending = manager.getToken();
    manager.storeToken('new');
    assert.equal(await pending, 'new');
    replies.push({authenticated: true, auth_token: 'new'});
    const late = manager.getToken({force: true});
    manager.clearToken();
    assert.equal(await late, null);
    assert.equal(values.has('auth_token'), false);
});

test('Menu reads start immediately, changes and login links still wait for auth', async () => {
    const {context, replies, requests} = client();
    replies.push({}, {}, {authenticated: true, auth_token: 'one'}, {}, {});
    await Promise.all([
        context.fetchWithAuth('/api/stations?admin=1'),
        context.fetchWithAuth('/api/calendar/months/2026/12/3'),
        context.fetchWithAuth('/api/stations', {method: 'POST'}),
        context.fetchWithAuth('/api/generate-temp-token')
    ]);
    assert.deepEqual(requests.map(r => r.url), ['/api/stations?admin=1', '/api/calendar/months/2026/12/3',
        '/api/check-auth-cookie', '/api/stations', '/api/generate-temp-token']);
    assert.ok(requests.slice(0, 2).every(r => r.opts.cache === 'no-store'));
    assert.ok(requests.slice(3).every(r => r.opts.headers.Authorization === 'Bearer one'));
});

test('A rejected menu read restores the backup and retries only once', async () => {
    const {context, replies, requests, values} = client();
    values.set('auth_token', 'backup');
    replies.push({status: 401}, {authenticated: false}, {success: true, auth_token: 'backup'}, {});
    const path = '/api/companions/roster?weeks=4';
    assert.ok((await context.fetchWithAuth(path)).ok);
    assert.deepEqual(requests.map(r => r.url), [path, '/api/check-auth-cookie', '/api/check-auth-localstorage', path]);
    assert.equal(requests.at(-1).opts.headers.Authorization, 'Bearer backup');
});

test('A late 401 waits for token renewal and never repeats a write or deletes the new login', async () => {
    const {context, manager, replies, values, requests, listeners} = client();
    context.location = {pathname: '/', href: '/'};
    context.document.visibilityState = 'visible';
    context.document.getElementById = () => ({});
    vm.runInContext(readApp('static/js/activity.js'), context);
    manager.storeToken('old');
    let complete;
    replies.push(new Promise(resolve => { complete = resolve; }), {status: 401},
        {authenticated: true, auth_token: 'renewed'});
    listeners.pageshow();
    const write = context.fetchWithAuth('/api/daily-note', {method: 'POST'});
    await new Promise(setImmediate);
    assert.deepEqual(requests.map(r => r.url), ['/api/auth-activity', '/api/daily-note']);
    complete({new_auth_token: 'renewed'});
    assert.equal((await write).status, 401);
    assert.equal(context.location.href, '/');
    assert.equal(values.get('auth_token'), 'renewed');
    assert.deepEqual(requests.map(r => r.url), ['/api/auth-activity', '/api/daily-note', '/api/check-auth-cookie']);
});

test('Only confirmed rejection of both cookie and backup sends a user to login', async () => {
    const {context, manager, replies, values} = client();
    context.location = {href: '/'};
    manager.storeToken('session');
    replies.push({status: 401}, {authenticated: false}, {});
    await context.fetchWithAuth('/api/example');
    assert.equal(context.location.href, '/');
    assert.equal(values.get('auth_token'), 'session');
    replies.push({status: 401}, {authenticated: false}, {success: false});
    await context.fetchWithAuth('/api/example');
    assert.equal(context.location.href, '/login');
    assert.equal(values.has('auth_token'), false);
});

test('An installed PWA uses the backup before its expired start link, and keeps it on server errors', async () => {
    const {context, values, replies, requests, listeners} = client();
    const elements = {};
    context.document.getElementById = id => elements[id] ??= {hidden: true};
    context.location = {pathname: '/pwa-login/expired', replace(path) { this.href = path; }};
    vm.runInContext(readApp('static/js/pwa-login.js'), context);
    values.set('auth_token', 'previous');
    replies.push(new Error('unavailable'));
    await listeners.DOMContentLoaded();
    assert.equal(elements['pwa-error'].hidden, false);
    assert.equal(values.get('auth_token'), 'previous');
    replies.push({authenticated: false}, {success: true, auth_token: 'previous'});
    await listeners.DOMContentLoaded();
    assert.equal(context.location.href, '/');
    assert.deepEqual(requests.map(r => r.url),
        ['/api/check-auth-cookie', '/api/check-auth-cookie', '/api/check-auth-localstorage']);
});
