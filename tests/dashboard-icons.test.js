const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('app/static/js/index.js', 'utf8');

function dashboard(elements = []) {
    const context = vm.createContext({
        document: {addEventListener() {}, querySelectorAll: () => elements},
        showLoadError() {}, LiveState: class {}
    });
    vm.runInContext(source + `
        live.snapshot = {today: '2026-09-07'};
        serverTime = '07:21:00';
    `, context);
    return context;
}

test('Die Uhr wechselt nur am aktuellen Tag zwischen Stationszeit und Fahrtende zur gehenden Person', () => {
    const badges = ['07:21', '07:30'].map(time => {
        const badge = {
            querySelector: () => ({textContent: time}),
            classList: {toggle(name, on) { badge[name] = on; }}
        };
        return badge;
    });
    const ctx = dashboard(badges);
    const day = {currentDate: '2026-09-07', schedule: {end: '08:00'}};
    ctx.updateTimeIcons(day);
    assert.deepEqual(badges.map(b => b.walking), [true, false]);
    ctx.updateTimeIcons({...day, currentDate: '2026-09-08'});
    assert.deepEqual(badges.map(b => b.walking), [false, false]);
    vm.runInContext("serverTime = '08:00:00'", ctx);
    ctx.updateTimeIcons(day);
    assert.deepEqual(badges.map(b => b.walking), [false, false]);
});

test('Das Wettersymbol folgt der Prognose und der Tropfen bleibt auch bei 0 % sichtbar', () => {
    const ctx = dashboard();
    const image = {}, info = {};
    const header = {querySelector: selector => selector === '.weather-icon' ? image : info};
    ctx.renderWeather(header, {icon: 'clear-day', pop: 0, precipitation: 0});
    assert.equal(image.src, '/static/icons/weather/clear-day.svg');
    assert.match(info.innerHTML, /route-drop/);
    assert.match(info.innerHTML, /0%/);
    ctx.renderWeather(header, null);
    assert.equal(image.hidden, true);
    assert.equal(info.textContent, 'Keine Wetterdaten');
    ctx.renderWeather(header, {icon: 'overcast-rain', pop: .8, precipitation: .64});
    assert.equal(image.hidden, false);
    assert.equal(image.src, '/static/icons/weather/overcast-rain.svg');
    assert.match(info.innerHTML, /route-drop/);
    assert.match(info.innerHTML, /80%/);
    assert.match(info.innerHTML, /0\.64mm/);
});
