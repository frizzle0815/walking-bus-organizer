const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readApp, loadDashboard} = require('./support');

const source = readApp('static/js/companion-route.js') + '\n' + readApp('static/js/companions.js');

async function render(days, activeWeekdays, companions, filter = 'all') {
    const nodes = {};
    const handlers = {};
    const root = {
        querySelector(key) {
            if (key.startsWith(".calendar")) return null;
            return nodes[key] ??= {addEventListener() {}};
        },
        querySelectorAll() { return []; },
        setAttribute() {}, addEventListener(key, fn) { handlers[key] = fn; }
    };
    const stations = [{id: 1, name: 'Start'}, {id: 2, name: 'Kirche'}, {id: 3, name: 'A & B <Markt>'}];
    const page = {days, stations, activeWeekdays, today: days[0].date, minCompanions: 1, companions: companions ?? []};
    vm.runInNewContext(source, {
        document: {getElementById: () => root}, window: {addEventListener() {}},
        AbortController, URLSearchParams, setTimeout, clearTimeout,
        createDayEditor() {},
        fetchWithAuth: async () => ({ok: true, json: async () => page})
    });
    await new Promise(setImmediate);
    if (companions) {
        handlers.click({target: {closest: () => ({dataset: {action: 'tab', key: 'people'}})}});
        if (filter !== 'all') handlers.change({target: {id: 'peopleFilter', value: filter}});
    }
    return nodes['#panel'].innerHTML;
}

const weekdays = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday'];
function twoWeeks() {
    return Array.from({length: 14}, (_, i) => ({
        date: '2027-03-' + String(i + 1).padStart(2, '0'),
        isActive: i % 7 < 5, companions: [], plannedIds: []
    }));
}

