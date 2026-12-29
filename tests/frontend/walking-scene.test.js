const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readApp} = require('./support');

function setup(random = Math.random) {
    const host = {};
    const document = {
        documentElement: {dataset: {}},
        getElementById: () => host,
        addEventListener() {},
        createElement() {
            const node = {setAttribute() {}};
            node.classList = {add(value) { node.className += ' ' + value; }};
            return node;
        }
    };
    const motion = {matches: false};
    const context = {
        Math: Object.assign(Object.create(Math), {random}),
        document, window: {addEventListener() {}}, matchMedia: () => motion,
        MutationObserver: class {observe() {}}, requestAnimationFrame: fn => fn(), setTimeout() {}
    };
    vm.runInNewContext(readApp('static/js/walking-scene.js'), context);
    return {scene: context.walkingScene, host, document, motion};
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
    let rolls;
    const {scene} = setup(() => rolls.shift());
    function variant(data, roll, style = 0) {
        rolls = [0, roll, style];
        scene.render('2026-04-15', data);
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
