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

test('Offline bleiben Absagen, alte Daten und persönliche Teilnahme unterscheidbar', () => {
    const context = dashboard('07:25:00');
    const storage = {auth_token: 'a.' + btoa(JSON.stringify({token_identifier: 'me', exp: 9999999999}))};
    context.localStorage = {getItem: k => storage[k], setItem: (k, v) => {storage[k] = v;}};
    context.atob = atob;
    const element = () => ({children: [], append(e) { this.children.push(e); }, replaceChildren() { this.children = []; }});
    const list = element();
    context.document = {getElementById: () => list, createElement: element};
    const script = fs.readFileSync('app/templates/_saved_today.html', 'utf8').split('<script>')[1].split('</script>')[0];
    vm.runInContext(script, context);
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
