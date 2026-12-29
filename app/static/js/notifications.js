class NotificationManager {
    async init() {
        const [registration, response] = await Promise.all([
            registerServiceWorker(), fetchWithAuth('/api/notifications/vapid-key')
        ]);
        if (!response?.ok) throw new Error('Push-Schlüssel fehlt');
        this.registration = registration;
        this.publicKey = await response.text();
        await this.loadExistingSubscriptions();
    }

    async loadExistingSubscriptions() {
        const response = await fetchWithAuth('/api/notifications/subscription?details=1');
        if (!response?.ok) throw new Error('Abonnement nicht verfügbar');
        const {participantIds, subscription, withoutStation = []} = await response.json();
        this.withoutStation = withoutStation;
        this.saved = subscription;
        this.ids = new Set(participantIds);
        const device = subscription && Notification.permission === 'granted'
            ? await this.registration.pushManager.getSubscription() : null;
        this.needsRestore = Boolean(subscription && (!subscription.is_active ||
            !device || device.endpoint !== subscription.endpoint ||
            [404, 410].includes(subscription.last_error_code)));
    }

    async subscribeUserToPush(participantIds) {
        // iOS benötigt die Berechtigungsabfrage direkt beim Tippen auf Speichern.
        if (Notification.permission !== 'granted' &&
            await Notification.requestPermission() !== 'granted') {
            throw new Error('Berechtigung fehlt');
        }
        const expired = [404, 410].includes(this.saved?.last_error_code);
        const device = await ensurePushDevice(this.registration, this.publicKey,
            expired ? this.saved.endpoint : null);
        const subscription = device.toJSON();
        const response = await fetchWithAuth('/api/notifications/subscription', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({subscription, participantIds})
        });
        if (!response?.ok) throw new Error('Speichern fehlgeschlagen');
        this.saved = subscription;
        this.ids = new Set(participantIds);
        this.needsRestore = false;
    }

    async unsubscribeFromPush() {
        const response = await fetchWithAuth('/api/notifications/subscription', {
            method: 'DELETE',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({complete_removal: true})
        });
        if (!response?.ok) throw new Error('Abmelden fehlgeschlagen');
        const endpoint = this.saved?.endpoint;
        this.saved = null;
        this.withoutStation = [];
        this.ids = new Set();
        this.needsRestore = false;
        // Die Löschung auf dem Server gilt auch bei fehlender Geräteregistrierung.
        try {
            const device = await this.registration.pushManager.getSubscription();
            if (device && device.endpoint === endpoint) await device.unsubscribe();
        } catch (error) {
            console.warn('Lokale Push-Registrierung konnte nicht entfernt werden', error);
        }
    }

    async sendTest() {
        if (!this.saved || !this.ids.size || this.needsRestore || Notification.permission !== 'granted') {
            throw new Error('Keine aktive Auswahl');
        }
        const response = await fetchWithAuth('/api/notifications/test', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({participantIds: [...this.ids]})
        });
        if (!response?.ok) throw new Error('Testversand fehlgeschlagen');
    }
}

