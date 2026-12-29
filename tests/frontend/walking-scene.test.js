const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readApp} = require('./support');

function setup() {
    const host = {};
    const document = {
        documentElement: {dataset: {}},
        getElementById: () => host,
        addEventListener() {},
        createElement: () => ({setAttribute() {}, classList: {add() {}}})
    };
    const motion = {matches: false};
    const context = {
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
    assert.equal(children[0].className, 'station-climber');
    assert.match(children[0].innerHTML, /<svg/);
});
