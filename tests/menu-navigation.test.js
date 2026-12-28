const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const base = fs.readFileSync('app/static/js/base.js', 'utf8');
const script = base.slice(base.indexOf('function setupMenuNavigation'), base.indexOf(' // Main initialization'));
const template = fs.readFileSync('app/templates/base.html', 'utf8');
const arrival = template.match(/\(function prepareMenuArrival\(\)[\s\S]*?\}\)\(\);/)[0];

function page({motion = true, href = '/', storage = new Map(), type = 'navigate'} = {}) {
    const window = Object.assign(new EventTarget(), {matchMedia: () => ({matches: motion})});
    const menu = new EventTarget();
    const nav = new EventTarget();
    menu.querySelector = () => nav;
    const classes = new Set();
    const timers = new Map();
    let closed = false;
    vm.runInNewContext(arrival + '\n' + script, {
        window, location: {href}, performance: {getEntriesByType: () => [{type}]},
        document: {getElementById: () => menu, body: {classList: {
            add: name => classes.add(name),
            remove: (...names) => names.forEach(name => classes.delete(name)),
            replace(old, name) {
                if (!classes.delete(old)) return false;
                classes.add(name);
                return true;
            }
        }}},
        setTimeout(fn, ms) { timers.set(fn, ms); return fn; },
        clearTimeout(fn) { timers.delete(fn); },
        bootstrap: {Offcanvas: {getInstance: () => ({hide() { closed = true; }})}},
        sessionStorage: {
            getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value),
            removeItem: key => storage.delete(key)
        }
    });
    return {
        click(target, options = {}) {
            const link = {href: target, hasAttribute: () => target === href,
                setAttribute() {}, removeAttribute() {}};
            nav.closest = () => link;
            return nav.dispatchEvent(Object.assign(new Event('click', {cancelable: true}), {button: 0}, options));
        },
        keepsBackground(url) {
            let skipped = false;
            window.dispatchEvent(Object.assign(new Event('pageswap'), {
                activation: {entry: {url}},
                viewTransition: {skipTransition() { skipped = true; }}
            }));
            return !skipped;
        },
        leave() { window.dispatchEvent(new Event('pagehide')); },
        expire(ms) {
            for (const [fn, delay] of [...timers]) {
                if (delay === ms) { timers.delete(fn); fn(); }
            }
        },
        closed: () => closed, menu, window, classes
    };
}

function navigate(options = {}) {
    const storage = new Map();
    const source = page({storage});
    assert.equal(source.click('/admin'), true);
    source.leave();
    return page({storage, href: '/admin', ...options});
}

test('Menü und Inhalt animieren gemeinsam nach dem ersten Datenabruf', () => {
    const p = navigate();
    assert.deepEqual([...p.classes], ['menu-waiting']);
    p.window.revealMenuPage();
    p.menu.dispatchEvent(new Event('animationcancel')); // Ladesymbol verschwindet
    assert.deepEqual([...p.classes], ['menu-arrival', 'menu-content']);
    p.menu.dispatchEvent(new Event('animationend'));
    p.expire(450);
    assert.equal(p.menu.inert, false);
    assert.equal(p.classes.size, 0);
});

test('Bei langsamer Antwort geht das Menü vorab zu und der Inhalt animiert erst bei Ankunft', () => {
    const p = navigate();
    p.expire(1000);
    assert.deepEqual([...p.classes], ['menu-arrival']);
    p.expire(450);
    assert.equal(p.menu.inert, false);
    p.window.revealMenuPage();
    assert.deepEqual([...p.classes], ['menu-content']);
    p.leave();
    assert.equal(p.classes.size, 0);
});

test('Keine Animation für Umleitung, Verlauf, Neuladen und reduzierte Bewegung', () => {
    for (const options of [{href: '/login'}, {type: 'reload'}, {type: 'back_forward'}, {motion: false}]) {
        assert.equal(navigate(options).classes.size, 0);
    }
});

test('Nur der erste passende Aufruf im selben Tab animiert', () => {
    const storage = new Map();
    const p = page({storage});
    assert.equal(p.click('/'), false);
    assert.equal(p.closed(), true);
    p.click('/admin', {ctrlKey: true});
    p.leave();
    assert.equal(storage.size, 0);
    p.click('/companions');
    p.menu.dispatchEvent(new Event('hide.bs.offcanvas'));
    p.leave();
    assert.equal(storage.size, 0);
    p.click('/calendar');
    p.leave();
    const target = page({storage, href: '/calendar'});
    assert.equal(target.classes.has('menu-waiting'), true);
    assert.equal(page({storage, href: '/calendar'}).classes.size, 0);
});

test('Nur das gewählte Menüziel übernimmt den bisherigen Hintergrund', () => {
    const p = page();
    assert.equal(p.keepsBackground('/admin'), false);
    p.click('/admin');
    assert.equal(p.keepsBackground('/admin'), true);
    assert.equal(p.keepsBackground('/login'), false);
    p.menu.dispatchEvent(new Event('hide.bs.offcanvas'));
    assert.equal(p.keepsBackground('/admin'), false);
    p.click('/calendar');
    p.leave();
    assert.equal(p.keepsBackground('/calendar'), false);
});
