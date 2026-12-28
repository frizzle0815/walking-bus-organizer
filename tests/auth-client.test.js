const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');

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
    const script = readFileSync(join(__dirname, '../app/static/js/auth.js'), 'utf8');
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
