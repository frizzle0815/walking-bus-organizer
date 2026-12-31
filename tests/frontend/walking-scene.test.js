const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readApp} = require('./support');

function setup(random = Math.random, stations = null) {
    const timers = new Map();
    const events = {};
    const host = {
        addEventListener(name, fn) { events[name] = fn; },
        classList: {contains: () => false},
        querySelectorAll: () => []
    };
    const document = {
        documentElement: {dataset: {}},
        getElementById: id => id === 'stations' ? stations : host,
        querySelectorAll: () => [],
        addEventListener(name, fn) { events[name] = fn; },
        createElement() {
            const node = {
                style: {setProperty(key, value) { this[key] = value; }},
                setAttribute() {},
                remove() { this.removed = true; }
            };
            node.classList = {add(value) { node.className += ' ' + value; }};
            return node;
        }
    };
    const motion = {matches: false, addEventListener(name, fn) { events.motion = fn; }};
    const context = {
        Math: Object.assign(Object.create(Math), {random}),
        document, window: {innerHeight: 700, addEventListener() {}}, matchMedia: () => motion,
        MutationObserver: class {observe() {}}, requestAnimationFrame: fn => fn(),
        setTimeout(fn, delay) { timers.set(fn, delay); return fn; },
        clearTimeout(fn) { timers.delete(fn); }
    };
    vm.runInNewContext(readApp('static/js/walking-scene.js'), context);
    return {scene: context.walkingScene, host, document, motion, timers, events};
}

test('Die Fahrt bestimmt Jahreszeit und Kleidung auch über den Jahreswechsel', () => {
    const {conditions} = setup().scene;
    const seasons = Array.from({length: 12}, (_, i) =>
        conditions('2026-' + String(i + 1).padStart(2, '0') + '-01').season);
    assert.deepEqual(seasons, [3, 3, 0, 0, 0, 1, 1, 1, 2, 2, 2, 3]);
    assert.ok(conditions('2026-07-01').hot);
    assert.ok(conditions('2026-07-01', {temperature_c: 0}).cold);
    assert.ok(conditions('2026-12-01').cold);
    assert.ok(conditions('2026-04-01', {temperature_c: 20}).hot);
});

test('Wind, Regen, Schnee und veraltete Daten wechseln das Motiv', () => {
    const {host, scene, document} = setup();
    function draw(data) {
        scene.render('2026-05-01', data);
        return host.innerHTML;
    }
    const rain = {precipitation: 0.1, wind_kmh: 28};
    assert.match(draw(rain), /class="fly"/);
    assert.match(draw({...rain, wind_kmh: 27}), /class="rain"/);
    assert.doesNotMatch(host.innerHTML, /class="fly"/);
    assert.match(draw({...rain, precipitation_type: 'mixed'}), /class="flake"/);
    assert.doesNotMatch(host.innerHTML, /class="rain"/);
    assert.equal(draw({...rain, stale: true}), draw(null));
    assert.match(draw({icon: 'clear-day'}), /class="flutter"/);
    document.documentElement.dataset.bsTheme = 'dark';
    assert.match(draw({icon: 'clear-day'}), /class="twinkle"/);
});

