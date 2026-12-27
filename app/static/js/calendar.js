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
    const modal = document.getElementById('reasonModal');
    const editor = new bootstrap.Modal(modal);
    const reasonInput = document.getElementById('reasonInput');
    const noteInput = document.getElementById('noteInput');
    const toggle = document.getElementById('toggleWalkingBus');
    const saveNote = document.getElementById('saveNote');
    const deleteNote = document.getElementById('deleteNote');
    const saveError = document.getElementById('saveError');
    let selected;
    let saving = false;

    function reasonText(day) {
        return day.original_reason ? `${day.original_reason} → ${day.reason}` : day.reason;
    }

    function updateDay(cell, day) {
        cell.classList.toggle('day-active', day.is_active);
        cell.classList.toggle('day-inactive', !day.is_active);
        cell.classList.toggle('manual-override', day.reason_type === 'MANUAL_OVERRIDE');
        // Keep the new reason visible even when the previous label is long.
        cell.querySelector('.day-reason').textContent = day.reason;
        cell.title = reasonText(day);
        const note = cell.querySelector('.day-note');
        note.hidden = !day.note;
        note.textContent = day.note || '';
    }

    function openDay(cell, day) {
        selected = {cell, day};
        saveError.hidden = true;
        document.getElementById('currentReason').textContent = reasonText(day);
        reasonInput.hidden = day.reason_type === 'MANUAL_OVERRIDE';
        reasonInput.value = '';
        reasonInput.classList.remove('is-invalid');
        toggle.textContent = day.is_active ? 'Walking Bus absagen' : 'Walking Bus findet doch statt';
        noteInput.value = day.note || '';
        deleteNote.hidden = !day.note;
        editor.show();
    }

    modal.addEventListener('shown.bs.modal', () => (reasonInput.hidden ? toggle : reasonInput).focus());
    modal.addEventListener('hide.bs.modal', event => {
        if (saving) event.preventDefault();
    });
    modal.addEventListener('hidden.bs.modal', () => selected.cell.focus({preventScroll: true}));

    async function saveDay(button) {
        if (saving) return;
        const {cell, day} = selected;
        const changeStatus = button === toggle;
        const reason = reasonInput.value.trim();
        if (changeStatus && !reasonInput.hidden && !reason) {
            reasonInput.classList.add('is-invalid');
            reasonInput.focus();
            return;
        }
        const note = button === deleteNote ? '' : noteInput.value.trim();
        saving = true;
        saveError.hidden = true;
        const spinner = document.createElement('span');
        spinner.className = 'spinner-border spinner-border-sm me-1';
        button.prepend(spinner);
        const controls = modal.querySelectorAll('input, button');
        controls.forEach(control => control.disabled = true);
        try {
            const response = await fetchWithAuth(changeStatus ? '/api/walking-bus-override' : '/api/daily-note', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(changeStatus ? {date: day.date, reason} : {date: day.date, note})
            });
            if (!response.ok) throw new Error('HTTP ' + response.status);
            Object.assign(day, await response.json());
            updateDay(cell, day);
            noteInput.value = day.note || '';
            deleteNote.hidden = !day.note;
        } catch (err) {
            console.error('Kalenderänderung fehlgeschlagen', err);
            saveError.textContent = changeStatus ? 'Fehler beim Ändern des Status.' : 'Fehler beim Speichern der Anmerkung.';
            saveError.hidden = false;
            return;
        } finally {
            saving = false;
            spinner.remove();
            controls.forEach(control => control.disabled = false);
        }
        if (changeStatus) editor.hide();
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
    loadCalendar();
});
