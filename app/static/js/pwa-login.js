document.addEventListener('DOMContentLoaded', async function() {
    const showError = (message) => {
        document.querySelector('.container').innerHTML = `
            <div class="row justify-content-center">
                <div class="col-md-6 text-center">
                    <div class="alert alert-danger">
                        ${message}
                    </div>
                    <a href="/login" class="btn btn-primary">Zum Login</a>
                </div>
            </div>
        `;
    };

    try {
        // First attempt auto-login
        const autoLoginSuccessful = await attemptAutoLogin();
        if (autoLoginSuccessful) {
            return; // Auto-login successful, stop here
        }

        // If auto-login fails, proceed with PWA token login
        const urlParts = window.location.pathname.split('/');
        const token = urlParts[urlParts.length - 1];

        console.log('[PWA-LOGIN] Processing token:', token);

        const response = await fetch(`/pwa-login/${token}`, {
            headers: {
                'Accept': 'application/json',
                'Content-Type': 'application/json'
            }
        });

        if (!response.ok) {
            const data = await response.json();
            throw new Error(data.error || 'Login fehlgeschlagen');
        }

        const data = await response.json();

        if (data.success && data.auth_token) {
            console.log('[PWA-LOGIN] Token received, storing...');
            await window.tokenManager.storeToken(data.auth_token);
            console.log('[PWA-LOGIN] Token stored, redirecting...');
            window.location.replace(data.redirect_url);
        } else {
            throw new Error(data.error || 'Unerwarteter Fehler beim Login');
        }
    } catch (error) {
        console.error('[PWA-LOGIN] Error:', error);
        showError(error.message);
    }
});
