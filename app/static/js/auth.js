(function() {
    window.TokenManager = class TokenManager {
        // Share simultaneous checks and briefly reuse a verified token in this tab.
        // Every protected request still goes through require_auth on the server.
        async getToken({force = false} = {}) {
            if (force && this.activity) await this.activity;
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
            if (data.authenticated && data.auth_token) {
                if (window.location?.pathname !== '/') window.checkMenuUpdate?.(response.headers.get('X-WB-Version'));
                return data.auth_token;
            }

            if (data.authenticated !== false) throw new Error('Invalid cookie check response');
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
            if (result.success !== false) throw new Error('Invalid token check response');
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
            // Das HttpOnly-Cookie braucht der Server noch für /logout.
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
    // Ein verspätetes 401 kann noch zum vorherigen Token gehören. Nur nach
    // bestätigter Ablehnung von Cookie und Backup zur Anmeldung wechseln.
    async function checkSession() {
        try {
            if (!await tokenManager.getToken({force: true})) window.location.href = '/login';
        } catch (error) {
            console.warn('Anmeldung derzeit nicht prüfbar', error);
        }
    }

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
        if (response.status === 401) await checkSession();
        return response;
    };

    if (!window.axios) return;
    // Initialize Axios interceptor
    axios.interceptors.request.use(async (config) => {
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
        async error => {
            if (error.response?.status === 401) await checkSession();
            return Promise.reject(error);
        }
    );
})();


function loginUser() {
    const form = document.getElementById('loginForm');
    if (!form) return;

    const password = form.elements.password;
    const toggle = document.getElementById('show-password');
    toggle.onclick = () => {
        const visible = password.type === 'password';
        password.type = visible ? 'text' : 'password';
        toggle.setAttribute('aria-pressed', String(visible));
        toggle.querySelector('i').className = visible ? 'bi bi-eye-slash' : 'bi bi-eye';
    };

    const submit = form.querySelector('[type="submit"]');
    const error = form.querySelector('.login-error');
    form.onsubmit = async event => {
        event.preventDefault();
        if (submit.disabled) return;
        error.hidden = true;
        submit.disabled = true;
        submit.textContent = 'Anmeldung läuft …';
        try {
            const response = await fetch(form.action, {
                method: 'POST',
                body: new FormData(form),
                headers: {Accept: 'application/json', 'X-Requested-With': 'XMLHttpRequest'}
            });
            const data = await response.json();
            if (response.ok && data.success && data.auth_token) {
                await tokenManager.storeToken(data.auth_token);
                window.location.replace(data.redirect_url);
                return;
            }
            error.textContent = data.error || 'Anmeldung fehlgeschlagen. Bitte versuche es erneut.';
        } catch {
            error.textContent = 'Anmeldung fehlgeschlagen. Bitte prüfe deine Verbindung.';
        }
        error.hidden = false;
        submit.disabled = false;
        submit.textContent = 'Anmelden';
    };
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


window.handleLogout = async function() {
    try {
        // Clear localStorage first
        tokenManager.clearToken();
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
