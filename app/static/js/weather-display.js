// Gemeinsame Anzeige für die beiden Wetterseiten im Admin-Bereich.
const weatherTypes = {
    minutely: 'Minuten', '15min': '15 Minuten', hourly: 'Stunden', daily: 'Tage',
    combined: 'Kombiniert', 'combined-daily': 'Kombiniert mit Tageswerten'
};
const weatherNumber = new Intl.NumberFormat('de-DE', {maximumFractionDigits: 5});
const measure = (value, unit = 'mm') => value == null ? '–' : weatherNumber.format(value) + ' ' + unit;
const percent = value => value == null ? '–' : measure(Math.round(value * 1000) / 10, '%');
const unitFor = type => type === 'daily' ? 'mm' : 'mm/h';
const dayLabel = date => new Date(date + 'T12:00:00').toLocaleDateString('de-DE',
    {weekday: 'short', day: '2-digit', month: '2-digit'});

function weatherElement(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function facts(entries) {
    const list = weatherElement('dl', null, 'facts');
    for (const [label, value] of entries) {
        list.append(weatherElement('dt', label), weatherElement('dd', value ?? '–'));
    }
    return list;
}

function measurements(label, headings, rows) {
    if (!rows.length) return weatherElement('p', 'Keine Daten vorhanden.', 'empty');
    const region = weatherElement('div', null, 'measurements');
    region.tabIndex = 0;
    region.setAttribute('role', 'region');
    region.setAttribute('aria-label', label);
    const table = weatherElement('table');
    const header = table.createTHead().insertRow();
    for (const title of headings) header.append(weatherElement('th', title));
    const body = table.createTBody();
    for (const values of rows) {
        const row = body.insertRow();
        for (const value of values) row.insertCell().textContent = value ?? '–';
    }
    region.append(table);
    return region;
}
