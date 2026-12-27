const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const script = fs.readFileSync('app/templates/calendar.html', 'utf8')
    .split('<script>')[1].split('</script>')[0].replace('{{ today|tojson }}', '"2026-12-27"');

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
        dataset: {}
    };
}

test('Past days keep reasons and notes. Loading more preserves earlier months and retries the failed month.', async () => {
    const nodes = {};
    const byId = id => nodes[id] ??= element();
    const document = {
        createDocumentFragment: element, createElement: element, getElementById: byId,
        addEventListener(type, callback) { if (type === 'DOMContentLoaded') callback(); }
    };
    const calls = [];
    const days = [
        {date: '2026-12-01', is_active: false, reason_type: 'MANUAL_OVERRIDE', reason: 'Sturm', note: 'Info'},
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
    const [past, today] = first.children[0].children[1].children.slice(-2);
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
