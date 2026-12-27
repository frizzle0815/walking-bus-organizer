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
            return {ok: true, json: async () => data};
        }
    };
    context.window = context;
    const script = readFileSync(join(__dirname, '../app/templates/auth.html'), 'utf8').split('<script>')[1].split('</script>')[0];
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
