// The push worker owns /static/. The read-only offline worker at / stays separate.
let pushRegistration;
const activatingWorkers = new WeakSet();

function requestActivation(worker) {
    if (worker.state !== 'installed' || activatingWorkers.has(worker)) return;
    activatingWorkers.add(worker);
    worker.postMessage({type: 'SKIP_WAITING'});
}

function registerServiceWorker() {
    if (!pushRegistration) {
        pushRegistration = activatePushWorker().catch(error => {
            pushRegistration = null;
            throw error;
        });
    }
    return pushRegistration;
}

async function activatePushWorker() {
    const version = document.documentElement.dataset.pushVersion;
    const registration = await navigator.serviceWorker.register('/static/service-worker.js?v=' + version,
        {updateViaCache: 'none'});
    registration.addEventListener('updatefound', () => {
        const worker = registration.installing;
        worker?.addEventListener('statechange', () => {
            requestActivation(worker);
        });
    });
    if (!registration.active || registration.active.state !== 'activated') {
        await waitForActivation(registration.installing || registration.waiting || registration.active);
    }
    return registration;
}

async function waitForActivation(worker) {
    if (!worker) throw new Error('Kein Push-Worker vorhanden');
    await new Promise((resolve, reject) => {
        function finish(error) {
            clearTimeout(timer);
            worker.removeEventListener('statechange', check);
            if (error) reject(error);
            else resolve();
        }
        function check() {
            requestActivation(worker);
            if (worker.state === 'activated') finish();
            if (worker.state === 'redundant') finish(new Error('Push-Worker nicht aktiviert'));
        }
        const timer = setTimeout(() => finish(new Error('Push-Worker antwortet nicht')), 10000);
        worker.addEventListener('statechange', check);
        check();
    });
}

function askWorker(worker, type) {
    return new Promise((resolve, reject) => {
        const channel = new MessageChannel();
        function finish(data, error) {
            clearTimeout(timer);
            channel.port1.close();
            if (error) reject(error);
            else resolve(data);
        }
        const timer = setTimeout(() => finish(null, new Error('Zeitüberschreitung: ' + type)), 5000);
        channel.port1.onmessage = event => finish(event.data);
        try {
            worker.postMessage({type}, [channel.port2]);
        } catch (error) {
            finish(null, error);
        }
    });
}

async function checkVersion(registration) {
    try {
        const next = registration.installing || registration.waiting;
        if (next) await waitForActivation(next);
    } catch (error) {
        console.warn('Worker-Update fehlgeschlagen', error);
    }
    const message = await askWorker(registration.active, 'CHECK_VERSION');
    if (message.type !== 'VERSION_INFO') return;
    // Der Push-Worker bleibt unabhängig von der Version der geöffneten Seite.
    localStorage.setItem('app_version', message.version);
}

async function enablePeriodicSync(registration) {
    if (!registration.periodicSync || !navigator.permissions) return;
    const status = await navigator.permissions.query({name: 'periodic-background-sync'});
    if (status.state === 'granted') {
        await registration.periodicSync.register('keep-alive', {minInterval: 15 * 60 * 1000});
    }
}

async function startPushWorker() {
    if (!navigator.serviceWorker) return;
    const registration = await registerServiceWorker();
    // Optional browser features must not block login, navigation or the live view.
    checkVersion(registration).catch(console.warn);
    enablePeriodicSync(registration).catch(console.warn);
    await updateNotificationIndicator();
}

