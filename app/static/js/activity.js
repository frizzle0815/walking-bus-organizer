// Nur sichtbare Nutzung zählt. SSE, Timer und Push ändern last_used nicht.
(() => {
    let lastReport = 0;
    function reportActivity() {
        // Anmeldeseiten leiten sofort weiter. Erst die Zielseite soll erneuern.
        if (!document.getElementById('app-menu') || document.visibilityState !== 'visible' || tokenManager.activity ||
            Date.now() - lastReport < 60000) return;
        // Während der Erneuerung darf kein Update die Antwort verwerfen.
        tokenManager.activity = sendActivity().finally(() => { tokenManager.activity = null; });
    }

    async function sendActivity() {
        try {
            const token = await tokenManager.getToken();
            if (!token) return;
            const response = await fetch('/api/auth-activity', {
                method: 'POST', keepalive: true,
                headers: { Authorization: 'Bearer ' + token }
            });
            if (!response.ok) return;
            const data = await response.json();
            if (data.new_auth_token && localStorage.getItem('auth_token') === token) {
                tokenManager.storeToken(data.new_auth_token);
            }
            lastReport = Date.now();
        } catch (error) {
            console.warn('Aktivität konnte nicht gespeichert werden', error);
        }
    }
    window.addEventListener('pageshow', reportActivity);
    document.addEventListener('visibilitychange', reportActivity);
    for (const event of ['pointerdown', 'keydown', 'wheel']) {
        document.addEventListener(event, reportActivity, { passive: true });
    }
})();