test('Jedes Kind blinzelt unabhängig mit neu ausgeloster Pause', () => {
    const rolls = [.8, .1, .4, .9, .2, .7, .8, .1];
    const {host, scene, document, timers, events} = setup(() => rolls.shift());
    const kids = Array.from({length: 6}, () => {
        const classes = new Set();
        return {classList: {
            add: name => classes.add(name), remove: name => classes.delete(name),
            contains: name => classes.has(name)
        }};
    });
    host.querySelectorAll = selector => selector === '.blink' ? kids :
        kids.filter(kid => kid.classList.contains('blinking'));
    scene.render('2026-04-13');
    assert.equal(host.innerHTML.match(/class="blink"/g).length, 6);
    assert.deepEqual([...timers.values()], [4900, 1050, 2700, 5450, 1600, 4350]);
    const first = [...timers.keys()][1];
    timers.delete(first);
    first();
    assert.deepEqual(host.querySelectorAll('.blinking'), [kids[1]]);
    scene.render('2026-04-13');
    assert.equal(timers.size, 5);
    events.animationend({animationName: 'wb-blink', target: kids[1]});
    assert.equal([...timers.values()].at(-1), 7200);
    const again = [...timers.keys()].at(-1);
    timers.delete(again);
    again();
    events.animationend({animationName: 'wb-blink', target: kids[1]});
    assert.equal([...timers.values()].at(-1), 4400);
    document.hidden = true;
    events.visibilitychange();
    assert.equal(timers.size, 0);
});

test('Im Hintergrund und bei reduzierter Bewegung startet kein Kletterkind', () => {
    const {scene, document, motion} = setup();
    const children = [];
    const card = {append: node => children.push(node)};
    scene.render('2026-09-01');
    document.hidden = true;
    scene.climb(card);
    document.hidden = false;
    motion.matches = true;
    scene.climb(card);
    assert.equal(children.length, 0);
    motion.matches = false;
    scene.climb(card);
    assert.match(children[0].className, /^station-climber /);
    assert.match(children[0].innerHTML, /<svg/);
});

test('Kletterarten, Abrutschen und Schirmflug sind auch bei trockenem Wetter möglich', () => {
    let rolls = [.9];
    const {scene} = setup(() => rolls.shift());
    function variant(data, roll, style = 0) {
        scene.render('2026-04-15', data);
        rolls = [0, roll, style];
        const card = {append(node) { this.node = node; }};
        scene.climb(card);
        const motion = card.node.className.split(' ')[1];
        assert.equal(card.node.innerHTML.includes('class="canopy"'), ['gust', 'glide'].includes(motion));
        assert.equal(card.node.innerHTML.includes('class="surprise"'), motion === 'gust');
        return motion;
    }
    const dry = {icon: 'clear-day'};
    assert.equal(variant(dry, .1), 'glide');
    assert.equal(variant(dry, .25), 'slip');
    assert.deepEqual([.1, .5, .9].map(style => variant(dry, .9, style)), ['climb', 'bound', 'peek']);
    const rain = {precipitation: 1};
    assert.equal(variant(rain, .39), 'glide');
    assert.equal(variant(rain, .4), 'slip');
    assert.equal(variant(rain, .7), 'climb');
    assert.equal(variant({...rain, wind_kmh: 28}, .2), 'gust');
    assert.equal(variant({wind_kmh: 30}, .1), 'gust');
    assert.equal(variant({wind_kmh: 30, stale: true}, .1), 'glide');
});

test('Öffnen, Tageswechsel und Live-Daten teilen sich einen Timer ohne Besuchssperre', () => {
    const rolls = [.6, .5, .2, .19, .5, .1, .9, .59, 0];
    const {scene, document, timers, events} = setup(() => rolls.shift(), {});
    scene.render('2026-04-13');
    assert.deepEqual([...timers.values()], [37500]);
    scene.render('2026-04-13', {precipitation: 1});
    scene.render('2026-04-14');
    assert.deepEqual([...timers.values()], [37500]);
    scene.render('2026-04-15');
    assert.deepEqual([...timers.values()], [2000]);
    scene.render('2026-04-16');
    assert.deepEqual([...timers.values()], [2000]);
    document.hidden = true;
    events.visibilitychange();
    assert.equal(timers.size, 0);
    document.hidden = false;
    events.visibilitychange();
    scene.render('2026-04-16');
    assert.deepEqual([...timers.values()], [1000]);
    assert.equal(rolls.length, 0);
});

