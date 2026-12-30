const busSelect = document.getElementById('weather-bus');
const calculationDetails = document.getElementById('calculationDetails');
const lastUpdate = document.getElementById('lastUpdate');
const updateResult = document.getElementById('updateResult');
const updateButton = document.getElementById('weather-update');
const clearButton = document.getElementById('weather-clear');
let requestId = 0;

function forecastRow(day) {
    const label = dayLabel(day.date);
    if (!day.available) return weatherElement('p', label + ' · Keine Daten für die Fahrtzeit', 'record empty');
    const {calculation_details: details, result} = day;
    const row = weatherElement('details', null, 'record');
    const summary = weatherElement('summary');
    const heading = weatherElement('span', null, 'forecast-day');
    if (/^[a-z0-9-]+$/.test(result.icon)) {
        const icon = weatherElement('img');
        icon.alt = '';
        icon.src = '/static/icons/weather/' + result.icon + '.svg';
        heading.append(icon);
    }
    const title = weatherElement('strong', label);
    title.append(weatherElement('small', day.startTime + '–' + day.endTime + ' Uhr'));
    heading.append(title);
    const total = weatherElement('strong', measure(result.precipitation), 'text-end');
    total.append(weatherElement('small', percent(result.pop)));
    summary.append(heading, total);
    const body = weatherElement('div', null, 'record-body');
    body.append(facts([
        ['Datenbasis', weatherTypes[details.coverage_type] || details.coverage_type],
        ['Regen', measure(Math.max(0, result.precipitation - result.snow))],
        ['Schnee', measure(result.snow) + ' Wasseräquivalent'],
        ['Temperatur', measure(result.temperature_c, '°C')],
        ['Wind', measure(result.wind_kmh, 'km/h')]
    ]));
    body.append(measurements('Berechnung für ' + label,
        ['Uhrzeit', 'Intervall', 'Niederschlag', 'Risiko', 'Dauer', 'Anteil'],
        details.records.map(r => [r.timestamp, weatherTypes[r.type], measure(r.value, unitFor(r.type)),
            percent(r.pop), measure(r.minutes, 'min'), measure(r.contribution)])));
    row.append(summary, body);
    return row;
}

async function loadCalculationDetails() {
    const current = ++requestId;
    lastUpdate.textContent = '';
    if (!busSelect.value) {
        calculationDetails.textContent = 'Keine Buslinie eingerichtet.';
        return;
    }
    calculationDetails.replaceChildren(weatherElement('p', 'Daten werden geladen …', 'empty'));
    try {
        const response = await adminFetch('/api/weather/calculations?bus=' + busSelect.value);
        if (!response.ok) throw new Error();
        const {last_update, ...days} = await response.json();
        if (current !== requestId) return;
        const sorted = Object.values(days).sort((a, b) => a.date.localeCompare(b.date));
        calculationDetails.replaceChildren(...sorted.map(forecastRow));
        lastUpdate.textContent = last_update
            ? 'Letzter Abruf · ' + new Date(last_update).toLocaleString('de-DE')
            : 'Keine Wetterdaten gespeichert.';
    } catch {
        if (current === requestId) calculationDetails.replaceChildren(
            weatherElement('p', 'Berechnungen konnten nicht geladen werden.', 'empty'));
    }
}

async function changeWeather(action) {
    const clear = action === 'clear';
    if (clear && !confirm('Wetterdaten aller Buslinien unwiderruflich löschen?')) return;
    updateButton.disabled = clearButton.disabled = true;
    updateResult.className = 'text-body-secondary';
    updateResult.textContent = clear ? 'Daten werden gelöscht …' : 'OpenWeather wird abgerufen …';
    try {
        const response = await adminFetch('/api/weather/' + action, {method: 'POST'});
        const data = await response.json();
        updateResult.textContent = data.message || data.error || 'Aktion fehlgeschlagen.';
        updateResult.className = data.success ? 'text-success-emphasis'
            : data.rate_limited ? 'text-body-secondary' : 'text-danger-emphasis';
        await loadCalculationDetails();
    } catch {
        updateResult.textContent = 'Verbindung fehlgeschlagen. Bitte erneut versuchen.';
        updateResult.className = 'text-danger-emphasis';
    } finally {
        updateButton.disabled = clearButton.disabled = false;
    }
}
busSelect.addEventListener('change', loadCalculationDetails);
updateButton.addEventListener('click', () => changeWeather('update'));
clearButton.addEventListener('click', () => changeWeather('clear'));
loadCalculationDetails();
