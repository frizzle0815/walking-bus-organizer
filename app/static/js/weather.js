async function updateWeather() {
    const updateResult = document.getElementById('updateResult');
    const lastUpdateSpan = document.getElementById('lastUpdate');
    try {
        const response = await adminFetch('/api/weather/update', {
            method: 'POST'
        });
        const data = await response.json();

        if (data.success) {
            const now = new Date();
            const formattedDate = now.toLocaleString();
            lastUpdateSpan.innerHTML = `<span style="margin-left: 10px; color: #666;">Last update: ${formattedDate}</span>`;
            updateResult.innerHTML = `<p class="success">${data.message}</p>`;
        } else {
            updateResult.innerHTML = `<p class="error">${data.message}</p>`;
        }

        loadCalculationDetails();
    } catch (error) {
        updateResult.innerHTML = `<p class="error">Error updating weather: ${error}</p>`;
    }
}

async function clearDatabase() {
    if (!confirm('Are you sure you want to clear all weather data? This action cannot be undone.')) {
        return;
    }

    const updateResult = document.getElementById('updateResult');
    try {
        const response = await adminFetch('/api/weather/clear', {
            method: 'POST'
        });
        const data = await response.json();

        if (data.success) {
            updateResult.innerHTML = `<p class="success">${data.message}</p>`;
            // Aktualisiere die Anzeige
            loadCalculationDetails();
            document.getElementById('lastUpdate').innerHTML = '';
        } else {
            updateResult.innerHTML = `<p class="error">${data.message}</p>`;
        }
    } catch (error) {
        console.error('[DATABASE]Error clearing database:', error);
        updateResult.innerHTML = `<p class="error">Error clearing database: ${error}</p>`;
    }
}

async function loadCalculationDetails() {
    try {
        const select = document.getElementById('weather-bus');
        const bus = select.value;
        const response = await adminFetch('/api/weather/calculations?bus=' + bus);
        if (!response.ok) return;
        const data = await response.json();
        if (select.value !== bus) return;

        const lastUpdateSpan = document.getElementById('lastUpdate');
        if (data.last_update) {
            const lastUpdate = new Date(data.last_update);
            lastUpdateSpan.innerHTML = `<span>Last weather update: ${lastUpdate.toLocaleString()}</span>`;
        }

        ['today', 'tomorrow', 'dayAfterTomorrow', 'dayAfterAfterTomorrow', 'dayAfterAfterAfterTomorrow', 'dayAfterAfterAfterAfterTomorrow'].forEach(day => {
            const dayData = data[day];
            const container = document.getElementById(day);

            if (!dayData.available) {
                container.textContent = `${dayData.date} · Keine Wetterdaten für das Fahrtfenster`;
                return;
            }
            const {calculation_details: details, result} = dayData;
            const percent = pop => pop == null ? '–' : Math.round(pop * 100) + '%';
            const mm = value => value.toLocaleString('de-DE', {maximumFractionDigits: 5});
            const rows = details.records.map(row => {
                const unit = row.type === 'daily' ? 'mm/Tag' : 'mm/h';
                return `${row.timestamp} · ${row.type} · ${mm(row.value)} ${unit} · ${percent(row.pop)}
                    · ${row.minutes} min → ${mm(row.contribution)} mm`;
            });
            container.innerHTML = `
                <h3>${dayData.date}</h3>
                <p>${dayData.startTime}–${dayData.endTime} Uhr · ${details.coverage_type}</p>
                <div class="calculation-step">
                    <img src="/static/icons/weather/${result.icon}.svg" alt="" width="50" height="50">
                    ${percent(result.pop)} · ${mm(result.precipitation)} mm insgesamt<br>
                    Regen ${mm(result.precipitation - result.snow)} mm · Schnee ${mm(result.snow)} mm Wasseräquivalent
                </div>
                <div class="used-records">${rows.join('<br>')}</div>
            `;
        });
    } catch (error) {
        console.error('Error loading calculation details:', error);
    }
}

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('weather-bus').addEventListener('change', loadCalculationDetails);
    loadCalculationDetails();  // Lädt nur die vorhandenen Berechnungen
});
