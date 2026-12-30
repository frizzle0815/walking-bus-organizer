const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {inlineScript, loadDashboard} = require('./support');

const today = '2026-09-07';
const regular = {currentDate: today, isWalkingBusDay: true, stateReason: 'ACTIVE', schedule: {end: '08:00'}};
const extra = {...regular, stateReason: 'MANUAL_OVERRIDE', holidayData: {name: 'Ferien'}, reason: 'Ferienfahrt'};
const ended = 'Der Walking Bus hat heute bereits stattgefunden.';

function dashboard(time) {
    return loadDashboard({today, time});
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

test('Offline bleiben Absagen, alte Daten und persönliche Teilnahme unterscheidbar', () => {
    const context = dashboard('07:25:00');
    const storage = {auth_token: 'a.' + btoa(JSON.stringify({token_identifier: 'me', exp: 9999999999}))};
    context.localStorage = {getItem: k => storage[k], setItem: (k, v) => {storage[k] = v;}};
    context.atob = atob;
    const element = () => ({children: [], append(e) { this.children.push(e); }, replaceChildren() { this.children = []; }});
    const list = element();
    context.document = {getElementById: () => list, createElement: element};
    vm.runInContext(inlineScript('_saved_today.html', 'showSavedToday'), context);
    const date = new Date().toLocaleDateString('sv-SE', {timeZone:'Europe/Berlin'});
    const day = {...extra, reason:'Sturm', isWalkingBusDay:false,
        participantStates:{1:true, 2:false}, participantAttendance:{1:true}};
    const snapshot = {today:date, timezone:'Europe/Berlin', owner:'me', days:{[date]:day},
        stations:[{name:'Start',participants:[{id:1,name:'Mia'},{id:2,name:'Max'}]}]};
    context.storeToday(snapshot);
    context.showSavedToday();
    assert.match(list.children[0].textContent, /Stand \d\d:\d\d/);
    assert.match(list.children[1].textContent, /kein Walking Bus.*\nSturm/);
    const rows = () => list.children.at(-1).children.slice(1);
    assert.deepEqual(rows().map(r => r.textContent), ['Mia','Max']);
    assert.ok(rows().every(r => !r.className));
    day.isWalkingBusDay = true;
    day.stateReason = 'ACTIVE';
    context.storeToday(snapshot);
    context.showSavedToday();
    assert.deepEqual(rows().map(r => r.className), ['yes here','no']);
    const old = JSON.parse(storage.walkingBusToday);
    delete old.runsToday;
    storage.walkingBusToday = JSON.stringify(old);
    context.showSavedToday();
    assert.ok(rows().every(r => !r.className));
    old.owner = 'other';
    storage.walkingBusToday = JSON.stringify(old);
    context.showSavedToday();
    assert.equal(list.children.length, 0);
});

function initialLoad(t, saved = true) {
    t.mock.timers.enable({apis: ['setTimeout']});
    const warning = {hidden: true};
    const list = {
        replaceChildren() { this.textContent = ''; this.childElementCount = 0; },
        append(element) { this.textContent += element.textContent; this.childElementCount++; }
    };
    list.replaceChildren();
    const elements = {'load-error': warning, 'saved-today': list, 'retry-load': {}};
    const storage = {
        auth_token: 'a.' + btoa(JSON.stringify({token_identifier: 'me', exp: 9999999999})),
        walkingBusToday: JSON.stringify({
            owner: 'me', date: new Date().toLocaleDateString('sv-SE'), time: '07:15',
            runsToday: true, stations: []
        })
    };
    if (!saved) delete storage.walkingBusToday;
    const context = vm.createContext({
        setTimeout, clearTimeout, atob, localStorage: {getItem: key => storage[key]},
        document: {getElementById: id => elements[id], createElement: () => ({})}
    });
    vm.runInContext(inlineScript('_saved_today.html', 'showSavedToday'), context);
    vm.runInContext(inlineScript('index.html', 'showLoadError'), context);
    return {warning, list, tick: ms => t.mock.timers.tick(ms),
        finish: context.finishInitialLoad, fail: context.showLoadError};
}

test('Schneller Start bleibt auch nach Ablauf der beiden Fristen ohne Hinweis', t => {
    const {tick, finish, warning, list} = initialLoad(t);
    tick(600);
    assert.equal(list.textContent, '');
    assert.ok(warning.hidden);
    finish();
    tick(5000);
    assert.equal(list.textContent, '');
    assert.ok(warning.hidden);
});

test('Nach zwei Sekunden erscheint der gespeicherte Stand, nach fünf die Warnung', t => {
    const {tick, finish, warning, list} = initialLoad(t);
    tick(1999);
    assert.equal(list.textContent, '');
    tick(1);
    assert.equal(list.textContent, 'Stand 07:15 Uhr · Aktualisierung läuft');
    tick(2999);
    assert.ok(warning.hidden);
    tick(1);
    assert.equal(warning.hidden, false);
    assert.equal(list.textContent, 'Stand 07:15 Uhr · Nur Lesen');
    finish();
    assert.ok(warning.hidden);
    assert.equal(list.textContent, '');
});

test('Ohne Tagesdaten bleibt der dezente Hinweis nur bis zum Live-Stand sichtbar', t => {
    const {tick, finish, warning, list} = initialLoad(t, false);
    tick(2100);
    assert.equal(list.textContent, 'Aktuelle Daten werden geladen …');
    finish();
    tick(3000);
    assert.equal(list.textContent, '');
    assert.ok(warning.hidden);
});

test('Früher Verbindungsfehler zeigt sofort die Warnung und verhindert spätere Ladehinweise', t => {
    const {tick, fail, warning, list} = initialLoad(t);
    fail();
    assert.equal(warning.hidden, false);
    tick(2100);
    assert.equal(list.textContent, 'Stand 07:15 Uhr · Nur Lesen');
});
