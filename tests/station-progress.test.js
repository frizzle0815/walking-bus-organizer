const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('app/static/js/index.js', 'utf8');

function dashboard(...stations) {
    const cards = stations.map(people => {
        const marker = {setAttribute() {}};
        const header = {
            dataset: {}, marker,
            classList: {toggle(name, on) { header[name] = on; }},
            querySelector() { return marker; }
        };
        return {
            header, people,
            querySelector(selector) {
                if (selector === '.station-header') return header;
                return this.people.includes(selector.replace('.participant-status-', '')) ? {} : null;
            }
        };
    });
    const context = vm.createContext({
        document: {addEventListener() {}, querySelectorAll: () => cards},
        showLoadError() {}, LiveState: class {}
    });
    vm.runInContext(source + `
        live.snapshot = {today: '2026-12-28'};
        live.state = 'connected';
        serverTime = '07:30:00';
        globalDailyStatus = {currentDate: live.snapshot.today, isWalkingBusDay: true, schedule: {end: '08:00'}};
    `, context);
    function refresh(code = '') {
        vm.runInContext(code + ';updateStationProgress(false)', context);
        return cards.map(card => card.header.dataset.progress);
    }
    return {cards, refresh, animate: () => context.updateStationProgress(true)};
}

test('Nur angemeldete Kinder zählen, der Pfeil überspringt leere und vollständige Stationen', () => {
    const view = dashboard(['attending', 'active'], [], ['inactive'], ['attending', 'inactive'], ['active'], ['active']);
    assert.deepEqual(view.refresh(), ['next', 'default', 'default', 'ready', 'default', 'default']);
    const first = view.cards[0];
    assert.equal(view.cards[3].header['station-completed'], false);
    first.people[1] = 'attending';
    view.animate();
    assert.equal(first.header['station-completed'], true);
    assert.match(first.header.marker.className, /fa-check/);
    assert.deepEqual(view.refresh(), ['ready', 'default', 'default', 'ready', 'next', 'default']);
    assert.match(view.cards[4].header.marker.className, /fa-arrow-right/);
    first.people[1] = 'active';
    view.animate();
    assert.equal(first.header['station-completed'], false);
    assert.deepEqual(view.refresh(), ['next', 'default', 'default', 'ready', 'default', 'default']);
});

test('Keine Startfreigabe ohne aktuelle Daten oder außerhalb der heutigen Fahrt', () => {
    for (const change of ["live.state = 'disconnected'", "live.state = 'reconnecting'",
        "globalDailyStatus.currentDate = '2026-12-29'", 'globalDailyStatus.isWalkingBusDay = false',
        "serverTime = '08:01:00'"]) {
        const view = dashboard(['attending'], ['active']);
        assert.deepEqual(view.refresh(), ['ready', 'next']);
        assert.deepEqual(view.refresh(change), ['default', 'default']);
        for (const card of view.cards) assert.match(card.header.marker.className, /fa-bus-simple/);
    }
});

test('Ohne offene Anmeldungen gibt es keinen Pfeil', () => {
    const view = dashboard(['attending'], ['active']);
    view.cards[1].people[0] = 'inactive';
    assert.deepEqual(view.refresh(), ['ready', 'default']);
    view.cards[1].people[0] = 'attending';
    assert.deepEqual(view.refresh(), ['ready', 'ready']);
});
