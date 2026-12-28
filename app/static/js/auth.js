(function() {
    window.TokenManager = class TokenManager {
        // Share simultaneous checks and briefly reuse a verified token in this tab.
        // Every protected request still goes through require_auth on the server.
        async getToken({force = false} = {}) {
            if (this.pending) return this.pending;
            if (!force && this.token && Date.now() < this.validUntil &&
                localStorage.getItem('auth_token') === this.token) return this.token;

            const controller = new AbortController();
            const timer = setTimeout(() => controller.abort(), 10000);
            const pending = this.checkToken(controller.signal).then(token => {
                if (this.pending !== pending) return this.token || null;
                if (token) this.storeToken(token);
                else this.invalidate();
                return token;
            }).finally(() => {
                clearTimeout(timer);
                if (this.pending === pending) this.pending = null;
            });
            this.pending = pending;
            return pending;
        }

        async checkToken(signal) {
            const response = await fetch('/api/check-auth-cookie', {
                headers: {Accept: 'application/json'}, cache: 'no-store', signal
            });
            if (!response.ok) throw new Error('Cookie check unavailable');
            const data = await response.json();
            if (data.authenticated && data.auth_token) return data.auth_token;

            const backup = localStorage.getItem('auth_token');
            if (!backup) return null;
            const restored = await fetch('/api/check-auth-localstorage', {
                method: 'POST', signal,
                headers: {'Content-Type': 'application/json', Accept: 'application/json'},
                body: JSON.stringify({token: backup})
            });
            if (!restored.ok) throw new Error('Token check unavailable');
            const result = await restored.json();
            if (result.success && result.auth_token) return result.auth_token;
            if (localStorage.getItem('auth_token') === backup) localStorage.removeItem('auth_token');
            return null;
        }

        invalidate() {
            this.pending = null;
            this.token = null;
        }

        storeToken(token) {
            this.pending = null;
            this.token = token;
            this.validUntil = Date.now() + 30000;
            localStorage.setItem('auth_token', token);
        }

        clearToken() {
            this.invalidate();
            document.cookie = 'auth_token=; expires=Thu, 01 Jan 1970 00:00:00 UTC; path=/; secure; samesite=Strict';
            localStorage.removeItem('auth_token');
        }
    }

    console.log('[AUTH.HTML] TokenManager initialized and ready for use');
})();

window.tokenManager = new TokenManager();
window.addEventListener('storage', event => {
    if (!event.key || event.key === 'auth_token') tokenManager.invalidate();
});
document.addEventListener('visibilitychange', () => {
    if (document.hidden) tokenManager.validUntil = 0;
});

(function() {
    // Nur lesende Menüabfragen. Auch GET kann schreiben (z.B. Login-Link erstellen).
    const menuReads = new Set([
        '/api/stations', '/api/walking-bus-schedule', '/api/companions/roster',
        '/api/temp-tokens', '/api/notifications/subscription'
    ]);
    window.fetchWithAuth = async function(url, options = {}) {
        const path = String(url).split('?')[0];
        if ((options.method || 'GET').toUpperCase() === 'GET' &&
            (menuReads.has(path) || /^\/api\/calendar\/months\/\d+\/\d+\/\d+$/.test(path))) {
            // require_auth prüft das Cookie direkt, parallel zur Aktivitätsmeldung.
            const response = await fetch(url, {...options, cache: 'no-store'});
            if (response.status !== 401) return response;
            // Fehlendes Cookie wie bisher aus dem lokalen Backup wiederherstellen.
        }

        const token = await tokenManager.getToken();
        if (!token) {
            window.location.href = '/login';
            return;
        }
        const response = await fetch(url, {
            ...options,
            headers: {...options.headers, 'Authorization': `Bearer ${token}`}
        });
        if (response.status === 401) {
            tokenManager.clearToken();
            window.location.href = '/login';
            return;
        }
        return response;
    };

    if (!window.axios) return;
    // Initialize Axios interceptor
    axios.interceptors.request.use(async (config) => {
        console.log(`[AUTH] Intercepting ${config.method?.toUpperCase()} request to: ${config.url}`);

        const token = await tokenManager.getToken();

        if (!token) {
            console.log('[AUTH] No token found in interceptor, redirecting');
            window.location.href = '/login';
            return Promise.reject(new Error('No auth token'));
        }

        config.headers['Authorization'] = `Bearer ${token}`;
        config.headers['Accept'] = 'application/json';
        config.headers['Content-Type'] = 'application/json';

        return config;
    });


    axios.interceptors.response.use(
        async response => {
            const newToken = response.data.new_auth_token;
            if (newToken) {
                await tokenManager.storeToken(newToken);
            }
            return response;
        },
        error => {
            if (error.response?.status === 401) {
            console.log('[AUTH] Received 401 in axios response, clearing token');
            tokenManager.clearToken();
            window.location.href = '/login';
        }
            return Promise.reject(error);
        }
    );
})();


