        async function loadDatabaseInfo() {
            try {
                const response = await adminFetch('/api/weather/debug');
                const data = await response.json();
                console.log('[WEATHER-DB] API Response:', data);
                console.log('[WEATHER-DB] Timeframe:', data.query_timeframe);

                // Update Query Info
                document.getElementById('queryInfo').innerHTML = `
                    <p>Query Start: ${data.query_timeframe.oldest}</p>
                    <p>Query End: ${data.query_timeframe.newest}</p>
                `;

                // Update Statistics
                document.getElementById('recordStats').innerHTML = `
                    <p>Total Records: ${data.total_records}</p>
                    <p>Minutely Records: ${data.types.minutely}</p>
                    <p>15-Minute Records: ${data.types['15min']}</p>
                    <p>Hourly Records: ${data.types.hourly}</p>
                    <p>Daily Records: ${data.types.daily}</p>
                `;

                // Add Weather Calculations Table
                let calcTableHtml = `
                    <table class="weather-table">
                        <thead>
                            <tr>
                                <th>Walking Bus ID</th>
                                <th>Date</th>
                                <th>Icon</th>
                                <th>Precipitation</th>
                                <th>Snow (water equivalent)</th>
                                <th>PoP</th>
                                <th>Calculation Type</th>
                                <th>Last Updated</th>
                            </tr>
                        </thead>
                        <tbody>
                `;

                if (data.weather_calculations) {
                    data.weather_calculations.forEach(calc => {
                        calcTableHtml += `
                            <tr>
                                <td>${calc.walking_bus_id || 'N/A'}</td>
                                <td>${calc.date || 'N/A'}</td>
                                <td>${calc.icon || 'N/A'}</td>
                                <td>${calc.precipitation !== null ? calc.precipitation + ' mm' : 'N/A'}</td>
                                <td>${calc.snow != null ? calc.snow + ' mm' : '–'}</td>
                                <td>${calc.pop !== null ? (calc.pop * 100).toFixed(1) + '%' : 'N/A'}</td>
                                <td>${calc.calculation_type || 'N/A'}</td>
                                <td>${calc.last_updated ? calc.last_updated.replace('T', ' ').split('.')[0] : 'N/A'}</td>
                            </tr>
                        `;
                    });
                }

                calcTableHtml += '</tbody></table>';
                document.getElementById('weatherCalculations').innerHTML = calcTableHtml;

                // Update Sample Records Table
                let tableHtml = `
                    <table class="weather-table">
                        <thead>
                            <tr>
                                <th>Type</th>
                                <th>Timestamp</th>
                                <th>Precipitation</th>
                                <th>Snow (water equivalent)</th>
                                <th>PoP</th>
                                <th>Icon</th>
                            </tr>
                        </thead>
                        <tbody>
                `;

                data.sample_records.forEach(record => {
                    tableHtml += `
                        <tr>
                            <td>${record.type}</td>
                            <td>${record.timestamp.replace('T', ' ').split('.')[0]}</td>
                            <td>${record.precipitation ?? '–'} ${record.type === 'daily' ? 'mm' : 'mm/h'}</td>
                            <td>${record.snow == null ? '–' : record.snow + (record.type === 'daily' ? ' mm' : ' mm/h')}</td>
                            <td>${record.pop !== null ? (record.pop * 100).toFixed(1) + '%' : 'N/A'}</td>
                            <td>${record.weather_icon || 'N/A'}</td>
                        </tr>
                    `;
                });

                tableHtml += '</tbody></table>';
                document.getElementById('sampleRecords').innerHTML = tableHtml;

            } catch (error) {
                console.error('Error loading database info:', error);
            }
        }

        // Load data when page opens
        document.addEventListener('DOMContentLoaded', loadDatabaseInfo);
