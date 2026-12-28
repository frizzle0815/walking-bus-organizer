document.addEventListener('DOMContentLoaded', async () => {
    function showError(id) {
        document.getElementById('link-loading').hidden = true;
        const message = document.getElementById(id);
        message.hidden = false;
        message.focus();
    }

    try {
        const response = await fetch(window.location.pathname, {
            headers: {Accept: 'application/json'},
            cache: 'no-store'
        });
        if (response.status === 401) {
            showError('link-expired');
            return;
        }
        if (!response.ok) throw new Error('Anmeldung fehlgeschlagen');
        const data = await response.json();
        if (!data.success || !data.auth_token) throw new Error('Anmeldung fehlgeschlagen');

        await window.tokenManager.storeToken(data.auth_token);
        await new Promise(resolve => setTimeout(resolve, 200));
        sessionStorage.setItem('auth_token', data.auth_token);
        window.location.replace(data.redirect_url);
    } catch {
        showError('link-error');
    }
});
