document.addEventListener('DOMContentLoaded', async function() {
    try {
        // Nur bei bestätigter fehlender Anmeldung den Installationslink
        // verwenden. Ein Serverfehler macht einen alten Link nicht ungültig.
        if (await tokenManager.getToken()) {
            window.location.replace('/');
            return;
        }

        // Bei der ersten Installation den PWA-Link einlösen.
        const response = await fetch(window.location.pathname, {
            headers: {Accept: 'application/json'},
            cache: 'no-store'
        });
        if (response.status === 401) {
            document.getElementById('pwa-start').hidden = true;
            document.getElementById('pwa-expired').hidden = false;
            return;
        }
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (!data.success || !data.auth_token) throw new Error();
        await window.tokenManager.storeToken(data.auth_token);
        window.location.replace(data.redirect_url);
    } catch {
        document.getElementById('pwa-start').hidden = true;
        document.getElementById('pwa-error').hidden = false;
    }
});
