const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const base = fs.readFileSync('app/static/js/base.js', 'utf8');
const script = base.slice(base.indexOf('window.PWAManager ='), base.indexOf('// Bootstrap übernimmt'));

function page(userAgent, {storage = new Map(), standalone = false, dashboard = true} = {}) {
    const ids = ['install-hint', 'install-steps', 'install-now', 'install-dismiss', 'install-later', 'install-app'];
    if (dashboard) ids.push('stations');
    const elements = Object.fromEntries(ids.map(id => [id, Object.assign(new EventTarget(), {hidden: true})]));
    const document = Object.assign(new EventTarget(), {getElementById: id => elements[id]});
    const media = Object.assign(new EventTarget(), {matches: standalone});
    const window = Object.assign(new EventTarget(), {matchMedia: () => media});
    const navigator = window.navigator = {userAgent, standalone: standalone && userAgent === 'iPhone'};
    if (navigator.standalone) media.matches = false;
    const requests = [];
    let now = 1800000000000;
    let prompts = 0;
    vm.runInNewContext(script, {
        window, navigator, document, Event, Date: {now: () => now},
        fetchWithAuth: async url => { requests.push(url); return {ok: true}; },
        localStorage: {getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, String(value))}
    });
    return {
        visible: id => !elements['install-' + id].hidden,
        click: id => elements['install-' + id].dispatchEvent(new Event('click')),
        prepare: () => window.PWAManager.check(),
        offer() {
            const event = new Event('beforeinstallprompt', {cancelable: true});
            event.prompt = async () => { prompts++; };
            window.dispatchEvent(event);
            return event.defaultPrevented;
        },
        advance: ms => { now += ms; },
        prompts: () => prompts,
        window, document, navigator, requests
    };
}

test('Android wartet auf Login und Installationsangebot und öffnet den Dialog genau einmal per Klick', async () => {
    const p = page('Android Chrome');
    assert.equal(p.offer(), true);
    assert.equal(p.visible('hint'), false);
    await p.prepare();
    assert.equal(p.visible('hint'), true);
    assert.equal(p.visible('now'), true);
    assert.equal(p.visible('steps'), false);
    assert.equal(p.prompts(), 0);
    p.click('now');
    p.click('app');
    assert.equal(p.prompts(), 1);
    assert.equal(p.visible('hint'), false);
    assert.equal(p.visible('app'), false);
    assert.deepEqual(p.requests, ['/api/pwa-status', '/api/pwa-setup']);
    p.offer();
    assert.equal(p.visible('hint'), false);
    assert.equal(p.visible('app'), true);
    p.window.dispatchEvent(new Event('appinstalled'));
    assert.equal(p.visible('app'), false);
});

test('Später erinnern wartet sieben Tage, Verstanden lässt die manuelle Installation verfügbar', async () => {
    const storage = new Map();
    const first = page('Android', {storage});
    await first.prepare();
    assert.equal(first.visible('hint'), false);
    first.offer();
    first.click('later');
    assert.equal(first.visible('hint'), false);
    const next = page('Android', {storage});
    next.advance(7 * 86400000 - 1);
    await next.prepare();
    next.offer();
    assert.equal(next.visible('hint'), false);
    next.advance(1);
    next.document.dispatchEvent(new Event('visibilitychange'));
    assert.equal(next.visible('hint'), true);
    next.click('dismiss');
    const later = page('Android', {storage});
    later.advance(90 * 86400000);
    await later.prepare();
    later.offer();
    assert.equal(later.visible('hint'), false);
    later.advance(300000);
    later.click('app');
    assert.equal(later.prompts(), 1);
    assert.equal(later.requests.at(-1), '/api/pwa-setup');
    assert.equal(later.requests.length, 3);
});

test('iOS zeigt nur die Anleitung und kann sie im Menü erneut öffnen', async () => {
    const p = page('iPhone Safari');
    p.document.hidden = true;
    await p.prepare();
    assert.equal(p.visible('hint'), false);
    p.document.hidden = false;
    p.document.dispatchEvent(new Event('visibilitychange'));
    assert.equal(p.visible('steps'), true);
    assert.equal(p.visible('now'), false);
    p.click('dismiss');
    assert.equal(p.visible('hint'), false);
    p.click('app');
    assert.equal(p.visible('hint'), true);
    assert.equal(p.prompts(), 0);
});

test('Keine Installationsoption in der laufenden PWA', async () => {
    for (const p of [page('Android', {standalone: true}), page('iPhone', {standalone: true})]) {
        await p.prepare();
        p.offer();
        assert.equal(p.visible('hint'), false);
        assert.equal(p.visible('app'), false);
    }
});

test('Desktop und Unterseiten behalten den Menüpunkt ohne automatischen Hinweis', async () => {
    for (const p of [page('Desktop Chrome'), page('Android', {dashboard: false})]) {
        await p.prepare();
        p.offer();
        assert.equal(p.visible('hint'), false);
        assert.equal(p.visible('app'), true);
    }
});
