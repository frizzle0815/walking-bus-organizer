const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readApp} = require('./support');

function setup({streamAvailable = true} = {}) {
    const streams = [], requests = [], states = [], listeners = {};
    class EventSource {
        static OPEN = 1;
        static CLOSED = 2;
        constructor() { streams.push(this); this.readyState = 1; }
        close() { this.readyState = 2; }
        emit(data) { this.onmessage({data: JSON.stringify(data)}); }
    }
    const document = {hidden: false, addEventListener(name, fn) { listeners[name] = fn; }};
    const navigator = {onLine: true};
    const context = {EventSource: streamAvailable ? EventSource : undefined, document, window: document, navigator, console,
        setTimeout() {}, clearTimeout() {}};
    const LiveState = vm.runInNewContext(
        readApp('static/js/live-state.js') + '\nLiveState', context);
    const failures = [];
    const live = new LiveState({
        saveFailed(...args) { failures.push(args); },
        indicate(state) { states.push(state); },
        unavailable() { states.push('unavailable'); },
        clock() {}, render() {}, refreshCalendar() {}, change() {}
    });
    live.request = (url, options) => new Promise((resolve, reject) => requests.push({url, options, resolve, reject}));
    const snapshot = {today: '2026-03-19', busId: 7, revision: 1, week: [{date: '2026-03-19'}],
        days: {'2026-03-19': {participantStates: {1:true}, participantAttendance: {}, versions:{1:0}}}};
    const ready = {type:'ready', revision:1, date:snapshot.today, busId:7, time:'07:30:00'};
    return {live, streams, requests, states, snapshot, ready, listeners, document, navigator, failures};
}

test('Both snapshot and Redis confirmation are required, including after resume', async () => {
    const {live, streams, requests, snapshot, ready, listeners, document} = setup();
    live.start();
    requests[0].resolve(snapshot);
    await new Promise(setImmediate);
    assert.equal(live.writable(1), false);
    streams[0].emit(ready);
    assert.equal(live.writable(1), true);
    document.hidden = true;
    listeners.visibilitychange();
    assert.equal(live.writable(1), false);
    document.hidden = false;
    listeners.visibilitychange();
    streams[1].emit(ready);
    assert.equal(live.writable(1), false);
    await live.save(1, 'attendance', {});
    assert.equal(requests.length, 2);
    requests[1].resolve(snapshot);
    await new Promise(setImmediate);
    assert.equal(live.writable(1), true);
    live.connection.lastSignal -= 21000;
    assert.equal(live.writable(1), false);
});

test('Missed events require a new snapshot, old stream cannot re-enable edits', async () => {
    const {live, streams, requests, snapshot, ready} = setup();
    const connected = live.connect();
    streams[0].emit({...ready, revision:2});
    requests[0].resolve(snapshot);
    await connected;
    assert.equal(streams.length, 2);
    streams[0].emit(ready);
    assert.equal(live.writable(1), false);
    requests[1].resolve({...snapshot, revision:2});
    streams[1].emit({...ready, revision:2});
    await new Promise(setImmediate);
    assert.equal(live.writable(1), true);
    streams[1].emit({...ready, type:'heartbeat', revision:3});
    assert.equal(live.writable(1), false);
    assert.equal(requests.length, 3);
});

test('Double tap is blocked per row and a failed save is never queued', async () => {
    const {live, streams, requests, states, snapshot, ready} = setup();
    const connected = live.connect();
    streams[0].emit(ready);
    requests[0].resolve(snapshot);
    await connected;
    const save = live.save('1', 'attendance', {attendance:true});
    await live.save(1, 'attendance', {attendance:true});
    assert.equal(states.at(-1), 'saving');
    assert.equal(live.writable(2), true);
    assert.equal(requests.length, 2);
    assert.equal(snapshot.days[snapshot.today].participantAttendance[1], undefined);
    requests[1].reject(new Error('timeout'));
    await save;
    assert.equal(live.writable(1), false);
    assert.equal(requests[2].url, '/api/live-state');
    assert.equal(requests.filter(r => r.options).length, 1);
});

test('A delayed save response cannot undo a newer change from another device', async () => {
    const {live, streams, requests, snapshot, ready} = setup();
    const connected = live.connect();
    streams[0].emit(ready);
    requests[0].resolve(snapshot);
    await connected;
    const save = live.save(1, 'attendance', {attendance:true});
    const result = {type:'change', participant_id:1, version:2, revision:2,
        attendance:true, status_today:true, date:snapshot.today};
    streams[0].emit(result);
    streams[0].emit({...result, attendance:false, version:3, revision:3});
    requests[1].resolve(result);
    await save;
    assert.equal(snapshot.days[snapshot.today].participantAttendance[1], false);
    assert.equal(snapshot.revision, 3);
});

test('Saving tracks each participant, control and date until its own confirmation', async () => {
    const {live, streams, requests, snapshot, ready} = setup();
    const connected = live.connect();
    streams[0].emit(ready);
    requests[0].resolve(snapshot);
    await connected;
    const date = snapshot.today;
    const mark = live.save('1', 'attendance', {date, attendance:true, version:0});
    const cancel = live.save(2, 'participation', {date, status:false, version:0});
    assert.equal(live.pending.get(1).action, 'attendance');
    assert.equal(live.pending.get(2).action, 'participation');
    assert.equal(live.pending.get(2).date, date);
    assert.equal(requests[1].url, '/api/attendance/1');
    assert.equal(requests[2].url, '/api/participation/2');
    assert.equal(requests[2].options.method, 'PATCH');
    requests[2].resolve({type:'change', participant_id:2, date, revision:2, version:2,
        status_today:false, attendance:false});
    await cancel;
    assert.equal(live.writable(2), true);
    assert.equal(live.writable(1), false);
    requests[1].resolve({type:'change', participant_id:1, date, revision:3, version:3,
        status_today:true, attendance:true});
    await mark;
    assert.equal(live.pending.size, 0);
    const calendar = live.save(1, 'calendar', {date, status:false, version:3});
    assert.equal(requests[3].url, '/api/calendar-status');
    assert.equal(requests[3].options.method, 'POST');
    assert.deepEqual(JSON.parse(requests[3].options.body), {date, status:false, version:3, participant_id:1});
    live.stop();
    assert.equal(live.pending.size, 0);
    requests[3].reject(new Error('offline'));
    await calendar;
    assert.equal(live.state, 'disconnected');
});