// Create instance after the shared PWA helpers have loaded.
document.addEventListener('DOMContentLoaded', () => {
    const manager = new NotificationManager();
    const root = document.getElementById('reminders');
    const find = selector => root.querySelector(selector);
    const status = find('#reminderStatus');
    const retry = find('#retry');
    const androidTip = find('#androidTip');
    const help = find('#reminderHelp');
    const testArea = find('#testArea');
    const selection = find('#selection');
    const children = [...selection.querySelectorAll('.child')];
    const actions = find('#actions');
    const undo = find('#undo');
    const save = find('#saveSubscriptions');
    const test = find('#testNotification');
    const testHint = find('#testArea p');
    const initialHint = testHint.textContent;
    const errorText = find('#reminderError');
    const dialog = find('dialog');
    const android = /Android/i.test(navigator.userAgent);
    const ios = /iPhone|iPad|iPod/i.test(navigator.userAgent) ||
        (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    let busy = false;
    let choice = new Set();

    function showStatus(title, message, icon = 'bi bi-bell-slash', canRetry = false) {
        status.classList.toggle('active', icon === 'bi bi-bell');
        find('h1 i').className = icon;
        find('h1 span').textContent = title;
        find('#reminderStatus p').textContent = message;
        find('#reminderStatus p').hidden = !message;
        retry.hidden = !canRetry;
    }

    function names() {
        return children.filter(child => manager.ids.has(Number(child.value)))
            .map(child => child.querySelector('span').textContent).join(', ');
    }

    function render() {
        const blocked = Notification.permission === 'denied';
        const paused = manager.saved && (manager.needsRestore || Notification.permission !== 'granted');
        const emptySubscription = manager.saved && !manager.ids.size;
        const active = !blocked && !paused && manager.ids.size > 0;
        const changed = choice.size !== manager.ids.size || [...choice].some(id => !manager.ids.has(id));

        if (blocked) {
            const path = ios ? 'Einstellungen → Mitteilungen → WalkBus' :
                android ? 'Einstellungen → Apps → WalkBus → Benachrichtigungen' : 'den Browsereinstellungen';
            showStatus('Mitteilungen sind blockiert', 'Erlaube Mitteilungen unter ' + path + '.',
                'bi bi-bell-slash', true);
        } else if (emptySubscription && manager.withoutStation.length) {
            showStatus('Erinnerungen pausiert', '');
        } else if (emptySubscription) {
            showStatus('Keine Auswahl mehr verfügbar', 'Wähle die Kinder erneut aus oder schalte die Erinnerungen aus.');
        } else if (active) {
            showStatus('Erinnerungen aktiv', (changed ? 'Bisher aktiv für ' : 'Auf diesem Gerät für ') +
                names() + '.', 'bi bi-bell');
        } else if (paused && manager.ids.size) {
            showStatus('Erinnerungen pausiert', 'Deine Auswahl ist gespeichert. Aktiviere sie auf diesem Gerät erneut.');
        } else {
            showStatus('Erinnerungen einrichten', Notification.permission === 'granted'
                ? 'Wähle die Kinder aus, für die du Erinnerungen erhalten möchtest.'
                : 'Wähle die Kinder aus und erlaube anschließend Mitteilungen auf diesem Gerät.');
        }

        const hint = find('#withoutStation');
        hint.hidden = blocked || !manager.withoutStation.length;
        hint.textContent = hint.hidden ? '' : 'Für ' + manager.withoutStation.join(', ') +
            ' pausieren die Erinnerungen, bis wieder eine Station zugeordnet ist.';
        selection.hidden = blocked;
        for (const child of children) {
            const selected = choice.has(Number(child.value));
            child.setAttribute('aria-pressed', String(selected));
            child.querySelector('i').className = selected ? 'bi bi-bell' : 'bi bi-bell-slash';
            child.disabled = busy;
        }
        for (const station of selection.querySelectorAll('.reminder-station')) {
            station.querySelector('.count').textContent = station.querySelectorAll('[aria-pressed=true]').length;
        }

        const remove = blocked || !choice.size;
        undo.hidden = blocked || !changed;
        undo.disabled = save.disabled = test.disabled = retry.disabled = busy;
        save.hidden = blocked ? !manager.saved : !changed && !paused && !emptySubscription;
        save.classList.toggle('btn-danger', remove);
        save.classList.toggle('btn-primary', !remove);
        save.textContent = remove ? 'Alle Erinnerungen ausschalten' :
            paused ? 'Erneut aktivieren' : manager.ids.size ? 'Auswahl speichern (' + choice.size + ')' :
                'Erinnerungen aktivieren';
        actions.hidden = save.hidden && errorText.hidden;
        testArea.hidden = !active || changed;
        help.hidden = blocked;
        const beforeTip = active ? testArea : status;
        if (androidTip.previousElementSibling !== beforeTip) beforeTip.after(androidTip);
    }

    async function init() {
        if (busy) return;
        busy = true;
        androidTip.hidden = !android;
        errorText.hidden = actions.hidden = selection.hidden = true;
        testArea.hidden = help.hidden = true;
        showStatus('Erinnerungen werden geladen …', '', 'fas fa-spinner fa-spin');
        try {
            await window.PWAManager.check();
            if (!window.PWAManager.isInstalled()) {
                find('#iosGuide').hidden = !ios;
                showStatus(ios ? 'Zum Home-Bildschirm hinzufügen' : 'Walking Bus installieren',
                    ios ? 'Öffne die Seite in Safari. Tippe auf Teilen und dann auf „Zum Home-Bildschirm“. Öffne WalkBus über das neue Symbol.' :
                        'Wähle im Menü „App installieren“ und öffne WalkBus anschließend über das neue Symbol.');
                return;
            }
            if (!navigator.serviceWorker || !window.PushManager || !window.Notification) {
                showStatus('Keine Push-Unterstützung', 'Dieses Gerät oder dieser Browser unterstützt keine Push-Mitteilungen.');
                return;
            }
            await manager.init();
            // Gelöschte Kinder dürfen weder mitgesendet werden noch das Abmelden verhindern.
            const available = new Set(children.map(child => Number(child.value)));
            manager.ids = new Set([...manager.ids].filter(id => available.has(id)));
            choice = new Set(manager.ids);
        } catch (error) {
            console.error('Erinnerungen konnten nicht geladen werden', error);
            showStatus('Laden fehlgeschlagen', 'Prüfe deine Verbindung und versuche es erneut.', 'bi bi-exclamation-circle', true);
            return;
        } finally {
            busy = false;
        }
        render();
    }

    selection.addEventListener('click', event => {
        const child = event.target.closest('.child');
        if (!child || busy) return;
        const id = Number(child.value);
        if (choice.has(id)) choice.delete(id);
        else choice.add(id);
        errorText.hidden = true;
        render();
    });
    undo.onclick = () => {
        choice = new Set(manager.ids);
        errorText.hidden = true;
        render();
    };
    retry.onclick = init;

    async function submit(action) {
        if (busy) return;
        busy = true;
        errorText.hidden = true;
        render();
        const button = action === 'test' ? test : save;
        const original = button.innerHTML;
        button.innerHTML = '<i class="fas fa-spinner fa-spin" aria-hidden="true"></i> ' +
            (action === 'test' ? 'Wird geplant …' : 'Speichern …');
        try {
            if (action === 'test') {
                await manager.sendTest();
                testHint.textContent = 'Der Test startet in zwei Minuten. Schließe die App vollständig, um den Empfang im Hintergrund zu testen.';
            } else {
                if (action === 'remove') await manager.unsubscribeFromPush();
                else await manager.subscribeUserToPush([...choice]);
                choice = new Set(manager.ids);
                testHint.textContent = initialHint;
                updateNotificationIndicator();
            }
        } catch (error) {
            console.error('Erinnerungen', error);
            if (action === 'test') {
                testHint.textContent = 'Test konnte nicht eingeplant werden. Bitte versuche es erneut.';
            } else {
                errorText.hidden = false;
                errorText.textContent = action === 'save' && Notification.permission === 'default'
                    ? 'Bitte erlaube Mitteilungen, um Erinnerungen zu aktivieren.'
                    : 'Änderung nicht gespeichert. Bitte versuche es erneut.';
            }
        } finally {
            button.innerHTML = original;
            busy = false;
            render();
        }
    }

    function confirmAction(action) {
        const remove = action === 'remove';
        find('#confirmTitle').textContent = remove ? 'Erinnerungen ausschalten?' : 'Testnachricht senden?';
        find('dialog p').textContent = remove ?
            'Du erhältst auf diesem Gerät keine Erinnerungen mehr. Die Teilnahme der Kinder bleibt unverändert.' :
            'Du erhältst in zwei Minuten je eine Testnachricht für ' + names() + '.';
        const confirm = find('#confirm');
        confirm.className = 'btn flex-fill ' + (remove ? 'btn-danger' : 'btn-primary');
        confirm.textContent = remove ? 'Ausschalten' : 'Test starten';
        confirm.onclick = () => {
            dialog.close();
            submit(action);
        };
        dialog.showModal();
    }
    find('#cancel').onclick = () => dialog.close();
    test.onclick = () => confirmAction('test');
    save.onclick = () => {
        if (choice.size && Notification.permission !== 'denied') submit('save');
        else confirmAction('remove');
    };
    init().finally(globalThis.revealMenuPage);
});
