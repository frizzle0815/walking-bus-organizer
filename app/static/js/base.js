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
    const registration = await navigator.serviceWorker.register('/static/service-worker.js');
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
        if (!registration.installing && !registration.waiting) await registration.update();
        const next = registration.installing || registration.waiting;
        if (next) await waitForActivation(next);
    } catch (error) {
        console.warn('Worker-Update fehlgeschlagen', error);
    }
    const message = await askWorker(registration.active, 'CHECK_VERSION');
    if (message.type !== 'VERSION_INFO') return;
    const previous = localStorage.getItem('app_version');
    localStorage.setItem('app_version', message.version);
    if (previous && previous !== message.version) await reloadCorePagesforiOS();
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

 navigator.serviceWorker?.addEventListener('controllerchange', () => {
    console.log('[BASE.HTML][UPDATE] New service worker took control, reloading page');
    window.location.reload();
});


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
            await fetchWithAuth('/api/pwa-setup', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ browser_token: browserToken })
            });
            console.log('[PWA-MANAGER] iOS setup successful');
        } catch (error) {
            console.log('[PWA-MANAGER] iOS setup failed:', error);
        }
    },

    isInstalled() {
        return this.status.isInstalled;
    }
};

 // PWA installation handling
 let deferredPrompt;

 window.addEventListener('beforeinstallprompt', (e) => {
    deferredPrompt = e;
    const installAppItem = document.getElementById('install-app-item');
    if (installAppItem) {
        installAppItem.style.display = 'block';
    }
});

const installApp = document.getElementById('install-app');
if (installApp) {
    installApp.addEventListener('click', async () => {
        if (!deferredPrompt) return;

        // Show the install prompt
        deferredPrompt.prompt();

        // Wait for the user to respond to the prompt
        const { outcome } = await deferredPrompt.userChoice;
        console.log(`User response to the install prompt: ${outcome}`);

        // Clear the deferredPrompt variable
        deferredPrompt = null;

        // Hide the install button
        const installAppItem = document.getElementById('install-app-item');
        if (installAppItem) {
            installAppItem.style.display = 'none';
        }
    });
}

 // Main initialization
 document.addEventListener('DOMContentLoaded', async () => {
     console.log('[BASE.HTML] fetchWithAuth available:', typeof window.fetchWithAuth);

    if (window.location.pathname !== '/login') {
        startPushWorker().catch(console.warn);
    }

     if (window.location.pathname === '/login') {
        const autoLoginSuccessful = await attemptAutoLogin();
        if (!autoLoginSuccessful) {
            loginUser();
        }
    }

     // UI Components initialization
     const darkModeToggle = document.getElementById('darkModeToggle');
     const prefersDarkScheme = window.matchMedia('(prefers-color-scheme: dark)');
     const navbar = document.querySelector('.navbar-collapse');

     // Size control visibility
     const sizeControlContainer = document.getElementById('size-control-container');
     if (sizeControlContainer && window.location.pathname === '/') {
         sizeControlContainer.style.display = 'block';
     }

     // Navbar click handling
     if (navbar) {
         document.addEventListener('click', (event) => {
             if (navbar.classList.contains('show') &&
                 !navbar.contains(event.target) &&
                 !event.target.classList.contains('navbar-toggler')) {
                 document.querySelector('.navbar-toggler').click();
             }
         });
     }

     // Dark mode initialization and handlers
     if (darkModeToggle) {
         const storedTheme = localStorage.getItem('theme');
         if (storedTheme) {
             document.documentElement.setAttribute('data-theme', storedTheme);
             updateDarkModeIcon(storedTheme === 'dark');
         } else if (prefersDarkScheme.matches) {
             document.documentElement.setAttribute('data-theme', 'dark');
             updateDarkModeIcon(true);
         }

         darkModeToggle.addEventListener('click', () => {
             const currentTheme = document.documentElement.getAttribute('data-theme');
             const newTheme = currentTheme === 'dark' ? 'light' : 'dark';
             document.documentElement.setAttribute('data-theme', newTheme);
             localStorage.setItem('theme', newTheme);
             updateDarkModeIcon(newTheme === 'dark');
         });

         prefersDarkScheme.addEventListener('change', (e) => {
             if (!localStorage.getItem('theme')) {
                 const newTheme = e.matches ? 'dark' : 'light';
                 document.documentElement.setAttribute('data-theme', newTheme);
                 updateDarkModeIcon(e.matches);
             }
         });
     }

     if (window.location.pathname === '/login') updateNotificationIndicator();
 });

 function updateDarkModeIcon(isDark) {
     const icon = darkModeToggle.querySelector('i');
     icon.classList.remove('fa-sun', 'fa-moon');
     icon.classList.add(isDark ? 'fa-sun' : 'fa-moon');
 }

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

async function reloadCorePagesforiOS() {
    const pagesToReload = [
        '/',  // base.html is included in all
    ];

    const timestamp = Date.now();

    // Fetch all pages with timestamp parameter only
    await Promise.all(
        pagesToReload.map(page =>
            fetch(`${page}?v=${timestamp}`)
        )
    );
}