test('First load failure allows recovery without accepting writes or stale callbacks', async () => {
    const {live, streams, requests, states, snapshot, ready} = setup();
    const first = live.connect();
    requests[0].reject(new Error('503'));
    await first;
    assert.equal(states.at(-1), 'unavailable');
    const retry = live.connect();
    streams[0].emit(ready);
    requests[1].resolve(snapshot);
    await retry;
    assert.equal(live.writable(1), false);
    streams[1].emit(ready);
    assert.equal(live.writable(1), true);
    streams[1].onerror();
    assert.equal(live.writable(1), false);
    assert.equal(states.at(-1), 'disconnected');
    assert.equal(live.snapshot, snapshot);
});

test('Erreichbarer Server trotz Offline-Anzeige: erst nach bestätigtem Datenstand schreiben', async () => {
    const {live, streams, requests, navigator, snapshot, ready} = setup();
    navigator.onLine = false;
    live.start();
    assert.equal(requests[0].url, '/api/live-state');
    requests[0].resolve(snapshot);
    await new Promise(setImmediate);
    assert.equal(live.writable(1), false);
    streams[0].emit(ready);
    assert.equal(live.writable(1), true);
});

test('Ohne EventSource bleiben die aktuellen Daten lesbar und Eingaben gesperrt', async () => {
    const {live, requests, snapshot} = setup({streamAvailable: false});
    const connected = live.connect();
    requests[0].resolve(snapshot);
    await connected;
    assert.equal(live.snapshot, snapshot);
    assert.equal(live.state, 'disconnected');
    assert.equal(live.writable(1), false);
});

test('Ein Netzabbruch während des Starts verwirft den alten Abruf', async () => {
    const {live, streams, requests, states, navigator, listeners, snapshot, ready} = setup();
    live.start();
    navigator.onLine = false;
    listeners.offline();
    requests[0].resolve(snapshot);
    await new Promise(setImmediate);
    assert.equal(states.at(-1), 'unavailable');
    assert.equal(live.snapshot, undefined);
    navigator.onLine = true;
    listeners.online();
    streams[1].emit(ready);
    requests[1].resolve(snapshot);
    await new Promise(setImmediate);
    assert.equal(live.writable(1), true);
});

test('Die Endzeit löst nur für eine laufende Fahrt einmalig einen neuen Abruf aus', async () => {
    for (const active of [true, false]) {
        const {live, streams, requests, snapshot, ready} = setup();
        const day = snapshot.days[snapshot.today];
        day.schedule = {end: '08:00'};
        day.isWalkingBusDay = snapshot.week[0].is_active = active;
        const connected = live.connect();
        streams[0].emit({...ready, time: '07:59:59'});
        requests[0].resolve(snapshot);
        await connected;
        assert.equal(requests.length, 1);
        const tick = {...ready, type: 'heartbeat', time: '08:00:00'};
        streams[0].emit(tick);
        assert.equal(requests.length, active ? 2 : 1);
        if (active) {
            assert.equal(live.writable(1), false);
            day.isWalkingBusDay = snapshot.week[0].is_active = false;
            requests[1].resolve(snapshot);
            streams[1].emit({...tick, type: 'ready'});
            await new Promise(setImmediate);
        }
        streams.at(-1).emit({...tick, time: '08:00:10'});
        assert.equal(requests.length, active ? 2 : 1);
        assert.equal(live.state, 'connected');
    }
});

test('Konflikte und Verbindungsabbrüche nennen Kind, Aktion und Tag ohne erneutes Schreiben', async () => {
    for (const action of ['attendance', 'participation', 'calendar']) {
        const {live, streams, requests, snapshot, ready, failures, listeners} = setup();
        live.start();
        requests[0].resolve(snapshot);
        streams[0].emit(ready);
        await new Promise(setImmediate);
        const date = action === 'calendar' ? '2026-03-28' : snapshot.today;
        const result = live.save(1, action, {date, version:0});
        const error = new Error('timeout');
        if (action === 'attendance') listeners.offline();
        else error.reason = 'Status wurde bereits geändert';
        requests[1].reject(error);
        await result;
        assert.deepEqual(failures, [[1, action, date, error.reason]]);
        assert.equal(requests.filter(r => r.options).length, 1);
        assert.equal(live.writable(1), false);
    }
});

test('A reconnect clears row indicators but does not signal a completed save to the updater', async () => {
    const {live, streams, requests, snapshot, ready} = setup();
    const connected = live.connect();
    streams[0].emit(ready);
    requests[0].resolve(snapshot);
    await connected;
    const save = live.save(1, 'attendance', {attendance: true});
    live.stop();
    assert.equal(live.pending.size, 0);
    assert.equal(live.savesInFlight, 1);
    requests[1].resolve({});
    await save;
    assert.equal(live.savesInFlight, 0);
});
