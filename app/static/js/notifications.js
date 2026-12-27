let pendingChanges = new Set(); // Track changed participant IDs

class NotificationManager {
    async init() {
        if (!('serviceWorker' in navigator) || !('PushManager' in window)) {
            throw new Error('Push wird nicht unterstützt');
        }
        this.registration = await registerServiceWorker();
        const response = await fetchWithAuth('/api/notifications/vapid-key');
        if (!response?.ok) throw new Error('Push-Schlüssel fehlt');
        this.publicKey = await response.text();
    }

    async loadExistingSubscriptions() {
        const response = await fetchWithAuth('/api/notifications/subscription');
        if (!response?.ok) throw new Error('Abonnement nicht verfügbar');
        const {participantIds, subscription} = await response.json();
        this.saved = subscription;
        for (const id of participantIds) {
            const checkbox = document.getElementById('participant' + id);
            if (checkbox) checkbox.checked = true;
        }
        const device = await this.registration.pushManager.getSubscription();
        if (subscription && (!subscription.is_active || device?.endpoint !== subscription.endpoint)) {
            // iOS may need another explicit user gesture to renew permission.
            pendingChanges.add('restore');
            document.getElementById('saveSubscriptions').disabled = false;
        }
    }

    async subscribeUserToPush(participantIds) {
        if (Notification.permission !== 'granted' &&
            await Notification.requestPermission() !== 'granted') {
            throw new Error('Berechtigung fehlt');
        }
        const expired = [404, 410].includes(this.saved?.last_error_code);
        const device = await ensurePushDevice(this.registration, this.publicKey,
            expired ? this.saved.endpoint : null);
        const response = await fetchWithAuth('/api/notifications/subscription', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({subscription: device.toJSON(), participantIds})
        });
        if (!response?.ok) throw new Error('Speichern fehlgeschlagen');
        this.saved = device.toJSON();
    }

    async unsubscribeFromPush() {
        const response = await fetchWithAuth('/api/notifications/subscription', {
            method: 'DELETE',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({complete_removal: true})
        });
        if (!response?.ok) throw new Error('Abmelden fehlgeschlagen');
        this.saved = null;
        const device = await this.registration.pushManager.getSubscription();
        if (device) await device.unsubscribe();
    }
}

// Create instance and initialize
const notificationManager = new NotificationManager();

document.addEventListener('DOMContentLoaded', async () => {
    console.log('[NOTI.HTML] DOM Content Loaded');

    // Check PWA status using PWAManager
    await window.PWAManager.check();
    const pwaCheckElement = document.getElementById('pwaCheck');
    const env = detectEnvironment();

    console.log('[NOTI.HTML] Environment:', env, 'PWA Status:', window.PWAManager.isInstalled());

    // Update PWA status UI
    updateStatusElement(
        pwaCheckElement,
        window.PWAManager.isInstalled() ? 'installed' : 'notInstalled',
        'App ist installiert',
        'App muss noch installiert werden (Android) bzw. dem Home Bildschirm hinzugefügt werden (iOS)'
    );

    // Handle non-installed state
    if (!window.PWAManager.isInstalled()) {
        const notificationCheckElement = document.getElementById('notificationCheck');
        updateStatusElement(
            notificationCheckElement,
            'needsInstall',
            '',
            'Installation erforderlich für Benachrichtigungen'
        );
        return;
    }

    // Proceed with notification setup for installed apps
    try {
        await notificationManager.init();
        await notificationManager.loadExistingSubscriptions();

        const notificationCheckElement = document.getElementById('notificationCheck');
        const notificationPermission = await checkNotificationPermission();

        updateStatusElement(
            notificationCheckElement,
            notificationPermission,
            'Berechtigung für Benachrichtigungen wurde erteilt.',
            'Berechtigung für Benachrichtigungen muss noch erteilt werden.'
        );

        setupCheckboxListeners();
        updateTestNotificationButtonState();
    } catch (error) {
        console.error('[NOTI.HTML] Notification setup error:', error);
        showToast('Fehler bei der Benachrichtigungs-Initialisierung', 'error');
    }
});


// Move checkbox setup to separate function
function setupCheckboxListeners() {
    document.querySelectorAll('.participant-checkbox').forEach(checkbox => {
        checkbox.addEventListener('change', () => {
            console.log('[NOTI.HTML] Checkbox changed, tracking for save');
            pendingChanges.add(parseInt(checkbox.value));
            document.getElementById('saveSubscriptions').disabled = false;
        });
    });
}



