const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {loadDashboard} = require('./support');

function dashboard() {
    const events = {};
    const listen = (name, fn) => { events[name] = fn; };
    const document = {
        hidden: false, addEventListener: listen,
        getElementById: () => ({style: {}, replaceChildren() {}})
    };
    const window = {addEventListener: listen};
    let now = '2026-09-07T21:59:00Z';
    const ctx = loadDashboard({
        document, window, retryLoad: {}, initialLoadTimer: 0, clearTimeout() {},
        Date: class extends Date { constructor() { super(now); } },
        LiveState: class { constructor(view) { this.view = view; } start() {} }
    });
    const live = vm.runInContext('live', ctx);
    ctx.renderFullView = ctx.updateLocks = ctx.storeToday = () => {};
    ctx.setupGuide = ctx.setupModalHandling = ctx.initializeSizeControls = () => {};
    vm.runInContext('pwaInitialized = true', ctx);
    events.DOMContentLoaded();
    function refresh(today = '2026-09-07') {
        const dates = [today, '2026-09-08', '2026-09-09'];
        live.snapshot = {
            today, timezone: 'Europe/Berlin', stations: [],
            days: Object.fromEntries(dates.map(currentDate => [currentDate, {currentDate}]))
        };
        live.view.render(live.snapshot);
    }
    refresh();
    return {events, document, refresh, select: ctx.selectDay, current: () => window.appState.currentDate,
        midnight() { now = '2026-09-07T22:01:00Z'; }};
}

test('Zurück zur App zeigt sofort heute, auch über Mitternacht in der Zeitzone des Busses', () => {
    const {events, document, current, select, refresh, midnight} = dashboard();
    select('2026-09-09');
    refresh();
    assert.equal(current(), '2026-09-09');
    document.hidden = true;
    events.visibilitychange();
    midnight();
    document.hidden = false;
    events.visibilitychange();
    assert.equal(current(), '2026-09-08');
    refresh('2026-09-08');
    assert.equal(current(), '2026-09-08');
});

test('Fensterfokus und Wiederherstellung aus dem Seitencache setzen die Tagesauswahl zurück', () => {
    const {events, current, select, refresh} = dashboard();
    select('2026-09-09');
    events.focus();
    assert.equal(current(), '2026-09-07');
    select('2026-09-08');
    events.pageshow({persisted: false});
    assert.equal(current(), '2026-09-08');
    events.pageshow({persisted: true});
    assert.equal(current(), '2026-09-07');
    select('2026-09-09');
    refresh();
    assert.equal(current(), '2026-09-09');
});
