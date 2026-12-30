const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {loadDashboard} = require('./support');

function weatherDisplay(time) {
    const toggle = {}, info = {}, detail = {}, image = {};
    const fields = {'#weather-toggle': toggle, '#weather-info': info, '#weather-detail': detail, '.weather-icon': image};
    const header = {querySelector: selector => fields[selector]};
    const context = loadDashboard({
        time,
        document: {
            addEventListener() {}, querySelector: () => header,
            querySelectorAll: () => [], getElementById: () => ({})
        },
        LiveState: class { constructor(view) { this.view = view; } }
    });
    return {context, header, toggle, info, detail, image};
}

test('Die Uhr wechselt nur am aktuellen Tag zwischen Stationszeit und Fahrtende zur gehenden Person', () => {
    const badges = ['07:21', '07:30'].map(time => {
        const badge = {
            querySelector: () => ({textContent: time}),
            classList: {toggle(name, on) { badge[name] = on; }}
        };
        return badge;
    });
    const ctx = loadDashboard({elements: badges});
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
    const {context: ctx, header, image, info} = weatherDisplay();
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
    assert.match(info.innerHTML, /0,64mm/);
});

test('Flocke, Schneeregen und kleine Mengen bleiben in der kompakten Wetteranzeige unterscheidbar', () => {
    const {context: ctx, header, toggle, info, detail} = weatherDisplay();
    const weather = {start: '07:20', end: '08:00', pop: .3, icon: 'snow', precipitation_type: 'snow',
        snow: .001, precipitation: .001, calculation_type: 'hourly'};
    ctx.renderWeather(header, weather, '2026-09-07');
    assert.equal(toggle.disabled, false);
    assert.match(toggle.ariaLabel, /Schnee/);
    assert.match(info.innerHTML, /route-snow/);
    assert.match(info.innerHTML, /100%/);
    assert.match(info.innerHTML, /<0,01mm/);
    assert.match(detail.textContent, /Wasseräquivalent/);
    ctx.renderWeather(header, {...weather, calculation_type: '15min'}, '2026-09-08');
    assert.match(detail.textContent, /15-Minuten-Prognose/);
    assert.match(info.innerHTML, /30%/);
    ctx.renderWeather(header, {...weather, precipitation_type: 'mixed', snow: .2, precipitation: .5,
        calculation_type: 'daily'}, '2026-09-08');
    assert.match(info.innerHTML, /route-sleet/);
    assert.match(info.innerHTML, /30%/);
    assert.match(info.innerHTML, /≈0,50mm/);
    assert.match(detail.textContent, /Regen 0,30 mm · Schnee 0,20 mm/);
    assert.match(detail.textContent, /ganzen Tag/);
    ctx.renderWeather(header, {...weather, precipitation: 0, snow: 0}, '2026-09-07');
    assert.match(info.innerHTML, />0%/);
});

test('Bei geöffneter App schaltet die Prognose mit der Serverzeit zum Fahrtbeginn um', () => {
    const {context, info} = weatherDisplay('07:19:59');
    vm.runInContext(`
        const data = {start: '07:20', end: '08:00', pop: .35, icon: 'rain', precipitation: .1};
        globalDailyStatus = {currentDate: live.snapshot.today, weather: {data}};
        renderWeather(document.querySelector('.summary-header'), data, globalDailyStatus.currentDate);
    `, context);
    assert.match(info.innerHTML, /35%/);
    vm.runInContext("live.view.clock('07:20:00')", context);
    assert.match(info.innerHTML, /100%/);
});

test('Bei ausbleibenden Wetterupdates verschwindet die Prozentangabe auch ohne Neuladen', () => {
    const {context, toggle, info, detail, image} = weatherDisplay('07:19:59');
    vm.runInContext(`
        const data = {start: '07:20', pop: .7, icon: 'rain', precipitation: .1, expires_at: 300,
            last_updated: '2026-09-07T07:00:00+02:00'};
        globalDailyStatus = {currentDate:'2026-09-07', weather: {data}};
        live.snapshot = {today: globalDailyStatus.currentDate, days: {'2026-09-07': globalDailyStatus}};
        live.view.clock('07:20:00', 300);
    `, context);
    assert.equal(info.textContent, 'Wetter veraltet');
    assert.equal(image.hidden, true);
    assert.equal(toggle.disabled, false);
    assert.match(detail.textContent, /Letzter Wetterstand/);
});

test('Nach Fahrtende bleibt der Wetterstand bei laufender App für heute sichtbar', () => {
    const {context, toggle, image, detail} = weatherDisplay('07:59:50');
    vm.runInContext(`
        const data = {start: '07:20', end: '08:00', icon: 'rain', precipitation: .42,
            expires_at: 300, last_updated: '2026-09-07T07:40:00+02:00'};
        globalDailyStatus = {currentDate: live.snapshot.today, weather: {data}};
        const tomorrow = {currentDate: '2026-09-08', weather: {data: {...data}}};
        live.snapshot.days = {[live.snapshot.today]: globalDailyStatus, '2026-09-08': tomorrow};
        renderWeather(document.querySelector('.summary-header'), data, globalDailyStatus.currentDate);
        live.view.clock('08:00:00', 300);
        live.view.clock('15:00:00', 25500);
    `, context);
    assert.equal(image.hidden, false);
    assert.match(toggle.ariaLabel, /Regen, 100%, 0,42 mm/);
    assert.match(detail.textContent, /07:20–08:00/);
    assert.equal(vm.runInContext('data.stale', context), false);
    assert.equal(vm.runInContext('tomorrow.weather.data.stale', context), true);
});