test('Feste und individuelle Dienste stehen gemeinsam vor den Springern, jeweils A–Z', async () => {
    const people = [
        {id: 1, name: 'Zora', monday: true, wednesday: true, customSchedules: []},
        {id: 2, name: 'Theo', is_substitute: true, customSchedules: []},
        {id: 3, name: 'Änne', customSchedules: [{weekday: 4, interval_weeks: 2}]},
        {id: 4, name: 'Ben', is_substitute: true, customSchedules: []},
        {id: 5, name: 'Clara', tuesday: true, customSchedules: [{weekday: 4, interval_weeks: 3}]}
    ];
    const list = filter => render(twoWeeks(), weekdays, people, filter);
    const ids = html => Array.from(html.matchAll(/data-action="person" data-id="(\d+)"/g), m => +m[1]);
    const all = await list();
    assert.deepEqual(ids(all), [3, 5, 1, 4, 2]);
    assert.match(all, /Mit festen Tagen<span>3<\/span>/);
    assert.match(all, /Springer<span>2<\/span>/);
    assert.match(all, /Alle 2 Wochen/);
    assert.equal((all.match(/class="weekStrip/g) || []).length, 3);
    assert.deepEqual(ids(await list('regular')), [3, 5, 1]);
    const spring = await list('spring');
    assert.deepEqual(ids(spring), [4, 2]);
    assert.doesNotMatch(spring, /id="group-regular"|weekStrip/);
    assert.deepEqual(ids(await list('4')), [3, 5]);
    assert.match(await list('3'), /Keine passenden Begleiter/);
});

test('Dienstplan trennt Absage, Ferien und offene Dienste und zeigt Notizen nur als Symbol', async () => {
    const days = twoWeeks();
    Object.assign(days[0], {isActive: false, reasonType: 'MANUAL_OVERRIDE',
        reasonInfo: {reason: 'Sturm'}, note: 'Keine Anzeige im Raster'});
    Object.assign(days[1], {isActive: false, reasonType: 'HOLIDAY', reasonInfo: {reason: 'Ferien'}});
    days[5].note = 'Keine Anzeige im Raster';
    const html = await render(days, weekdays);
    assert.doesNotMatch(html, /scrollable|Keine Anzeige im Raster|>Sa<|>So</);
    assert.equal((html.match(/data-action="date"/g) || []).length, 10);
    const cells = html.split('<button type="button" data-action="date"');
    assert.match(cells[1], /day cancelled/);
    assert.match(cells[1], /bi-sticky.*bi-pencil/);
    assert.match(cells[2], /day off/);
    assert.match(cells[3], /day open/);
});

test('Nur Wochentage mit regulären oder zusätzlichen Fahrten erscheinen, ab sechs Spalten scrollbar', async () => {
    const days = twoWeeks();
    days[13].isActive = true;
    const six = await render(days, weekdays);
    assert.match(six, /calendar scrollable" style="--columns:6/);
    assert.match(six, />So</);
    assert.doesNotMatch(six, />Sa</);
    days[5].isActive = true;
    const seven = await render(days, weekdays);
    assert.match(seven, /calendar scrollable" style="--columns:7/);
    assert.equal((seven.match(/data-action="date"/g) || []).length, 14);
    days.forEach(day => { day.isActive = false; });
    const short = await render(days, ['tuesday', 'thursday']);
    assert.equal((short.match(/data-action="date"/g) || []).length, 4);
    assert.doesNotMatch(short, /scrollable|>Mo<|>Mi<|>Fr</);
});

test('Teilstrecken zählen voll, nur Änderungen am Datum erhalten einen Stift', async () => {
    const days = twoWeeks();
    for (const [i, route] of [{from: 2}, {to: 3}, {from: 2, to: 3}, undefined].entries()) {
        Object.assign(days[i], {companions: [{id: 5, name: 'Anna', route}],
            plannedIds: [5], plannedRoutes: {5: {from: 2}}});
    }
    const cells = (await render(days, weekdays)).split('<button type="button" data-action="date"');
    assert.match(cells[1], /class="routeTag">ab Kirche</);
    assert.doesNotMatch(cells[1], /bi-pencil|missing/);
    assert.match(cells[2], /class="routeTag">bis A &amp; B &lt;Markt&gt;</);
    assert.match(cells[3], /Kirche → A &amp; B/);
    assert.doesNotMatch(cells[4], /routeTag/);
    for (const cell of cells.slice(2, 5)) {
        assert.match(cell, /bi-pencil/);
        assert.doesNotMatch(cell, /missing|Vertretung/);
    }
});

test('Übersicht nennt Stationen und Rhythmus je Wochentag und bei Springern', async () => {
    const people = [
        {id: 1, name: 'Anna', tuesday: true, weeklyRoutes: {tuesday: {from: 2}},
            customSchedules: [{weekday: 0, interval_weeks: 2}]},
        {id: 2, name: 'Ben', customSchedules: [{weekday: 3, interval_weeks: 2, route: {to: 3}}]},
        {id: 3, name: 'Chris', is_substitute: true, weeklyRoutes: {spring: {from: 2}}, customSchedules: []},
        {id: 4, name: 'Dana', monday: true, weeklyRoutes: {monday: {from: 2, to: 3}}, customSchedules: []},
        {id: 5, name: 'Eva', monday: true, customSchedules: []},
    ];
    const html = await render(twoWeeks(), weekdays, people);
    const descriptions = Array.from(html.matchAll(/<span class="desc">([^<]+)<\/span>/g), m => m[1]);
    assert.deepEqual(descriptions, [
        'Mo: Ganze Strecke, alle 2 Wochen', 'Di: ab Kirche',
        'Bis A &amp; B &lt;Markt&gt;, alle 2 Wochen', 'Von Kirche bis A &amp; B &lt;Markt&gt;', 'Ab Kirche',
    ]);
    assert.match(html, /aria-label="Anna, Montag: Ganze Strecke, alle 2 Wochen, Dienstag: ab Kirche, bearbeiten"/);
});

test('Startseite sortiert je Strecke alphabetisch, auch bei Vertretungen', () => {
    const dashboard = loadDashboard();
    vm.runInContext(readApp('static/js/companion-route.js'), dashboard);
    const people = [
        {id: 1, name: 'Ben', route: {from: 1, to: 2}},
        {id: 2, name: 'Zoe', is_cover: true},
        {id: 3, name: 'Anna', route: {to: 2}, is_cover: true},
        {id: 4, name: 'Änne', route: {}},
    ];
    const result = dashboard.dashboardCompanions(people, [{id: 1, name: 'Park'}, {id: 2, name: 'Kirche'}]);
    assert.deepEqual(result.map(row => row.person.id), [4, 2, 3, 1]);
    assert.deepEqual(result.map(row => row.section), ['', '', 'bis Kirche', 'von Park bis Kirche']);
    assert.deepEqual(people.map(person => person.id), [1, 2, 3, 4]);
});