// Nur Menüseiten nehmen am automatischen Wechsel teil. Login-Links und
// PWA-Installation dürfen während der Anmeldung niemals neu geladen werden.
function watchMenuUpdates() {
    const service = navigator.serviceWorker;
    if (!service) return;
    let editing = false;
    let reloading = false;
    let updatePending = false;
    // Auf Unterseiten können auch Sortierfolgen und Auswahlen ungespeichert sein.
    if (window.location.pathname !== '/') {
        for (const type of ['pointerdown', 'keydown', 'input']) {
            document.addEventListener(type, () => { editing = true; }, {once: true});
        }
    }

    async function refreshWhenIdle() {
        if (!updatePending || reloading || editing) return;
        if (window.tokenManager?.activity) await window.tokenManager.activity;
        if (!updatePending || reloading || editing || document.hidden || navigator.onLine === false) return;
        if (document.querySelector('dialog[open], .modal.show, .offcanvas.show') ||
            document.getElementById('calendarModal')?.offsetHeight) return;
        if (document.querySelector('[aria-busy="true"]') || (typeof live !== 'undefined' && live.savesInFlight)) {
            setTimeout(refreshWhenIdle, 500);
            return;
        }
        reloading = true;
        window.location.reload();
    }
    service.addEventListener('controllerchange', async () => {
        if (!service.controller) return;
        try {
            const {version} = await askWorker(service.controller, 'MENU_VERSION');
            updatePending = version && version !== document.documentElement.dataset.menuVersion;
            await refreshWhenIdle();
        } catch (error) {
            console.warn('Menüversion nicht verfügbar', error);
        }
    });
    document.addEventListener('visibilitychange', refreshWhenIdle);
    window.addEventListener('online', refreshWhenIdle);
}

// Die Version kommt vom ohnehin nötigen Datenabruf. Gleichbleibender Scope
// erhält die Registrierung, die URL wechselt nur bei einem neuen Build.
async function checkMenuUpdate(version) {
    if (!version || !navigator.serviceWorker || !document.getElementById('app-menu')) return;
    try {
        const registration = await navigator.serviceWorker.register('/offline-worker.js?v=' + version,
            {updateViaCache: 'none'});
        const worker = registration.installing || registration.waiting;
        if (!worker) return;
        function check() {
            if (worker.state === 'installing') return;
            worker.removeEventListener('statechange', check);
            if (worker.state === 'installed') worker.postMessage({type: 'ACTIVATE_MENU'});
        }
        worker.addEventListener('statechange', check);
        check();
    } catch (error) {
        console.warn('Menü-Update nicht verfügbar', error);
    }
}

window.PWAManager = {
    status: { isInstalled: false },

    async check() {
        try {
            // iOS standalone check
            if (navigator.standalone) {
                this.status.isInstalled = true;
                await this.sendStatusToBackend(true);
                return this.status;
            }

            // Android/Desktop PWA check
            if (window.matchMedia('(display-mode: standalone)').matches) {
                this.status.isInstalled = true;
                await this.sendStatusToBackend(true);
                return this.status;
            }

            // Safari iOS check
            if (window.navigator.userAgent.includes('Safari') &&
                window.navigator.userAgent.includes('iPhone')) {
                if (window.navigator.standalone === true) {
                    this.status.isInstalled = true;
                    await this.sendStatusToBackend(true);
                    return this.status;
                }
            }

            // Not installed - handle setup
            this.status.isInstalled = false;
            await this.sendStatusToBackend(false);
            await this.setupIOSAutoLogin();
            return this.status;

        } catch (error) {
            console.log('[PWA-MANAGER] Check failed:', error);
            this.status.isInstalled = false;
            await this.sendStatusToBackend(false);
            return this.status;
        }
    },

    async sendStatusToBackend(status) {
        await fetchWithAuth('/api/pwa-status', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                is_installed: status,
                user_agent: navigator.userAgent  // Access userAgent directly from navigator
            })
        });
    },

    async setupIOSAutoLogin() {
        try {
            const browserToken = localStorage.getItem('browser_token');
            console.log('[PWA-MANAGER] Setting up iOS auto-login');
            const response = await fetchWithAuth('/api/pwa-setup', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ browser_token: browserToken })
            });
            if (response?.ok) {
                this.loginPreparedAt = Date.now();
                window.dispatchEvent(new Event('pwa-login-ready'));
            }
        } catch (error) {
            console.log('[PWA-MANAGER] iOS setup failed:', error);
        }
    },

    isInstalled() {
        return this.status.isInstalled;
    }
};

