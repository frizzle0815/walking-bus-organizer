(() => {
    'use strict';
    const root = document.getElementById('share');
    const find = (selector) => root.querySelector(selector);
    const generate = find('#generateBtn');
    const list = find('#activeTokensList');
    const error = find('#errorMessage');
    const dialog = find('dialog');
    const confirm = find('[data-action="confirm"]');
    const manual = find('#manualCopy');
    const feedback = find('#feedback');
    let links = [];
    let maximum = 0;
    let saving = false;
    let revision = 0;
    let expiryTimer, feedbackTimer;

    function notify(message) {
        clearTimeout(feedbackTimer);
        feedback.textContent = message;
        feedback.hidden = false;
        feedbackTimer = setTimeout(() => (feedback.hidden = true), 2200);
    }

    function showError(text) {
        find('#errorMessage span').textContent = text;
        error.hidden = false;
        find('#empty').hidden = true;
    }

    function remaining(link) {
        return Date.parse(link.expires_at) - Date.now();
    }

    function render(data) {
        clearTimeout(expiryTimer);
        links = data.filter((link) => remaining(link) > 0);
        const limit = links.length >= maximum;
        generate.disabled = saving || limit;
        find('#limit').hidden = !limit;
        find('#counter').hidden = false;
        find('#counter').textContent = links.length + ' / ' + maximum;
        find('#empty').hidden = links.length !== 0 || !error.hidden;
        find('#empty').textContent = 'Zurzeit gibt es keine aktiven Login-Links.';

        // Der regelmäßige Abgleich soll offene QR-Codes und die Textauswahl erhalten.
        const active = new Set(links.map((link) => link.token));
        if (dialog.open && !active.has(dialog.dataset.token)) dialog.close();
        for (const card of [...list.children]) {
            if (!active.has(card.dataset.token)) card.remove();
        }
        links.forEach((link, index) => {
            const existing = [...list.children].find((card) => card.dataset.token === link.token);
            if (existing) {
                if (list.children[index] !== existing) list.insertBefore(existing, list.children[index]);
                return;
            }
            const card = find('#linkTemplate').content.firstElementChild.cloneNode(true);
            card.dataset.token = link.token;
            const time = card.querySelector('time');
            time.dateTime = link.expires_at;
            const [date, clock] = link.deadline.split(', ');
            const hour = document.createElement('span');
            hour.textContent = clock;
            time.append('Gültig bis ' + date + ', ', hour);
            card.querySelector('img').src = 'data:image/png;base64,' + link.qr_code;
            card.querySelector('.preview').textContent = link.message;
            list.insertBefore(card, list.children[index] || null);
        });
        for (const [index, link] of links.entries()) {
            const minutes = Math.ceil(remaining(link) / 60000);
            list.children[index].querySelector('.created').textContent =
                'Erstellt um ' + link.created_time + ' Uhr · ' + minutes + ' Min. übrig';
        }
        if (links.length) {
            const delay = Math.min(60000, ...links.map(remaining));
            expiryTimer = setTimeout(() => render(links), Math.max(0, delay));
        }
    }

    async function refresh() {
        if (saving || document.hidden) return;
        const request = ++revision;
        try {
            const response = await fetchWithAuth('/api/temp-tokens', { cache: 'no-store' });
            if (!response?.ok) throw new Error();
            const data = await response.json();
            if (request !== revision) return;
            maximum = data.max;
            error.hidden = true;
            render(data.tokens);
        } catch {
            if (request === revision) showError('Die Links konnten nicht aktualisiert werden.');
        }
    }

    async function change(link) {
        if (saving) return;
        saving = true;
        revision++;
        error.hidden = true;
        const button = link ? confirm : generate;
        const original = button.innerHTML;
        let reload = false;
        generate.disabled = confirm.disabled = true;
        button.innerHTML = '<i class="fas fa-spinner fa-spin" aria-hidden="true"></i> Bitte warten …';
        try {
            const response = link
                ? await fetchWithAuth('/api/temp-token/' + encodeURIComponent(link.token), {
                      method: 'DELETE',
                  })
                : await fetchWithAuth('/api/generate-temp-token', { cache: 'no-store' });
            const data = await response.json();
            if (link) dialog.close();
            if (!response.ok) {
                if (response.status === 400 || response.status === 404) {
                    notify(link ? 'Der Link ist nicht mehr aktiv.' : data.error);
                    reload = true;
                    return;
                }
                throw new Error();
            }
            if (link) {
                links = links.filter((item) => item.token !== link.token);
                notify('Link deaktiviert');
            } else {
                links.unshift(data);
            }
        } catch {
            if (link) dialog.close();
            showError(link ? 'Deaktivieren fehlgeschlagen.' : 'Der Link konnte nicht erstellt werden.');
        } finally {
            saving = false;
            confirm.disabled = false;
            button.innerHTML = original;
            render(links);
            if (reload) refresh();
        }
    }

    function openDialog(link, action) {
        const qr = action === 'qr';
        const revoke = action === 'revoke';
        dialog.dataset.token = link.token;
        find('#shareTitle').textContent = qr
            ? 'QR-Code scannen'
            : revoke
              ? 'Link deaktivieren?'
              : 'Manuell kopieren';
        find('#largeQr').hidden = !qr;
        if (qr) find('#largeQr').src = 'data:image/png;base64,' + link.qr_code;
        find('#dialogText').textContent = qr
            ? 'Gültig bis ' + link.deadline
            : revoke
              ? 'Der Link und der QR-Code funktionieren danach nicht mehr. Bereits angemeldete Personen bleiben angemeldet.'
              : 'Dein Browser erlaubt kein automatisches Kopieren. Kopiere den markierten Text.';
        manual.hidden = qr || revoke;
        confirm.hidden = !revoke;
        find('[data-action="close"]').textContent = revoke ? 'Abbrechen' : 'Schließen';
        dialog.showModal();
        if (!manual.hidden) {
            manual.value = link[action];
            manual.focus();
            manual.select();
            manual.setSelectionRange(0, manual.value.length);
        }
    }

    async function copy(link, action) {
        try {
            await navigator.clipboard.writeText(link[action]);
            notify(action === 'url' ? 'Link kopiert' : 'Nachricht mit Link kopiert');
        } catch {
            if (!dialog.open && remaining(link) > 0) openDialog(link, action);
        }
    }

    root.addEventListener('click', (event) => {
        const button = event.target.closest('button');
        if (!button || saving) return;
        const action = button.dataset.action;
        if (button === generate) return change();
        if (action === 'refresh') return refresh();
        if (action === 'close') return dialog.close();
        const token = button.closest('[data-token]')?.dataset.token;
        const link = links.find((item) => item.token === token);
        if (!link || remaining(link) <= 0) {
            render(links);
            return notify('Dieser Link ist abgelaufen.');
        }
        if (action === 'confirm') return change(link);
        if (action === 'message' || action === 'url') return copy(link, action);
        openDialog(link, action);
    });
    dialog.addEventListener('cancel', (event) => {
        if (saving) event.preventDefault();
    });
    dialog.addEventListener('close', () => {
        manual.value = '';
        find('#largeQr').removeAttribute('src');
    });
    document.addEventListener('visibilitychange', refresh);
    setInterval(refresh, 60000);
    refresh().finally(globalThis.revealMenuPage);
})();
