const refresh = document.getElementById('refresh');
const database = document.getElementById('database');
const feedback = document.getElementById('database-status');

function databaseSection(title, content) {
    const section = weatherElement('section', null, 'panel');
    section.append(weatherElement('h3', title), content);
    return section;
}

async function loadDatabaseInfo() {
    refresh.disabled = true;
    feedback.textContent = 'Daten werden geladen …';
    try {
        const response = await adminFetch('/api/weather/debug');
        if (!response.ok) throw new Error();
        const data = await response.json();
        const stats = facts([
            ['Von', data.query_timeframe.oldest],
            ['Bis', data.query_timeframe.newest],
            ['Gesamt', data.total_records],
            ...['minutely', '15min', 'hourly', 'daily'].map(key => [weatherTypes[key], data.types[key]])
        ]);
        stats.classList.add('p-3');
        const calculations = measurements('Gespeicherte Berechnungen',
            ['Bus-ID', 'Datum', 'Niederschlag', 'Schnee (Wasser)', 'Risiko', 'Datenbasis', 'Symbol', 'Aktualisiert'],
            data.weather_calculations.map(c => [
                c.walking_bus_id, c.date, measure(c.precipitation), measure(c.snow), percent(c.pop),
                weatherTypes[c.calculation_type] || c.calculation_type, c.icon, c.last_updated
            ]));
        const records = measurements('Gespeicherte Prognosen',
            ['Zeitpunkt', 'Intervall', 'Niederschlag', 'Schnee (Wasser)', 'Risiko', 'Symbol'],
            data.sample_records.map(r => [
                r.timestamp, weatherTypes[r.type], measure(r.precipitation, unitFor(r.type)),
                measure(r.snow, unitFor(r.type)), percent(r.pop), r.weather_icon
            ]));
        database.replaceChildren(databaseSection('Zeitraum und Datensätze', stats),
            databaseSection('Berechnungen je Buslinie', calculations),
            databaseSection('Nächste Prognosen · ' + data.sample_records.length, records));
        feedback.textContent = '';
    } catch {
        feedback.textContent = 'Wetterdatenbank konnte nicht geladen werden.';
    } finally {
        refresh.disabled = false;
    }
}
refresh.addEventListener('click', loadDatabaseInfo);
loadDatabaseInfo();
