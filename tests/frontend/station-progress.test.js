const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {loadDashboard} = require('./support');

function dashboard(...stations) {
    const cards = stations.map((people, index) => {
        const marker = {setAttribute() {}};
        const header = {
            marker,
            querySelector() { return marker; }
        };
        const card = {
            dataset: {stationId: String(index + 1)}, header, people,
            classList: {toggle(name, on) { card[name] = on; }},
            querySelector(selector) {
                if (selector === '.station-header') return header;
                return this.people.includes(selector.replace('.participant-status-', '')) ? {} : null;
            }
        };
        return card;
    });
    const context = loadDashboard({today: '2026-12-28', time: '07:30:00', elements: cards});
    vm.runInContext(`
        live.state = 'connected';
        globalDailyStatus = {currentDate: live.snapshot.today, isWalkingBusDay: true, schedule: {end: '08:00'}};
    `, context);
    function refresh(code = '') {
        vm.runInContext(code + ';updateStationProgress(false)', context);
        return cards.map(card => card.dataset.progress);
    }
    const climbs = [];
    context.walkingScene = {climb: card => climbs.push(card.dataset.stationId)};
    return {cards, refresh, climbs, animate: id => context.updateStationProgress(true, id)};
}

test('Offene Stationen behalten den Bus, nur vollständig anwesende Gruppen erhalten einen Haken', () => {
    const view = dashboard(['attending', 'active'], [], ['inactive'], ['attending', 'inactive'], ['active']);
    assert.deepEqual(view.refresh(), ['default', 'default', 'default', 'ready', 'default']);
    const first = view.cards[0];
    assert.match(first.header.marker.className, /fa-bus-simple/);
    assert.equal(view.cards[3]['station-completed'], false);
    first.people[1] = 'attending';
    view.animate();
    assert.equal(first['station-completed'], true);
    assert.match(first.header.marker.className, /fa-check/);
    assert.match(view.cards[4].header.marker.className, /fa-bus-simple/);
    first.people[1] = 'active';
    view.animate();
    assert.equal(first['station-completed'], false);
    assert.match(first.header.marker.className, /fa-bus-simple/);
});

test('Keine Startfreigabe ohne aktuelle Daten oder außerhalb der heutigen Fahrt', () => {
    for (const change of ["live.state = 'disconnected'", "live.state = 'reconnecting'",
        "globalDailyStatus.currentDate = '2026-12-29'", 'globalDailyStatus.isWalkingBusDay = false',
        "serverTime = '08:01:00'"]) {
        const view = dashboard(['attending'], ['active']);
        assert.deepEqual(view.refresh(), ['ready', 'default']);
        assert.deepEqual(view.refresh(change), ['default', 'default']);
        for (const card of view.cards) assert.match(card.header.marker.className, /fa-bus-simple/);
    }
});

test('Eine Station ohne Anmeldungen bleibt neutral', () => {
    const view = dashboard(['attending'], ['active']);
    view.cards[1].people[0] = 'inactive';
    assert.deepEqual(view.refresh(), ['ready', 'default']);
    view.cards[1].people[0] = 'attending';
    assert.deepEqual(view.refresh(), ['ready', 'ready']);
});

test('Die letzte Station schaltet ihren Linienabschnitt unabhängig von den vorherigen um', () => {
    const view = dashboard(['attending'], ['active'], ['active', 'inactive']);
    const last = view.cards[2];
    assert.deepEqual(view.refresh(), ['ready', 'default', 'default']);
    last.people[0] = 'attending';
    view.animate();
    assert.deepEqual(view.cards.map(card => card.dataset.progress), ['ready', 'default', 'ready']);
    assert.match(last.header.marker.className, /fa-check/);
    last.people[1] = 'active';
    view.animate();
    assert.deepEqual(view.cards.map(card => card.dataset.progress), ['ready', 'default', 'default']);
    assert.match(last.header.marker.className, /fa-bus-simple/);
});

test('Nur die neue, vom Server gemeldete vollständige Station startet die Animation', () => {
    const view = dashboard(['attending'], ['active'], ['active']);
    view.refresh();
    assert.deepEqual(view.climbs, []);
    view.cards[1].people[0] = 'attending';
    view.cards[2].people[0] = 'attending';
    view.animate(2);
    view.animate(2);
    view.refresh();
    assert.deepEqual(view.climbs, ['2']);
});