document.getElementById('saveSubscriptions').addEventListener('click', async () => {
    const saveButton = document.getElementById('saveSubscriptions');
    const originalContent = saveButton.innerHTML;

    if (pendingChanges.size === 0) {
        showToast('Keine Änderungen vorhanden', 'info');
        return;
    }

    // Set loading state
    saveButton.disabled = true;
    saveButton.innerHTML = `
        <span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>
        Speichere...
    `;

    try {
        const selectedIds = Array.from(document.querySelectorAll('.participant-checkbox:checked'))
            .map(cb => parseInt(cb.value));

        // Check notification permission first
        if (selectedIds.length && Notification.permission === 'denied') {
            showToast('Benachrichtigungen sind blockiert. Bitte erlauben Sie Benachrichtigungen in Ihren Browser-Einstellungen.', 'error');
            return;
        }

        if (selectedIds.length === 0 && pendingChanges.size > 0) {
            console.log('[NOTI.HTML] Removing all subscriptions');
            await notificationManager.unsubscribeFromPush();
            updateTestNotificationButtonState();
            showToast('Alle Benachrichtigungen deaktiviert', 'info');
        } else if (selectedIds.length > 0) {
            console.log('[NOTI.HTML] Updating subscriptions with:', selectedIds);
            await notificationManager.subscribeUserToPush(selectedIds);
            updateTestNotificationButtonState();
            showToast('Einstellungen gespeichert', 'success');
        }

        // Update notification status display immediately
        const notificationCheckElement = document.getElementById('notificationCheck');
        const notificationPermission = await checkNotificationPermission();
        updateStatusElement(
            notificationCheckElement,
            notificationPermission,
            'Berechtigung für Benachrichtigungen wurde erteilt.',
            'Berechtigung für Benachrichtigungen muss noch erteilt werden.'
        );

        pendingChanges.clear();
        updateNotificationIndicator();

    } catch (error) {
        console.error('[NOTI.HTML] Error saving changes:', error);
        showToast('Fehler beim Speichern', 'error');
    } finally {
        // Always restore button state
        saveButton.innerHTML = originalContent;
        saveButton.disabled = pendingChanges.size === 0;
    }
});



// Enhanced device and browser detection
function detectEnvironment() {
    const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent);
    const isAndroid = /Android/.test(navigator.userAgent);

    // Browser detection
    const isChrome = /Chrome/.test(navigator.userAgent);
    const isSafari = /Safari/.test(navigator.userAgent) && !/Chrome/.test(navigator.userAgent);
    const isFirefox = /Firefox/.test(navigator.userAgent);

    const browserName = isChrome ? 'Chrome' :
                       isSafari ? 'Safari' :
                       isFirefox ? 'Firefox' : 'Browser';

    return {
        platform: isIOS ? 'ios' : isAndroid ? 'android' : 'other',
        browser: browserName
    };
}


function updateStatusElement(element, status, successText, failureText) {
    // Add debug logging
    console.log('[STATUS] Element found:', element);
    console.log('[STATUS] Element children:', {
        iconSpan: element.querySelector('.status-icon'),
        textSpan: element.querySelector('.flex-grow-1')
    });

    const env = detectEnvironment();
    const iconSpan = element.querySelector('.status-icon');
    const textSpan = element.querySelector('.flex-grow-1');

    // Verify elements exist
    if (!iconSpan || !textSpan) {
        console.error('[STATUS] Required elements not found');
        return;
    }

    // Force platform for testing
    if (env.platform === 'other') {
        env.platform = 'android'; // or 'ios' for testing
        console.log('[STATUS] Platform override for testing:', env.platform);
    }

    console.log('[STATUS] Updating element:', {
        element,
        status,
        successText,
        failureText,
        environment: detectEnvironment()
    });

    // Log for debugging
    console.log('[PERMISSIONS] Status check:', status);
    console.log('[PERMISSIONS] Environment:', env);

    // Handle PWA installation status
    if (status === 'installed' || status === 'notInstalled') {
        iconSpan.innerHTML = status === 'installed'
            ? '<i class="fas fa-check-circle text-success"></i>'
            : '<i class="fas fa-exclamation-circle text-warning"></i>';

        if (status === 'notInstalled') {
            if (env.platform === 'ios') {
                textSpan.innerHTML = `
                    <div class="installation-guide">
                        <p>Installation erforderlich: App zum Home-Bildschirm hinzufügen</p>
                        <ol>
                            <li>Safari-Browser verwenden</li>
                            <li>Auf Teilen-Symbol tippen</li>
                            <li>"Zum Home-Bildschirm hinzufügen" wählen</li>
                        </ol>
                        <img src="/static/images/ios-install-guide.png" class="ios-guide-image">
                    </div>`;
            } else if (env.platform === 'android') {
                textSpan.innerHTML = `
                    <div class="installation-guide">
                        <p>Installation erforderlich - Siehe Link im Menü</p>
                    </div>`;

                // Setup click handler after button is added to DOM
                setTimeout(() => {
                    const installButton = textSpan.querySelector('.install-trigger');
                    if (installButton && window.deferredPrompt) {
                        installButton.addEventListener('click', async (e) => {
                            e.preventDefault();
                            window.deferredPrompt.prompt();
                            const { outcome } = await window.deferredPrompt.userChoice;
                            console.log('[INSTALL] User response:', outcome);
                            window.deferredPrompt = null;

                            if (outcome === 'accepted') {
                                location.reload();
                            }
                        });
                    }
                });
            }
        } else {
            textSpan.textContent = successText;
        }
        return;
    }

    // Handle notification permission status
    switch(status) {
        case 'needsInstall':
            iconSpan.innerHTML = '<i class="fas fa-exclamation-circle text-warning"></i>';
            textSpan.textContent = 'Bitte erst installieren.';
            break;

        case 'unsupported':
            iconSpan.innerHTML = '<i class="fas fa-times-circle text-danger"></i>';
            textSpan.textContent = 'Benachrichtigungen werden nicht unterstützt';
            break;

        case 'granted':
            iconSpan.innerHTML = '<i class="fas fa-check-circle text-success"></i>';
            textSpan.innerHTML = `
                ${successText}
                ${env.platform === 'android' ? getBatteryOptimizationWarning(env.browser) : ''}
            `;
            break;

        case 'denied':
            iconSpan.innerHTML = '<i class="fas fa-times-circle text-warning"></i>';
            textSpan.innerHTML = getPermissionDeniedMessage(env);
            break;

        default:
            iconSpan.innerHTML = '<i class="fas fa-exclamation-circle text-warning"></i>';
            textSpan.innerHTML = 'Berechtigung fehlt. Wähle unten einen Teilnehmer, klicke "Änderungen speichern" und erlaube in der folgenden Abfrage die Benachrichtigungen.';
    }
}

