const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readApp} = require('./support');

const script = readApp('static/js/day-editor.js') +
    readApp('static/js/calendar.js');

function element() {
    const children = [];
    const fields = {};
    const classes = new Set();
    return {
        children, classes,
        classList: {toggle(name, on) { if (on) classes.add(name); else classes.delete(name); }},
        addEventListener(type, fn) { this[type] = fn; },
        querySelector(key) { return fields[key] ??= element(); },
        append(...nodes) { children.push(...nodes); },
        set innerHTML(value) { this.firstElementChild = this.querySelector('.day-number'); },
        setAttribute(key, value) { this[key] = value; },
        removeAttribute(key) { delete this[key]; },
        querySelectorAll() { return []; },
        prepend() {}, remove() {}, focus() {}, scrollIntoView() {},
        dataset: {}
    };
}

test('Past days keep reasons and notes. Loading more preserves earlier months and retries the failed month.', async () => {
    const nodes = {};
    const byId = id => id === 'dutyTab' ? null : nodes[id] ??= element();
    byId('calendar-container').dataset.today = '2026-12-27';
    const document = {
        createDocumentFragment: element, createElement: element, getElementById: byId,
        addEventListener(type, callback) { if (type === 'DOMContentLoaded') callback(); }
    };
    const calls = [];
    const days = [
        {date: '2026-12-01', is_active: false, reason_type: 'MANUAL_OVERRIDE', reason: 'Sturm', note: 'Info'},
        {date: '2026-12-26', is_active: false, reason_type: 'WEEKEND', reason: 'Wochenende'},
        {date: '2026-12-27', is_active: true}
    ];
    const replies = [days, null, [{date: '2027-12-01'}], [{date: '2028-01-01'}]];
    const fetchWithAuth = async url => {
        calls.push(url);
        const data = replies.shift();
        return {ok: !!data, json: async () => data, headers: new Map()};
    };
    vm.runInNewContext(script, {document, fetchWithAuth, bootstrap: {Modal: class {}}, console: {error() {}}});
    await new Promise(setImmediate);
    const fragments = byId('calendar-container').children;
    const first = fragments[0];
    const [past, weekend, today] = first.children[0].children[1].children.slice(-3);
    assert.equal(weekend.querySelector('.day-reason').textContent, 'WE');
    assert.match(weekend['aria-label'], /Wochenende/);
    assert.equal(weekend.title, 'Wochenende');
    assert.ok(past.disabled && !past.click);
    assert.ok(past.classes.has('day-inactive') && past.classes.has('manual-override'));
    assert.equal(past.querySelector('.day-reason').textContent, 'Sturm');
    assert.equal(past.querySelector('.day-note').textContent, 'Info');
    assert.ok(!today.disabled && today.click);

    const more = byId('loadMoreMonths');
    await Promise.all([more.click(), more.click()]);
    assert.equal(byId('calendarError').hidden, false);
    assert.equal(fragments.length, 1);
    await byId('retryCalendar').click();
    await more.click();
    assert.equal(fragments.length, 3);
    assert.equal(fragments[0], first);
    assert.deepEqual(calls, [
        '/api/calendar/months/2026/11/12',
        '/api/calendar/months/2027/11/1',
        '/api/calendar/months/2027/11/1',
        '/api/calendar/months/2028/0/1'
    ]);
});

