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
    const openDay = createDayEditor(updateDay);

    function reasonText(day) {
        return day.original_reason ? `${day.original_reason} → ${day.reason}` : day.reason;
    }

    function updateDay(cell, day) {
        cell.classList.toggle('day-active', day.is_active);
        cell.classList.toggle('day-inactive', !day.is_active);
        cell.classList.toggle('manual-override', day.reason_type === 'MANUAL_OVERRIDE');
        cell.querySelector('.day-reason').textContent = day.reason_type === 'WEEKEND' ? 'WE' : day.reason;
        cell.title = reasonText(day);
        const note = cell.querySelector('.day-note');
        note.hidden = !day.note;
        note.textContent = day.note || '';
        cell.setAttribute('aria-label', [dayFormat.format(new Date(day.date)), busStatusText(day),
            day.reason, day.note].filter(Boolean).join(', '));
    }

    function createMonth(firstDay) {
        const month = document.createElement('div');
        month.className = 'month-container';
        const header = document.createElement('div');
        header.className = 'month-header';
        const icon = document.createElement('i');
        icon.className = 'bi bi-calendar3';
        icon.setAttribute('aria-hidden', 'true');
        header.append(icon, monthFormat.format(firstDay));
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

    function appendMonths(days) {
        const fragment = document.createDocumentFragment();
        let grid;
        for (const day of days) {
            if (day.date.endsWith('-01')) {
                const section = createMonth(new Date(day.date));
                if (day.holidayWarning) {
                    const hint = document.createElement('div');
                    hint.className = 'holiday-warning';
                    hint.textContent = day.holidayWarning;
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
            appendMonths(days);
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
