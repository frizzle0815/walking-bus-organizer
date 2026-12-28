const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('app/static/js/index.js', 'utf8');

function element() {
    const classes = new Set();
    return {
        children: [], dataset: {}, classes,
        classList: {
            add(...names) { names.forEach(name => classes.add(name)); },
            remove(...names) { names.forEach(name => classes.delete(name)); },
            toggle(name, on) { if (on) classes.add(name); else classes.delete(name); }
        },
        setAttribute(name, value) { this[name] = value; },
        addEventListener(name, fn) { this[name] = fn; },
        appendChild(node) { this.children.push(node); },
        replaceChildren(node) { this.children = [node]; },
        querySelector(selector) {
            for (const child of this.children) {
                if (child.classes.has(selector.slice(1)) || child.className === selector.slice(1)) return child;
                const found = child.querySelector(selector);
                if (found) return found;
            }
        },
        focus() {}, remove() {},
        showModal() { this.open = true; }
    };
}

test('Die Anleitung übt Abmeldung, Anmeldung und Ankunft ohne Live-Verbindung oder echte Teilnehmer-ID', () => {
    const nodes = {};
    const byId = id => nodes[id] ??= element();
    const document = {getElementById: byId, createElement: element, addEventListener() {}};
    vm.runInNewContext(source + '\nsetupGuide();', {
        document, location: {hash: '#anleitung'}, history: {replaceState() {}},
        showLoadError() {}, LiveState: class {}
    });
    const row = byId('guide-example').children[0];
    const status = row.querySelector('.status-button');
    const arrival = row.querySelector('.participant-name');
    assert.equal(row.dataset.participantId, undefined);
    assert.ok(row.querySelector('.calendar-btn').disabled);
    assert.ok(row.classes.has('participant-status-active'));
    status.onclick();
    assert.ok(row.classes.has('participant-status-inactive'));
    assert.ok(arrival.disabled);
    status.onclick();
    assert.ok(row.classes.has('participant-status-active'));
    assert.ok(!arrival.disabled && status.disabled);
    arrival.onclick();
    assert.ok(row.classes.has('participant-status-attending'));
    assert.equal(byId('guide-next').textContent, 'Fertig');
    assert.match(byId('guide-instruction').textContent, /dass Mia in den Bus „eingestiegen“ ist/);
    arrival.onclick();
    assert.ok(row.classes.has('participant-status-active'));
    byId('guide-back').onclick();
    assert.ok(row.classes.has('participant-status-inactive'));
});