test('Day editor keeps a note draft separate from a cancellation and restores the schedule without a reason', async () => {
    const nodes = {};
    const byId = id => id === 'dutyTab' ? null : nodes[id] ??= element();
    const date = '2027-02-01';
    byId('calendar-container').dataset.today = date;
    const day = {date, is_active: true, reason_type: 'ACTIVE', note: 'Bisherige Notiz'};
    const posts = [];
    const fetchWithAuth = async (url, options) => {
        if (options.method !== 'POST') return {ok: true, json: async () => [day], headers: new Map()};
        const data = JSON.parse(options.body);
        posts.push([url, data]);
        const reply = data.reason === undefined ? {note: data.note || null} :
            {is_active: !data.reason, reason_type: data.reason ? 'MANUAL_OVERRIDE' : 'ACTIVE',
                reason: data.reason, original_reason: data.reason ? '' : null};
        return {ok: true, json: async () => reply};
    };
    const document = {
        createDocumentFragment: element, createElement: element, getElementById: byId,
        addEventListener(type, callback) { if (type === 'DOMContentLoaded') callback(); }
    };
    let open = false;
    class Modal {
        show() { open = true; }
        hide() { open = false; }
    }
    vm.runInNewContext(script, {document, fetchWithAuth, bootstrap: {Modal}});
    await new Promise(setImmediate);
    const cell = byId('calendar-container').children[0].children[0].children[1].children.at(-1);
    cell.click();
    assert.equal(byId('modalTitle').textContent, 'Montag, 1. Februar 2027');
    assert.equal(byId('statusTab').textContent, 'Absagen');
    assert.equal(byId('noteTab')['aria-pressed'], 'true');
    assert.equal(byId('noteInput').value, 'Bisherige Notiz');
    byId('noteInput').value = 'Neuer Entwurf';
    byId('noteInput').input();
    byId('statusTab').click();
    assert.equal(byId('noteEditor').hidden, true);
    assert.equal(byId('statusEditor').hidden, false);
    assert.equal(byId('toggleWalkingBus').disabled, true);
    byId('reasonInput').value = 'Sturm';
    byId('reasonInput').input();
    await byId('toggleWalkingBus').click();
    assert.equal(open, true);
    assert.equal(byId('noteInput').value, 'Neuer Entwurf');
    assert.equal(cell.querySelector('.day-note').textContent, 'Bisherige Notiz');
    assert.equal(cell.querySelector('.day-reason').textContent, 'Sturm');
    await byId('saveNote').click();
    assert.equal(cell.querySelector('.day-note').textContent, 'Neuer Entwurf');
    byId('removeNote').click();
    assert.equal(byId('deleteNote').hidden, false);
    byId('backToNote').click();
    byId('statusTab').click();
    assert.equal(byId('reasonField').hidden, true);
    assert.equal(byId('statusTab').textContent, 'Aktivierung');
    assert.equal(byId('statusAction').textContent, 'Der Walking Bus soll doch stattfinden.');
    assert.equal(byId('toggleWalkingBus').textContent, 'Absage aufheben');
    await byId('toggleWalkingBus').click();
    assert.equal(open, false);
    assert.ok(cell.classes.has('day-active'));
    assert.deepEqual(posts, [
        ['/api/walking-bus-override', {date, reason: 'Sturm', previous: {
            is_active: true, reason_type: 'ACTIVE', reason: '', original_reason: null
        }}],
        ['/api/daily-note', {date, note: 'Neuer Entwurf', previous: 'Bisherige Notiz'}],
        ['/api/walking-bus-override', {date, reason: '', previous: {
            is_active: false, reason_type: 'MANUAL_OVERRIDE', reason: 'Sturm', original_reason: ''
        }}]
    ]);
});

test('Dienstplan trennt Begleiter, Bus und Notiz und behält Entwürfe beim Wechsel', () => {
    const nodes = {};
    const byId = id => nodes[id] ??= element();
    const context = {document: {getElementById: byId}, bootstrap: {Modal: class { show() {} }}};
    vm.runInNewContext(readApp('static/js/day-editor.js'), context);
    const openDay = context.createDayEditor();
    const date = '2027-02-01';
    openDay(element(), {date, is_active: true});
    assert.equal(byId('dutyTab')['aria-pressed'], 'true');
    assert.equal(byId('busBody').hidden, true);
    byId('statusTab').click();
    assert.equal(byId('dutyFooter').hidden, true);
    assert.equal(byId('statusTab').textContent, 'Absagen');
    byId('reasonInput').value = 'Sturm';
    byId('noteTab').click();
    assert.equal(byId('saveNote').hidden, false);
    assert.equal(byId('toggleWalkingBus').hidden, true);
    byId('dutyTab').click();
    byId('statusTab').click();
    assert.equal(byId('reasonInput').value, 'Sturm');
    assert.equal(byId('toggleWalkingBus').disabled, false);

    byId('dutyTab').hidden = true;
    openDay(element(), {date, is_active: false, reason_type: 'HOLIDAY'});
    assert.equal(byId('statusTab')['aria-pressed'], 'true');
    assert.equal(byId('statusTab').textContent, 'Aktivierung');
    assert.equal(byId('reasonLabel').textContent, 'Grund für die Aktivierung');
    assert.equal(byId('toggleWalkingBus').textContent, 'Bus aktivieren');
    assert.equal(byId('toggleWalkingBus').disabled, true);

    byId('statusTab').hidden = true;
    openDay(element(), {date, is_active: false, reason_type: 'WEEKEND'});
    assert.equal(byId('noteTab')['aria-pressed'], 'true');
    assert.equal(byId('statusEditor').hidden, true);
});
