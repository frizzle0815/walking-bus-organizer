// Verwaltungsaktionen benötigen keine Anmeldung bei einer Buslinie.
async function adminFetch(url, options = {}) {
    const response = await fetch(url, {
        ...options,
        headers: {...options.headers, 'X-WB-Admin': '1'}
    });
    if (response.status === 401) window.location.replace('/verwaltung');
    return response;
}