function visits(showcase = false) {
    const state = setup(() => .1, {dataset: {showcase: String(showcase)}});
    const {scene, document, timers} = state;
    const shown = [];
    const headers = [25, 100, 200, 680].map(top => ({
        parentElement: {dataset: {stationId: String(top)}},
        getBoundingClientRect: () => ({top, bottom: top + 40, left: 30, width: 300}),
        contains(item) { return item === this; },
        append: node => shown.push({top, node})
    }));
    document.elementFromPoint = (x, y) => headers.find(header => header.getBoundingClientRect().top === y - 2);
    document.querySelector = () => null;
    document.querySelectorAll = selector => selector.includes('station-header') ? headers : [];
    scene.render('2026-04-13');
    function run(delay) {
        const callback = [...timers.keys()].find(fn => timers.get(fn) === delay);
        assert.ok(callback, 'Timer für ' + delay + ' ms fehlt');
        timers.delete(callback);
        callback();
    }
    return {...state, shown, run};
}

test('Nur sichtbare Schilder, Dialoge und Kletterkind haben Vorrang, erneutes Öffnen ohne Sperre', () => {
    const {scene, document, timers, events, shown, run} = visits();
    document.querySelector = selector => selector.includes('dialog[open]');
    run(1200);
    document.querySelector = selector => selector.includes('.station-climber');
    run(2000);
    assert.equal(shown.length, 0);
    document.querySelector = () => null;
    document.elementFromPoint = () => document.querySelectorAll('.station-header')[2];
    run(2000);
    assert.equal(shown.length, 1);
    assert.equal(shown[0].top, 200);
    const visitor = shown[0].node;
    for (const part of ['hello', 'giggle', 'eyes-open', 'eyes-closed']) {
        assert.ok(visitor.innerHTML.includes(`class="${part}"`));
    }
    assert.equal(visitor.style['--visit-duration'], '5000ms');
    assert.deepEqual([...timers.values()], [5200, 27500]);
    scene.climb({append() {}});
    assert.ok(visitor.removed);
    document.hidden = true;
    events.visibilitychange();
    document.hidden = false;
    events.visibilitychange();
    run(1200);
    assert.equal(shown.length, 2);
});

for (const showcase of [false, true]) {
    test((showcase ? 'Demo' : 'App') + ' wechselt regelmäßig Kind, Platz und Station', () => {
        const {shown, run, motion, events, timers} = visits(showcase);
        run(showcase ? 660 : 1200);
        run(5200);
        assert.ok(shown[0].node.removed);
        run(showcase ? 8400 : 27500);
        assert.deepEqual(shown.map(item => item.top), [100, 200]);
        assert.notEqual(shown[0].node.innerHTML, shown[1].node.innerHTML);
        assert.notEqual(shown[0].node.style.left, shown[1].node.style.left);
        motion.matches = true;
        events.motion();
        assert.ok(shown[1].node.removed);
        assert.equal(timers.size, 0);
    });
}

test('Jede Runde zeigt alle fünf Gesten mit passender Figur und Dauer', () => {
    const {shown, run} = visits();
    const parts = {
        wave: 'giggle',
        kiss: 'peek-heart',
        startle: 'peek-left',
        hat: 'peek-hat',
        tongue: 'peek-tongue',
    };
    let previous;
    for (let round = 0; round < 2; round++) {
        const seen = new Set();
        for (let index = 0; index < 5; index++) {
            run(shown.length ? 27500 : 1200);
            const {node} = shown.at(-1);
            const gesture = node.className.split('visit-')[1];
            assert.notEqual(gesture, previous);
            assert.ok(node.innerHTML.includes(`class="${parts[gesture]}"`));
            const duration = gesture === 'tongue' ? 2700 : 5000;
            assert.equal(node.style['--visit-duration'], duration + 'ms');
            run(duration + 200);
            assert.ok(node.removed);
            seen.add(gesture);
            previous = gesture;
        }
        assert.deepEqual(seen, new Set(Object.keys(parts)));
    }
});