function getBatteryOptimizationWarning(browser) {
    return `
        <div class="alert alert-info mt-3">
            <h6 class="fw-bold">Wichtiger Hinweis für zuverlässige Benachrichtigungen auf Android:</h6>
            <p class="mb-2">Bitte deaktiviere "App bei Nichtnutzung pausieren" für:</p>
            <ul class="mb-2">
                <li>WalkBus</li>
                <li>${browser}</li>
            </ul>
            <p>Einstellungen > Apps > App auswählen > App bei Nichtnutzung pausieren</p>
            <img src="/static/images/android-inactivity-settings.png" class="battery-settings-image">
        </div>`;
}

function getPermissionDeniedMessage(env) {
    const baseMessage = `
        <div class="text-danger mb-3">
            Benachrichtigungen wurden blockiert. Die Einstellung muss manuell geändert werden:
        </div>`;

    if (env.platform === 'ios') {
        return `
            ${baseMessage}
            <div class="ms-3">
                Einstellungen > Datenschutz & Sicherheit > WalkBus
            </div>`;
    } else {
        return `
            ${baseMessage}
            <div class="ms-3">
                Einstellungen > Apps > WalkBus > Berechtigungen
            </div>`;
    }
}


function checkNotificationPermission() {
    // First check if PWA is installed
    if (!window.PWAManager.isInstalled()) {
        return 'needsInstall';
    }

    // Check if notifications are supported
    if (!('Notification' in window)) {
        return 'unsupported';
    }

    // Return actual permission status
    return Notification.permission; // returns 'granted', 'denied' or 'default'
}

function showToast(message, type) {
    const toast = document.getElementById('notificationToast');
    const toastIcon = document.getElementById('toastIcon');
    const bsToast = new bootstrap.Toast(toast);

    // Set icon and color based on type
    switch(type) {
        case 'success':
            toastIcon.className = 'fas fa-check-circle text-success me-2';
            break;
        case 'error':
            toastIcon.className = 'fas fa-exclamation-circle text-danger me-2';
            break;
        case 'info':
            toastIcon.className = 'fas fa-info-circle text-info me-2';
            break;
        default:
            toastIcon.className = 'fas fa-bell me-2';
    }

    // Set message
    toast.querySelector('.toast-body').textContent = message;

    // Show toast
    bsToast.show();
}


function updateTestNotificationButtonState() {
    const testButton = document.getElementById('testNotification');
    const hasPermissions = Notification.permission === 'granted';
    const hasSelectedParticipants = document.querySelectorAll('.participant-checkbox:checked').length > 0;
    const isPWAInstalled = window.PWAManager.isInstalled();

    testButton.disabled = !(hasPermissions && hasSelectedParticipants && isPWAInstalled);
}

document.getElementById('testNotification').addEventListener('click', async () => {
    const selectedIds = Array.from(document.querySelectorAll('.participant-checkbox:checked'))
        .map(cb => parseInt(cb.value));

    if (selectedIds.length === 0) {
        showToast('Bitte wählen Sie mindestens einen Teilnehmer aus', 'info');
        return;
    }

    try {
        // Send delayed notification request
        const response = await fetchWithAuth('/api/notifications/test', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                participantIds: selectedIds
            })
        });

        if (response.ok) {
            // Show modal instead of toast
            const modal = new bootstrap.Modal(document.getElementById('testNotificationModal'));
            modal.show();
        } else {
            throw new Error('Fehler beim Senden der Test-Benachrichtigung');
        }
    } catch (error) {
        showToast('Fehler beim Senden der Test-Benachrichtigung', 'error');
        console.error(error);
    }
});
