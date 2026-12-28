const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('app/static/js/companions.js', 'utf8');

async function render(days, activeWeekdays) {
    const nodes = {};
    const root = {
        querySelector(key) {
            if (key.startsWith(".calendar")) return null;
            return nodes[key] ??= {addEventListener() {}};
        },
        querySelectorAll() { return []; },
        setAttribute() {}, addEventListener() {}
    };
    const page = {days, activeWeekdays, today: days[0].date, minCompanions: 1, companions: []};
    vm.runInNewContext(source, {
        document: {getElementById: () => root}, window: {addEventListener() {}},
        AbortController, URLSearchParams, setTimeout, clearTimeout,
        createDayEditor() {},
        fetchWithAuth: async () => ({ok: true, json: async () => page})
    });
    await new Promise(setImmediate);
    return nodes['#panel'].innerHTML;
}

const weekdays = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday'];
function twoWeeks() {
    return Array.from({length: 14}, (_, i) => ({
        date: '2027-03-' + String(i + 1).padStart(2, '0'),
        isActive: i % 7 < 5, companions: [], plannedIds: []
    }));
}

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
    assert.match(cells[1], /fa-note-sticky.*fa-pen/);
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
