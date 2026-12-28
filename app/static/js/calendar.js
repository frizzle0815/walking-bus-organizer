document.addEventListener('DOMContentLoaded', () => {
    const container = document.getElementById('calendar-container');
    const loading = document.getElementById('calendarLoading');
    const error = document.getElementById('calendarError');
    const more = document.getElementById('loadMoreMonths');
    const spinner = more.querySelector('.spinner-border');
    const today = container.dataset.today;
    const [firstYear, firstMonth] = today.split('-').map(Number);
    let loadedMonths = 0;
    let fetching = false;
    const monthFormat = new Intl.DateTimeFormat('de-DE', {month: 'long', year: 'numeric', timeZone: 'UTC'});
    const dayFormat = new Intl.DateTimeFormat('de-DE', {dateStyle: 'full', timeZone: 'UTC'});
    const modal = document.getElementById('reasonModal');
    const editor = new bootstrap.Modal(modal);
    const reasonInput = document.getElementById('reasonInput');
    const noteInput = document.getElementById('noteInput');
    const changeStatus = document.getElementById('changeStatus');
    const toggle = document.getElementById('toggleWalkingBus');
    const saveNote = document.getElementById('saveNote');
    const deleteNote = document.getElementById('deleteNote');
    const removeNote = document.getElementById('removeNote');
    const back = document.getElementById('backToNote');
    const saveError = document.getElementById('saveError');
    const saveResult = document.getElementById('saveResult');
    let selected;
    let saving = false;

    function reasonText(day) {
        return day.original_reason ? `${day.original_reason} → ${day.reason}` : day.reason;
    }

    function statusText(day) {
        if (day.is_active) return 'Walking Bus findet statt';
        return day.reason_type === 'MANUAL_OVERRIDE' ? 'Walking Bus abgesagt' : 'Kein Walking Bus';
    }

    function updateDay(cell, day) {
        cell.classList.toggle('day-active', day.is_active);
        cell.classList.toggle('day-inactive', !day.is_active);
        cell.classList.toggle('manual-override', day.reason_type === 'MANUAL_OVERRIDE');
        cell.querySelector('.day-reason').textContent = day.reason;
        cell.title = reasonText(day);
        const note = cell.querySelector('.day-note');
        note.hidden = !day.note;
        note.textContent = day.note || '';
        cell.setAttribute('aria-label', [dayFormat.format(new Date(day.date)), statusText(day),
            day.reason, day.note].filter(Boolean).join(', '));
    }

    function updateInputs() {
        const note = noteInput.value.trim();
        document.getElementById('noteCount').textContent = noteInput.value.length + ' / ' + noteInput.maxLength;
        document.getElementById('reasonCount').textContent = reasonInput.value.length + ' / ' + reasonInput.maxLength;
        saveNote.disabled = !note || note === selected.day.note;
        toggle.disabled = selected.day.reason_type !== 'MANUAL_OVERRIDE' && !reasonInput.value.trim();
        saveResult.textContent = '';
        saveError.hidden = true;
    }

    function showPanel(panel) {
        const isNote = panel === 'note';
        document.getElementById('noteEditor').hidden = !isNote;
        document.getElementById('statusEditor').hidden = panel !== 'status';
        document.getElementById('deletePrompt').hidden = panel !== 'delete';
        document.getElementById('cancelDay').hidden = !isNote;
        back.hidden = isNote;
        saveNote.hidden = !isNote;
        toggle.hidden = panel !== 'status';
        deleteNote.hidden = panel !== 'delete';
        removeNote.hidden = !selected.day.note;
        updateInputs();
        modal.querySelector('.modal-body').scrollTop = 0;
    }

    function renderEditor(day) {
        const manual = day.reason_type === 'MANUAL_OVERRIDE';
        const action = manual
            ? (day.is_active ? 'Zusage zurücknehmen' : 'Absage zurücknehmen')
            : (day.is_active ? 'Walking Bus absagen' : 'Walking Bus zusagen');
        document.getElementById('dayStatus').dataset.state = day.is_active ? 'active' : manual ? 'cancelled' : 'off';
        document.getElementById('statusText').textContent = statusText(day);
        document.getElementById('currentReason').textContent = day.reason || '';
        changeStatus.querySelector('span').textContent = action;
        changeStatus.querySelector('i').className = 'fas ' + (manual ? 'fa-rotate-left' :
            day.is_active ? 'fa-circle-xmark' : 'fa-circle-check');
        changeStatus.classList.toggle('danger-text', day.is_active && !manual);
        toggle.textContent = action;
        toggle.classList.toggle('danger', day.is_active);
        document.getElementById('reasonField').hidden = manual;
        document.getElementById('reasonLabel').textContent = day.is_active ? 'Grund für die Absage' : 'Grund für die Zusage';
        reasonInput.placeholder = day.is_active ? 'z. B. Sturmwarnung' : 'z. B. Schulfest';
        const hint = document.getElementById('restoreHint');
        hint.hidden = !manual;
        hint.textContent = day.original_reason
            ? `Danach gilt wieder der reguläre Fahrplan (${day.original_reason}).`
            : 'Danach gilt wieder der reguläre Fahrplan.';
        showPanel('note');
    }

    function openDay(cell, day) {
        selected = {cell, day};
        document.getElementById('modalTitle').textContent = dayFormat.format(new Date(day.date));
        reasonInput.value = '';
        noteInput.value = day.note || '';
        renderEditor(day);
        editor.show();
    }

    changeStatus.addEventListener('click', () => {
        showPanel('status');
        if (selected.day.reason_type === 'MANUAL_OVERRIDE') back.focus();
        else reasonInput.focus();
    });
    removeNote.addEventListener('click', () => {
        showPanel('delete');
        back.focus();
    });
    back.addEventListener('click', () => {
        const previous = toggle.hidden ? removeNote : changeStatus;
        showPanel('note');
        previous.focus();
    });
    for (const input of [noteInput, reasonInput]) input.addEventListener('input', updateInputs);

    modal.addEventListener('hide.bs.modal', event => {
        if (saving) event.preventDefault();
    });
    modal.addEventListener('hidden.bs.modal', () => selected.cell.focus({preventScroll: true}));

    async function saveDay(button) {
        if (saving || button.disabled) return;
        const {cell, day} = selected;
        const statusChange = button === toggle;
        const reason = day.reason_type === 'MANUAL_OVERRIDE' ? '' : reasonInput.value.trim();
        const note = button === deleteNote ? '' : noteInput.value.trim();
        const noteDraft = noteInput.value !== (day.note || '');
        saving = true;
        saveError.hidden = true;
        const spinner = document.createElement('span');
        spinner.className = 'spinner-border spinner-border-sm';
        button.prepend(spinner);
        button.setAttribute('aria-busy', 'true');
        const controls = modal.querySelectorAll('textarea:enabled, button:enabled');
        controls.forEach(control => control.disabled = true);
        try {
            const response = await fetchWithAuth(statusChange ? '/api/walking-bus-override' : '/api/daily-note', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(statusChange ? {date: day.date, reason} : {date: day.date, note})
            });
            if (!response.ok) throw new Error('HTTP ' + response.status);
            Object.assign(day, await response.json());
            updateDay(cell, day);
        } catch (err) {
            console.error('Kalenderänderung fehlgeschlagen', err);
            saveError.textContent = statusChange ? 'Der Fahrplan konnte nicht geändert werden.' :
                'Die Notiz konnte nicht gespeichert werden.';
            saveError.hidden = false;
            saveError.scrollIntoView({block: 'nearest'});
            return;
        } finally {
            saving = false;
            spinner.remove();
            button.removeAttribute('aria-busy');
            controls.forEach(control => control.disabled = false);
        }
        if (statusChange && !noteDraft) {
            editor.hide();
            return;
        }
        // Eine Änderung am Fahrplan speichert keinen offenen Notizentwurf.
        if (statusChange) reasonInput.value = '';
        else noteInput.value = day.note || '';
        renderEditor(day);
        saveResult.textContent = statusChange ? 'Fahrplan geändert. Deine Notiz ist noch nicht gespeichert.' :
            day.note ? 'Notiz gespeichert.' : 'Notiz gelöscht.';
        saveResult.scrollIntoView({block: 'nearest'});
    }

    for (const button of [toggle, saveNote, deleteNote]) {
        button.addEventListener('click', () => saveDay(button));
    }

    function createMonth(firstDay) {
        const month = document.createElement('div');
        month.className = 'month-container';
        const header = document.createElement('div');
        header.className = 'month-header';
        header.textContent = monthFormat.format(firstDay);
        const grid = document.createElement('div');
        grid.className = 'calendar-grid';
        month.append(header, grid);
        for (const label of ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So']) {
            const weekday = document.createElement('div');
            weekday.className = 'weekday-header';
            weekday.textContent = label;
            grid.append(weekday);
        }
        const offset = (firstDay.getUTCDay() + 6) % 7;
        for (let i = 0; i < offset; i++) grid.append(document.createElement('div'));
        return {month, grid};
    }

    function appendMonths(days, unknownHolidays) {
        const fragment = document.createDocumentFragment();
        let grid;
        for (const day of days) {
            if (day.date.endsWith('-01')) {
                const section = createMonth(new Date(day.date));
                if (unknownHolidays) {
                    const hint = document.createElement('div');
                    hint.className = 'small text-center p-2';
                    hint.textContent = 'Ferien und Feiertage sind für diesen Monat noch nicht verfügbar.';
                    section.month.insertBefore(hint, section.grid);
                }
                grid = section.grid;
                fragment.append(section.month);
            }
            const cell = document.createElement('button');
            cell.type = 'button';
            cell.className = 'calendar-day';
            cell.dataset.date = day.date;
            cell.classList.toggle('today', day.date === today);
            cell.innerHTML = '<span class="day-number"></span><span class="day-reason"></span><span class="day-note"></span>';
            cell.firstElementChild.textContent = Number(day.date.slice(-2));
            updateDay(cell, day);
            cell.disabled = day.date < today;
            if (!cell.disabled) cell.addEventListener('click', () => openDay(cell, day));
            grid.append(cell);
        }
        container.append(fragment);
    }

    async function loadCalendar() {
        if (fetching) return;
        fetching = true;
        const initial = loadedMonths === 0;
        const count = initial ? 12 : 1;
        const offset = firstMonth - 1 + loadedMonths;
        const year = firstYear + Math.floor(offset / 12);
        const month = offset % 12;
        loading.hidden = !initial;
        error.hidden = true;
        more.disabled = true;
        spinner.hidden = initial;
        try {
            const response = await fetchWithAuth(`/api/calendar/months/${year}/${month}/${count}`, {cache: 'no-store'});
            if (!response.ok) throw new Error('HTTP ' + response.status);
            const days = await response.json();
            if (!days.length) throw new Error('Keine Kalendertage erhalten');
            appendMonths(days, response.headers.get('X-Holiday-Coverage') === 'unknown');
            loadedMonths += count;
            more.hidden = false;
        } catch (err) {
            console.error('Kalender konnte nicht geladen werden', err);
            error.hidden = false;
            more.hidden = true;
        } finally {
            fetching = false;
            loading.hidden = true;
            spinner.hidden = true;
            more.disabled = false;
        }
    }

    more.addEventListener('click', loadCalendar);
    document.getElementById('retryCalendar').addEventListener('click', loadCalendar);
    loadCalendar().finally(globalThis.revealMenuPage);
});
