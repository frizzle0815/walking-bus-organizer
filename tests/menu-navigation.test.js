const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const base = fs.readFileSync('app/static/js/base.js', 'utf8');
const script = base.slice(base.indexOf('function setupMenuNavigation'), base.indexOf(' // Main initialization'));

function page({native = true, motion = true, href = '/', storage = new Map()} = {}) {
    const window = Object.assign(new EventTarget(), {matchMedia: () => ({matches: motion})});
    if (native) Object.assign(window, {onpageswap: null, CSSViewTransitionRule: class {}});
    const menu = new EventTarget();
    const nav = new EventTarget();
    menu.querySelector = () => nav;
    const classes = new Set();
    let closed = false;
    vm.runInNewContext(script, {
        window, location: {href},
        document: {getElementById: () => menu, body: {classList: {
            add: name => classes.add(name), remove: name => classes.delete(name)
        }}},
        bootstrap: {Offcanvas: {getInstance: () => ({hide() { closed = true; }})}},
        sessionStorage: {
            getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value),
            removeItem: key => storage.delete(key)
        }
    });
    return {
        click(target, options = {}) {
            nav.closest = () => ({href: target, hasAttribute: () => target === href});
            return nav.dispatchEvent(Object.assign(new Event('click', {cancelable: true}), {button: 0}, options));
        },
        swap(url) {
            let skipped = false;
            window.dispatchEvent(Object.assign(new Event('pageswap'), {
                activation: {entry: {url}}, viewTransition: {skipTransition() { skipped = true; }}
            }));
            return !skipped;
        },
        closed: () => closed, menu, window, classes
    };
}

test('Nur der angeklickte Menülink animiert einmalig, der Browser folgt dem Link selbst', () => {
    const p = page();
    assert.equal(p.click('/calendar'), true);
    assert.equal(p.swap('/calendar'), true);
    assert.equal(p.swap('/calendar'), false);
    p.click('/admin');
    assert.equal(p.swap('/login'), false);
    p.click('/admin', {ctrlKey: true});
    assert.equal(p.swap('/admin'), false);
    assert.equal(p.click('/'), false);
    assert.equal(p.closed(), true);
});

test('Menü schließen und reduzierte Bewegung verhindern den Seitenübergang', () => {
    const p = page();
    p.click('/share');
    p.menu.dispatchEvent(new Event('hide.bs.offcanvas'));
    assert.equal(p.swap('/share'), false);
    const reduced = page({motion: false});
    assert.equal(reduced.click('/admin'), true);
    assert.equal(reduced.swap('/admin'), false);
});

test('Ohne View Transitions animiert nur das nächste passende Dokument im Tab', () => {
    const options = {native: false, storage: new Map()};
    const p = page(options);
    p.click('/companions');
    p.window.dispatchEvent(new Event('pagehide'));
    const target = page({...options, href: '/companions'});
    assert.equal(target.classes.has('menu-arrival'), true);
    target.menu.dispatchEvent(new Event('animationend'));
    assert.equal(target.classes.size, 0);
    assert.equal(page({...options, href: '/companions'}).classes.size, 0);
});