function setupInstallHint() {
    const menuButton = document.getElementById('install-app');
    const hint = document.getElementById('install-hint');
    if (!menuButton || !hint) return;

    const menu = document.getElementById('app-menu');
    const install = document.getElementById('install-now');
    const standalone = window.matchMedia('(display-mode: standalone)');
    const ios = /iPhone|iPad|iPod/i.test(navigator.userAgent) ||
        (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    const android = /Android/i.test(navigator.userAgent);
    const preference = 'walkingbus.installHint';
    const week = 7 * 24 * 60 * 60 * 1000;
    let deferredPrompt = null;
    let installed = false;

    function runningAsApp() {
        return installed || navigator.standalone || standalone.matches;
    }

    function close(choice) {
        hint.hidden = true;
        if (choice) localStorage.setItem(preference, choice);
    }

    function show() {
        install.hidden = ios;
        document.getElementById('install-steps').hidden = !ios;
        hint.hidden = false;
    }

    function update() {
        menuButton.hidden = runningAsApp() || !(ios || deferredPrompt);
        if (menuButton.hidden) return close();
        // Installationsangebot und Anmeldevorbereitung können in beliebiger Reihenfolge eintreffen.
        if (!(ios || android) || !document.getElementById('stations') ||
            !window.PWAManager.loginPreparedAt || document.hidden || !hint.hidden) return;
        const saved = localStorage.getItem(preference);
        if (saved === 'done' || Number(saved) > Date.now()) return;
        show();
        localStorage.setItem(preference, 'done');
    }

    function installApp() {
        if (runningAsApp() || (!ios && !deferredPrompt)) return;
        // Der Anmeldelink gilt fünf Minuten. Der Systemdialog braucht den direkten Klick.
        if (Date.now() - (window.PWAManager.loginPreparedAt || 0) >= 4 * 60 * 1000) {
            window.PWAManager.setupIOSAutoLogin();
        }
        if (ios) {
            show();
        } else if (deferredPrompt) {
            const prompt = deferredPrompt;
            deferredPrompt = null;
            menuButton.hidden = true;
            close();
            prompt.prompt().catch(error => console.warn('[PWA] Installation fehlgeschlagen', error));
        }
        window.bootstrap?.Offcanvas.getInstance(menu)?.hide();
    }

    window.addEventListener('beforeinstallprompt', event => {
        if (runningAsApp()) return;
        if (android) event.preventDefault();
        deferredPrompt = event;
        update();
    });
    window.addEventListener('appinstalled', () => {
        installed = true;
        deferredPrompt = null;
        close('done');
        menuButton.hidden = true;
    });
    window.addEventListener('pwa-login-ready', update);
    standalone.addEventListener?.('change', update);
    document.addEventListener('visibilitychange', update);
    menuButton.addEventListener('click', installApp);
    install.addEventListener('click', installApp);
    document.getElementById('install-dismiss').addEventListener('click', () => close('done'));
    document.getElementById('install-later').addEventListener('click', () => close(Date.now() + week));

    // Auch die letzte Zeile lässt sich über den Hinweis scrollen.
    if (window.ResizeObserver) {
        new ResizeObserver(() => {
            document.body.style.paddingBottom = hint.hidden ? '' :
                `calc(${hint.offsetHeight + 20}px + env(safe-area-inset-bottom))`;
        }).observe(hint);
    }
    update();
}

setupInstallHint();

// Bootstrap übernimmt Fokus, Hintergrund und Escape. Auf dem Handy lässt
// sich das Menü zusätzlich nach rechts wegwischen.
function setupSideMenu(menu) {
    let start;
    menu.addEventListener('touchstart', event => {
        start = event.touches.length === 1 && !event.target.closest('input, label')
            ? event.touches[0] : null;
    }, { passive: true });

    menu.addEventListener('touchend', event => {
        if (!start) return;
        const end = event.changedTouches[0];
        const dx = end.clientX - start.clientX;
        const dy = end.clientY - start.clientY;
        start = null;
        if (dx > 55 && dx > 2 * Math.abs(dy)) {
            bootstrap.Offcanvas.getInstance(menu)?.hide();
        }
    });

    menu.addEventListener('show.bs.offcanvas', () => {
        menu.querySelector('.offcanvas-body').scrollTop = 0;
    });
    window.addEventListener('pageshow', event => {
        if (event.persisted) bootstrap.Offcanvas.getInstance(menu)?.hide();
    });
}

// Der Link lädt sofort. Die Zielseite startet beide Animationen gemeinsam.
function setupMenuNavigation(menu) {
    let pending;
    // Nur ein Wechsel über das Seitenmenü übernimmt den bisherigen Hintergrund.
    window.addEventListener('pageswap', event => {
        const target = event.activation?.entry?.url;
        if (!pending || (target && target !== pending.href)) event.viewTransition?.skipTransition();
    });
    if (!menu) return;

    function clearPending() {
        pending?.removeAttribute('aria-busy');
        pending = null;
    }
    menu.querySelector('.offcanvas-body').addEventListener('click', event => {
        const link = event.target.closest('a');
        if (!link || event.defaultPrevented || event.button !== 0 ||
            event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || link.target) return;
        clearPending();
        if (link.hasAttribute('aria-current')) {
            event.preventDefault();
            bootstrap.Offcanvas.getInstance(menu)?.hide();
            return;
        }
        pending = link;
        pending.setAttribute('aria-busy', 'true');
    });
    menu.addEventListener('hide.bs.offcanvas', clearPending);
    window.addEventListener('pagehide', () => {
        if (!pending) return;
        try {
            sessionStorage.setItem('walkingbus.menuDestination', pending.href);
        } catch { /* Navigation funktioniert auch ohne Speicher. */ }
        clearPending();
    });
}

setupMenuNavigation(document.getElementById('app-menu'));

 // Main initialization
 document.addEventListener('DOMContentLoaded', async () => {
     console.log('[BASE.HTML] fetchWithAuth available:', typeof window.fetchWithAuth);

    if (window.location.pathname !== '/login') {
        startPushWorker().catch(console.warn);
    }

     if (window.location.pathname === '/login') {
        loginUser();
        await attemptAutoLogin();
    }

     // UI Components initialization
     const darkModeToggle = document.getElementById('darkModeToggle');
     const prefersDarkScheme = window.matchMedia('(prefers-color-scheme: dark)');
     const menu = document.getElementById('app-menu');
     if (menu) {
         setupSideMenu(menu);
         watchMenuUpdates();
     }

     const root = document.documentElement;
     function applyTheme(theme) {
         setPageTheme(theme);
         darkModeToggle?.setAttribute('aria-checked', String(theme === 'dark'));
     }

     applyTheme(root.dataset.bsTheme);
     darkModeToggle?.addEventListener('click', () => {
         const theme = root.dataset.bsTheme === 'dark' ? 'light' : 'dark';
         applyTheme(theme);
         localStorage.setItem('theme', theme);
     });

     prefersDarkScheme.addEventListener('change', (event) => {
         if (!localStorage.getItem('theme')) applyTheme(event.matches ? 'dark' : 'light');
     });

     if (window.location.pathname === '/login') updateNotificationIndicator();
 });

let indicatorRequest = 0;
async function updateNotificationIndicator() {
    const indicator = document.querySelector('.notification-indicator');
    if (!indicator || !navigator.serviceWorker) return;
    const request = ++indicatorRequest;
    try {
        const registration = await registerServiceWorker();
        const result = await askWorker(registration.active, 'CHECK_SUBSCRIPTION');
        if (request === indicatorRequest) indicator.classList.toggle('disabled', !result.hasSubscription);
    } catch (error) {
        console.warn('Push-Status nicht verfügbar', error);
    }
}
