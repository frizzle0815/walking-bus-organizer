const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');

function readApp(path) {
    return readFileSync(join(__dirname, '../../app', path), 'utf8');
}

function inlineScript(template, functionName) {
    const scripts = readApp('templates/' + template).matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi);
    for (const [, code] of scripts) {
        if (code.includes('function ' + functionName + '(')) return code;
    }
    throw new Error(`Funktion ${functionName} fehlt in ${template}`);
}

// Pro Test ein eigener globaler Kontext. Die Seite registriert ihre Ereignisse
// wie im Browser. Der Test bestimmt, welche davon tatsächlich ausgelöst werden.
function loadBase(context, {menuArrival = false} = {}) {
    vm.createContext(context);
    if (menuArrival) {
        vm.runInContext(inlineScript('base.html', 'prepareMenuArrival'), context, {filename: 'base.html'});
    }
    vm.runInContext(readApp('static/js/base.js'), context, {filename: 'base.js'});
    return context;
}

function loadDashboard({today = '2026-09-07', time = '07:21:00', elements = [], ...globals} = {}) {
    const context = vm.createContext({
        document: {addEventListener() {}, querySelectorAll: () => elements},
        showLoadError() {}, LiveState: class {},
        ...globals
    });
    vm.runInContext(readApp('static/js/index.js'), context, {filename: 'index.js'});
    vm.runInContext(`live.snapshot = {today: ${JSON.stringify(today)}}; serverTime = ${JSON.stringify(time)};`, context);
    return context;
}

module.exports = {readApp, inlineScript, loadBase, loadDashboard};
