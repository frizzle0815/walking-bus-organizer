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
        const urlParts = window.location.pathname.split('/');
        const token = urlParts[urlParts.length - 1];

        console.log('[TEMP-LOGIN] Processing token:', token);

        const response = await fetch(`/temp-login/${token}`, {
            headers: {
                'Accept': 'application/json'
            }
        });

        if (!response.ok) {
            const data = await response.json();
            throw new Error(data.error || 'Login fehlgeschlagen');
        }

        const data = await response.json();

        if (data.success && data.auth_token) {
            console.log('[TEMP-LOGIN] Token received, storing...');

            // Store token using TokenManager
            await window.tokenManager.storeToken(data.auth_token);

            // Add delay to ensure token is stored
            await new Promise(resolve => setTimeout(resolve, 200));

            // Set token in session storage as backup
            sessionStorage.setItem('auth_token', data.auth_token);

            console.log('[TEMP-LOGIN] Token stored, redirecting...');
            window.location.replace(data.redirect_url);
        } else {
            throw new Error(data.error || 'Unerwarteter Fehler beim Login');
        }
    } catch (error) {
        console.error('[TEMP-LOGIN] Error:', error);
        showError(error.message);
    }
});
