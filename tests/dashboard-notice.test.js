const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('app/static/js/index.js', 'utf8');
const today = '2026-09-07';
const regular = {currentDate: today, isWalkingBusDay: true, stateReason: 'ACTIVE', schedule: {end: '08:00'}};
const extra = {...regular, stateReason: 'MANUAL_OVERRIDE', holidayData: {name: 'Ferien'}, reason: 'Ferienfahrt'};
const ended = 'Der Walking Bus hat heute bereits stattgefunden.';

function dashboard(time) {
    const context = vm.createContext({document: {addEventListener() {}}, showLoadError() {}, LiveState: class {}});
    vm.runInContext(source + `\nlive.snapshot = {today: '${today}'}; serverTime = '${time}';`, context);
    return context;
}

test('Sonderfahrt zeigt vor Fahrtende den Grund, ab Fahrtende nur noch den Abschluss', () => {
    const before = dashboard('07:59:59');
    assert.equal(before.busNotice(regular), '');
    assert.equal(before.busNotice(extra), 'Heute findet der Walking Bus statt.\nFerienfahrt');
    const after = dashboard('08:00:00');
    assert.equal(after.busNotice(regular), ended);
    assert.equal(after.busNotice(extra), ended);
    assert.equal(after.busNotice({...extra, stateReason: 'TIME_PASSED', isWalkingBusDay: false, schedule: null}), ended);
});

test('Absagen, Ferien, freie Tage und fehlender Fahrplan bleiben auch nach der Endzeit erkennbar', () => {
    const {busNotice} = dashboard('15:00:00');
    const off = {...extra, isWalkingBusDay: false, reason: 'Sturm'};
    assert.equal(busNotice(off), 'Heute findet kein Walking Bus statt.\nSturm');
    assert.equal(busNotice({...off, stateReason: 'HOLIDAY'}), 'Heute findet kein Walking Bus statt.\nFerien');
    assert.equal(busNotice({...off, stateReason: 'INACTIVE_WEEKDAY'}), 'Heute findet kein Walking Bus statt.');
    assert.equal(busNotice({...off, stateReason: 'WEEKEND'}), 'Am Wochenende findet kein Walking Bus statt.');
    assert.equal(busNotice({...off, stateReason: 'NO_SCHEDULE'}), 'Keine Planung angelegt.');
});

test('Künftige Tage verwenden den gewählten Wochentag und bleiben unabhängig von der Uhrzeit', () => {
    const {busNotice} = dashboard('15:00:00');
    const currentDate = '2026-09-08';
    assert.equal(busNotice({...regular, currentDate}), '');
    assert.equal(busNotice({...extra, currentDate}), 'Am Dienstag findet der Walking Bus statt.\nFerienfahrt');
    assert.equal(busNotice({...extra, currentDate, isWalkingBusDay: false, stateReason: 'HOLIDAY'}),
        'Am Dienstag findet kein Walking Bus statt.\nFerien');
});