async function loginUser() {
    const form = document.getElementById('loginForm');
    if (!form) {
        console.log('[AUTH.HTML] Login form not found, exiting loginUser function.');
        return;
    }

    // Remove any existing submit handlers
    const newForm = form.cloneNode(true);
    form.parentNode.replaceChild(newForm, form);

    newForm.addEventListener('submit', async (event) => {
        event.preventDefault();
        console.log('[AUTH.HTML] Form submission prevented, preparing to send login request.');

        const formData = new FormData(newForm);

        try {
            const response = await fetch('/login', {
                method: 'POST',
                body: formData,
                headers: {
                    'Accept': 'application/json',
                    'X-Requested-With': 'XMLHttpRequest'
                }
            });

            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }

            const data = await response.json();
            console.log('[AUTH.HTML] Response received:', data);

            if (!data.success) {
                if (data.buses) {
                    const select = newForm.querySelector('select[name="walking_bus"]');
                    if (select) {
                        select.innerHTML = data.buses.map(bus =>
                            `<option value="${bus.id}" ${bus.id == data.selected_bus_id ? 'selected' : ''}>${bus.name}</option>`
                        ).join('');
                    }
                }
                showErrorMessage(newForm, data.error);
                return;
            }

            const { auth_token: authToken, redirect_url: redirectUrl } = data;
            if (authToken) {
                console.log('[AUTH.HTML] Processing auth token');
                await tokenManager.storeToken(authToken);
                window.location.replace(redirectUrl);
            }
        } catch (error) {
            console.error('[AUTH.HTML] Login error:', error);
            showErrorMessage(newForm, 'Ein unerwarteter Fehler ist aufgetreten. Bitte versuchen Sie es erneut.');
        }
    });
}


async function attemptAutoLogin() {
    try {
        if (!await tokenManager.getToken()) return false;
        window.location.replace('/');
        return true;
    } catch (error) {
        console.warn('Automatische Anmeldung nicht verfügbar', error);
        return false;
    }
}


// Helper function for error display
function showErrorMessage(form, message) {
    const errorDiv = document.querySelector('.alert-danger') ||
                    document.createElement('div');
    errorDiv.className = 'alert alert-danger';
    errorDiv.textContent = message;

    const formContainer = form.parentNode;
    const existingError = formContainer.querySelector('.alert-danger');
    if (existingError) {
        formContainer.removeChild(existingError);
    }
    formContainer.insertBefore(errorDiv, form);
}

window.handleLogout = async function() {
    try {
        // Clear localStorage first
        tokenManager.invalidate();
        localStorage.clear();

        // Call backend logout route
        const response = await fetch('/logout');
        const data = await response.json();

        // Unregister all service workers
        if ('serviceWorker' in navigator) {
            const registrations = await navigator.serviceWorker.getRegistrations();
            for (const registration of registrations) {
                await registration.unregister();
            }
        }

        // Delete all caches completely
        if ('caches' in window) {
            const cacheKeys = await caches.keys();
            await Promise.all(
                cacheKeys.map(key => caches.delete(key))
            );
        }

        window.location.href = '/login';
    } catch (error) {
        console.error('[AUTH.HTML][LOGOUT] Error during logout:', error);
        window.location.href = '/login';
    }
}


navigator.serviceWorker?.addEventListener('message', async (event) => {
    if (event.data.type === 'AUTH_ERROR' && event.data.status === 401) {
        await tokenManager.clearToken();
        window.location.href = '/login';
    }
});
