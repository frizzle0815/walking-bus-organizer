document.addEventListener('DOMContentLoaded', function() {
    let companions = [];
    let selectedDate = null;
    let addCompanionModal;
    let minCompanions = 2;

    const companionsContainer = document.getElementById('companionsContainer');
    const addCompanionBtn = document.getElementById('addCompanionBtn');
    const scheduleContainer = document.getElementById('scheduleContainer');
    const companionTemplate = document.querySelector('.companion-template');

    // Initialize Bootstrap modal
    addCompanionModal = new bootstrap.Modal(document.getElementById('addCompanionModal'));

    const weekdays = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'];
    const labels = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];
    const monthFormat = new Intl.DateTimeFormat('de-DE', {month: 'long', year: 'numeric', timeZone: 'UTC'});
    const nameOrder = new Intl.Collator('de', {sensitivity: 'base', numeric: true});
    const moreButton = document.getElementById('loadMoreWeeks');
    const scheduleError = document.getElementById('scheduleError');
    const minSelect = document.getElementById('minCompanions');
    let activeWeekdays = [];
    let rosterDays = [];
    let nextStart;
    let today;
    let loading = false;
    let refreshRequested = false;

    loadScheduleOverview();
    moreButton.addEventListener('click', () => loadScheduleOverview(true));
    addCompanionBtn.addEventListener('click', createNewCompanion);
    document.getElementById('confirmAddCompanion').addEventListener('click', addCompanionToDate);
    minSelect.addEventListener('change', updateMinCompanions);

    async function loadScheduleOverview(append = false) {
        if (loading) {
            if (!append) refreshRequested = true;
            return;
        }
        loading = true;
        moreButton.disabled = true;
        moreButton.querySelector('.spinner-border').hidden = false;
        scheduleError.hidden = true;
        try {
            // Keep the entire visible range after edits. Each extra click fetches only seven days.
            let remaining = append ? 1 : (rosterDays.length / 7 || 4);
            let start = append ? nextStart : rosterDays[0]?.date;
            const days = [];
            let firstPage;
            while (remaining > 0) {
                const weeks = Math.min(remaining, 12);
                const params = new URLSearchParams({weeks});
                if (start) params.set('start', start);
                const response = await fetchWithAuth('/api/companions/roster?' + params, {cache: 'no-store'});
                if (!response?.ok) throw new Error('Dienstplan nicht verfügbar');
                const page = await response.json();
                firstPage ??= page;
                days.push(...page.days);
                start = page.nextStart;
                remaining -= weeks;
            }
            const initial = !rosterDays.length;
            if (initial) {
                companions = firstPage.companions;
                activeWeekdays = firstPage.activeWeekdays;
                minCompanions = firstPage.minCompanions;
                minSelect.value = minCompanions;
            }
            const previousLength = rosterDays.length;
            rosterDays = append ? rosterDays.concat(days) : days;
            nextStart = start;
            today = firstPage.today;
            renderScheduleOverview(append ? previousLength : 0);
            document.getElementById('weekCount').textContent = rosterDays.length / 7;
            if (initial) {
                renderCompanions();
                minSelect.disabled = addCompanionBtn.disabled = moreButton.hidden = false;
            }
        } catch (error) {
            console.error('Dienstplan konnte nicht geladen werden', error);
            if (!rosterDays.length) scheduleContainer.replaceChildren();
            scheduleError.hidden = false;
            document.getElementById('retrySchedule').onclick = () => loadScheduleOverview(append);
        } finally {
            loading = false;
            moreButton.disabled = false;
            moreButton.querySelector('.spinner-border').hidden = true;
            if (refreshRequested) {
                refreshRequested = false;
                loadScheduleOverview();
            }
        }
    }

    function renderScheduleOverview(from = 0) {
        // The API always returns complete Monday–Sunday weeks, even across DST changes.
        const columns = weekdays.map((_, i) => i).filter(i =>
            activeWeekdays.includes(weekdays[i]) || rosterDays.some((day, index) => index % 7 === i && day.isActive));
        if (!columns.length) {
            scheduleContainer.innerHTML = '<div class="alert alert-info">Keine Fahrten im angezeigten Zeitraum.</div>';
            return;
        }
        let grid = scheduleContainer.querySelector('.schedule-grid');
        // An exceptional service day can introduce a new column for all weeks.
        if (!from || !grid || grid.dataset.columns !== columns.join(',')) {
            from = 0;
            grid = document.createElement('div');
            grid.className = 'schedule-grid';
            grid.dataset.columns = columns.join(',');
            grid.style.setProperty('--active-days', columns.length);
            grid.innerHTML = '<div class="schedule-header">' + columns.map(i =>
                `<div class="day-header-cell">${labels[i]}</div>`).join('') + '</div>';
            scheduleContainer.replaceChildren(grid);
        }
        const rows = document.createDocumentFragment();
        for (let i = from; i < rosterDays.length; i += 7) {
            const monday = rosterDays[i].date;
            if (i === 0 || monday.slice(0, 7) !== rosterDays[i - 7].date.slice(0, 7)) {
                const header = document.createElement('div');
                header.className = 'month-header';
                header.innerHTML = `<div class="month-name">${monthFormat.format(new Date(monday))}</div>`;
                rows.append(header);
            }
            const row = document.createElement('div');
            row.className = 'schedule-week-row';
            for (const column of columns) row.append(createDayCell(rosterDays[i + column]));
            rows.append(row);
        }
        grid.append(rows);
    }

    function createDayCell(day) {
        const cell = document.createElement('div');
        cell.className = 'day-cell';
        cell.dataset.date = day.date;
        const past = day.date < today;
        cell.classList.toggle('cancelled', !day.isActive);
        cell.classList.toggle('current-day', day.date === today);
        const number = document.createElement('div');
        number.className = 'day-number';
        number.classList.toggle('day-inactive', past || !day.isActive);
        number.classList.toggle('manual-override', day.reasonType === 'MANUAL_OVERRIDE');
        number.textContent = Number(day.date.slice(-2));
        cell.append(number);
        if (!day.isActive) {
            const message = document.createElement('div');
            message.className = 'day-status';
            const reason = day.reasonInfo?.reason;
            message.textContent = reason?.short_reason || reason?.full_reason || reason || 'Kein Walking Bus';
            cell.append(message);
            return cell;
        }

        const list = document.createElement('div');
        list.className = 'day-companions';
        for (const companion of day.companions) {
            const badge = document.createElement('span');
            badge.className = 'companion-badge';
            badge.classList.toggle('substitute', companion.is_substitute);
            badge.classList.toggle('manual', companion.is_manual);
            badge.title = [companion.is_substitute && 'Springer', companion.is_manual && 'Manuell hinzugefügt']
                .filter(Boolean).join(' · ');
            const name = document.createElement('span');
            name.className = 'companion-name';
            name.textContent = companion.name;
            badge.append(name);
            if (!past) {
                const remove = document.createElement('button');
                remove.type = 'button';
                remove.className = 'remove-btn';
                remove.title = 'Entfernen';
                remove.textContent = '×';
                remove.onclick = () => removeCompanionFromDate(companion.id, day.date);
                badge.append(remove);
            }
            list.append(badge);
        }
        cell.append(list);
        if (past) return cell;

        const count = day.companions.length;
        const missing = Math.max(0, minCompanions - count);
        for (let i = 0; i <= missing; i++) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'add-companion-btn';
            button.classList.toggle('warning', i < missing);
            button.title = i < missing ? `Begleiter fehlt (${count + i + 1}/${minCompanions})` : 'Begleiter hinzufügen';
            button.innerHTML = '<i class="fas fa-plus"></i>';
            button.onclick = () => showAddCompanionModal(day.date, day.companions);
            list.append(button);
        }
        return cell;
    }

    function sortCompanions() {
        companions.sort((a, b) => nameOrder.compare(a.name.trim(), b.name.trim()) || a.id - b.id);
    }

    function renderCompanions() {
        sortCompanions();
        companionsContainer.replaceChildren(...companions.map(createCompanionCard));
    }

    function placeCompanionCard(companion, card) {
        sortCompanions();
        const next = companions[companions.indexOf(companion) + 1];
        const before = next ? companionsContainer.querySelector(`[data-companion-id="${next.id}"]`).parentElement : null;
        companionsContainer.insertBefore(card, before);
    }

    function createCompanionCard(companion) {
        const newCompanion = companionTemplate.cloneNode(true);
        newCompanion.classList.remove('d-none', 'companion-template');

        const companionCard = newCompanion.querySelector('.companion-card');
        companionCard.dataset.companionId = companion.id;

        // Set companion name
        const nameInput = newCompanion.querySelector('.companion-name');
        nameInput.value = companion.name;
        nameInput.addEventListener('change', () => updateCompanion(companion.id, { name: nameInput.value }));

        // Set substitute checkbox
        const substituteCheck = newCompanion.querySelector('.is-substitute');
        substituteCheck.id = `substitute-${companion.id}`;
        substituteCheck.checked = companion.is_substitute;
        substituteCheck.addEventListener('change', async () => {
            // If switching to substitute, clear all custom schedules and weekly settings
            if (substituteCheck.checked) {
                const hasCustomSchedules = await hasCompanionCustomSchedules(companion.id);
                const hasWeeklySchedule = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
                    .some(day => companion[day] === true);

                if (hasCustomSchedules || hasWeeklySchedule) {
                    if (!confirm('Springer werden nur manuell eingeteilt. Alle bestehenden Zeitpläne (wöchentlich und individuell) werden gelöscht. Fortfahren?')) {
                        substituteCheck.checked = false;
                        return;
                    }

                    // Clear custom schedules
                    if (hasCustomSchedules) {
                        await deleteAllCustomSchedulesForCompanion(companion.id);
                    }

                    // Clear weekly schedule
                    if (hasWeeklySchedule) {
                        const updateData = {
                            monday: false, tuesday: false, wednesday: false, thursday: false,
                            friday: false, saturday: false, sunday: false
                        };
                        await updateCompanion(companion.id, updateData);
                    }
                }
            }

            await updateCompanion(companion.id, { is_substitute: substituteCheck.checked });

            // Hide/show day checkboxes based on substitute status
            toggleDaysVisibility(newCompanion, substituteCheck.checked);

            // Update checkbox disabled state when substitute status changes
            updateDaysCheckboxes(newCompanion, companion.id, substituteCheck.checked);

            // Reload companion display to show/hide custom schedules
            await loadCompanionCustomSchedules(companion.id, newCompanion);

        });

        // Update label for attribute
        const substituteLabel = newCompanion.querySelector('label[for="substitute-{id}"]');
        if (substituteLabel) {
            substituteLabel.setAttribute('for', `substitute-${companion.id}`);
        }

        // Set weekday checkboxes
        const days = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'];
        days.forEach(day => {
            const checkbox = newCompanion.querySelector(`.${day}`);
            // Find label by the template pattern and fix it
            const label = newCompanion.querySelector(`label[for*="companion-{id}"]`) ||
                         newCompanion.querySelector(`label[for="${day.substring(0,3)}-companion-{id}"]`);

            if (checkbox) {
                const correctId = `${day.substring(0,3)}-companion-${companion.id}`;
                checkbox.id = correctId;

                if (label) {
                    label.setAttribute('for', correctId);
                }

                checkbox.checked = companion[day];

                checkbox.addEventListener('change', async () => {
                    const checked = checkbox.checked;
                    checkbox.disabled = true;
                    try {
                        if (checked) {
                            const schedules = await loadCompanionCustomSchedules(companion.id, newCompanion);
                            if (schedules.length) {
                                checkbox.checked = false;
                                alert('Dieser Begleiter hat individuelle Zeitpläne. Bitte wechseln Sie zuerst zu wöchentlichem Zeitplan.');
                                return;
                            }
                        }
                        await updateCompanion(companion.id, { [day]: checked });
                    } catch (error) {
                        console.error('Error checking custom schedules:', error);
                    } finally {
                        checkbox.checked = companion[day];
                        checkbox.disabled = companion.is_substitute;
                    }
                });
            }
        });

        // Update checkbox states after setting them up
        updateDaysCheckboxes(newCompanion, companion.id, companion.is_substitute);

        // Initially hide/show days based on substitute status
        toggleDaysVisibility(newCompanion, companion.is_substitute);

        // Delete button
        const deleteBtn = newCompanion.querySelector('.delete-companion');
        deleteBtn.addEventListener('click', () => deleteCompanion(companion.id, newCompanion));

        // Custom schedule button
        const customScheduleBtn = newCompanion.querySelector('.custom-schedule-btn');
        customScheduleBtn.addEventListener('click', () => openCustomScheduleModal(companion.id));

        // Switch to weekly button
        const switchToWeeklyBtn = newCompanion.querySelector('.switch-to-weekly-btn');
        switchToWeeklyBtn.addEventListener('click', () => switchToWeeklySchedule(companion.id, newCompanion));

        renderCustomSchedules(companion, newCompanion);

        return newCompanion;
    }

    function toggleDaysVisibility(companionElement, isSubstitute) {
        const daysContainer = companionElement.querySelector('.days-container');
        if (isSubstitute) {
            daysContainer.style.display = 'none';
        } else {
            daysContainer.style.display = 'flex';
        }
    }

    function updateDaysCheckboxes(companionElement, companionId, isSubstitute) {
        const days = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'];
        days.forEach(day => {
            const checkbox = companionElement.querySelector(`.${day}`);

            if (checkbox) {
                const correctId = `${day.substring(0,3)}-companion-${companionId}`;
                const label = companionElement.querySelector(`label[for="${correctId}"]`);
                const checkboxContainer = checkbox.closest('.form-check');

                const isScheduleActive = activeWeekdays.includes(day);

                if (!isScheduleActive) {
                    // Hide checkbox and label completely if schedule is not active
                    if (checkboxContainer) {
                        checkboxContainer.style.display = 'none';
                    }
                } else {
                    // Show checkbox if schedule is active
                    if (checkboxContainer) {
                        checkboxContainer.style.display = '';
                    }

                    // Only disable if it's a substitute
                    checkbox.disabled = isSubstitute;

                    // Update label styling based on substitute status if label exists
                    if (label) {
                        if (isSubstitute) {
                            label.classList.add('text-muted');
                        } else {
                            label.classList.remove('text-muted');
                        }
                    }
                }
            }
        });
    }

    async function createNewCompanion() {
        try {
            const response = await fetchWithAuth('/api/companions', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ name: 'Neuer Begleiter' })
            });

            if (!response.ok) throw new Error('Begleiter konnte nicht angelegt werden');
            const newCompanion = await response.json();
            companions.push(newCompanion);
            const card = createCompanionCard(newCompanion);
            placeCompanionCard(newCompanion, card);
            card.querySelector('.companion-name').focus();
        } catch (error) {
            console.error('Failed to create companion:', error);
        }
    }

    async function updateCompanion(companionId, data) {
        try {
            const response = await fetchWithAuth(`/api/companions/${companionId}`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(data)
            });

            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }

            // Update local data
            const companion = companions.find(c => c.id === companionId);
            if (companion) {
                Object.assign(companion, data);
                if ('name' in data) {
                    const card = companionsContainer.querySelector(`[data-companion-id="${companionId}"]`);
                    placeCompanionCard(companion, card.parentElement);
                }
            }

            // Refresh schedule overview to reflect changes
            loadScheduleOverview();

        } catch (error) {
            console.error('Failed to update companion:', error);
        }
    }

    async function deleteCompanion(companionId, element) {
        if (!confirm('Begleiter wirklich löschen?')) {
            return;
        }

        try {
            await fetchWithAuth(`/api/companions/${companionId}`, {
                method: 'DELETE'
            });

            element.remove();
            companions = companions.filter(c => c.id !== companionId);

            // Refresh schedule overview
            loadScheduleOverview();

        } catch (error) {
            console.error('Failed to delete companion:', error);
        }
    }

    // Global functions for onclick handlers
    window.showAddCompanionModal = function(date, currentCompanions) {
        selectedDate = date;

        // IDs der schon eingeteilten Begleiter
        const assignedIds = currentCompanions ? currentCompanions.map(c => c.id) : [];

        // Dropdown leeren
        const companionSelect = document.getElementById('companionSelect');
        companionSelect.innerHTML = '<option value="">Begleiter auswählen...</option>';

        // Nur freie Begleiter anzeigen
        companions
            .filter(companion => !assignedIds.includes(companion.id))
            .forEach(companion => {
                const option = document.createElement('option');
                option.value = companion.id;
                option.textContent = companion.name + (companion.is_substitute ? ' (Springer)' : '');
                companionSelect.appendChild(option);
            });

        addCompanionModal.show();
    };

    window.removeCompanionFromDate = async function(companionId, date) {
        const companion = companions.find(c => c.id === parseInt(companionId));
        const companionName = companion ? companion.name : 'Unbekannter Begleiter';
        const dateObj = new Date(date);
        const formattedDate = dateObj.toLocaleDateString('de-DE');
        const weekdayNames = ['Sonntag', 'Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag'];
        const weekday = weekdayNames[dateObj.getDay()];

        if (!confirm(`Möchten Sie ${companionName} wirklich vom ${weekday}, ${formattedDate} entfernen?`)) {
            return;
        }

        try {
            await fetchWithAuth('/api/companions/schedule', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    companion_id: companionId,
                    date: date,
                    action: 'remove'
                })
            });

            loadScheduleOverview();

        } catch (error) {
            console.error('Failed to remove companion from date:', error);
        }
    };

    async function addCompanionToDate() {
        const companionSelect = document.getElementById('companionSelect');
        const companionId = companionSelect.value;

        if (!companionId || !selectedDate) {
            return;
        }

        try {
            await fetchWithAuth('/api/companions/schedule', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    companion_id: parseInt(companionId),
                    date: selectedDate,
                    action: 'add'
                })
            });

            addCompanionModal.hide();
            loadScheduleOverview();

        } catch (error) {
            console.error('Failed to add companion to date:', error);
        }
    }

    async function updateMinCompanions() {
        const newMinCompanions = parseInt(document.getElementById('minCompanions').value);
        try {
            await fetchWithAuth('/api/walking-bus-settings', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ min_companions: newMinCompanions })
            });

            minCompanions = newMinCompanions;
            renderScheduleOverview();

        } catch (error) {
            console.error('Failed to update min companions:', error);
        }
    }

    // ========================================
    // CUSTOM SCHEDULE FUNCTIONALITY
    // ========================================

    let currentCompanionId = null;
    let customScheduleModal = null;

    async function openCustomScheduleModal(companionId) {
        currentCompanionId = companionId;
        const companion = companions.find(c => c.id === companionId);

        if (!companion) {
            console.error('Companion not found:', companionId);
            return;
        }

        // Check if companion already has weekly schedule (any day checked)
        const hasWeeklySchedule = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
            .some(day => companion[day] === true);

        if (hasWeeklySchedule && !confirm('Dieser Begleiter hat bereits einen wöchentlichen Zeitplan. Möchten Sie zu individuellen Zeitplänen wechseln? Der wöchentliche Zeitplan wird gelöscht.')) {
            return;
        }

        // If switching from weekly to custom, clear weekly schedule
        if (hasWeeklySchedule) {
            const updateData = {
                monday: false, tuesday: false, wednesday: false, thursday: false,
                friday: false, saturday: false, sunday: false
            };
            await updateCompanion(companionId, updateData);
        }

        // Set modal title with companion name
        document.querySelector('#customScheduleModal .modal-title').textContent =
            `Individueller Zeitplan - ${companion.name}`;

        // Set default start date to today
        const today = new Date().toISOString().split('T')[0];
        document.getElementById('scheduleStartDate').value = today;

        // Load existing custom schedules
        await loadExistingCustomSchedules(companionId);

        // Show modal
        if (!customScheduleModal) {
            customScheduleModal = new bootstrap.Modal(document.getElementById('customScheduleModal'));
        }
        customScheduleModal.show();
    }

    async function loadExistingCustomSchedules(companionId) {
        try {
            const card = companionsContainer.querySelector(`[data-companion-id="${companionId}"]`);
            const schedules = await loadCompanionCustomSchedules(companionId, card);
            const schedulesList = document.getElementById('schedulesList');

            if (schedules.length === 0) {
                schedulesList.innerHTML = '<p class="text-muted small">Keine individuellen Zeitpläne vorhanden.</p>';
                return;
            }

            const weekdayNames = ['Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag', 'Sonntag'];

            let html = '';
            schedules.forEach(schedule => {
                const startDate = new Date(schedule.start_date).toLocaleDateString('de-DE');
                const endDate = schedule.end_date ?
                    new Date(schedule.end_date).toLocaleDateString('de-DE') : 'unbegrenzt';

                const patternDesc = `alle ${schedule.interval_weeks} Wochen`;

                html += `
                    <div class="card mb-2">
                        <div class="card-body py-2">
                            <div class="d-flex justify-content-between align-items-center">
                                <div>
                                    <strong>${weekdayNames[schedule.weekday]}</strong> - ${patternDesc}
                                    <br>
                                    <small class="text-muted">
                                        ${startDate} bis ${endDate}
                                    </small>
                                </div>
                                <button class="btn btn-outline-danger btn-sm"
                                        onclick="deleteCustomSchedule(${schedule.id})">
                                    <i class="fas fa-trash"></i>
                                </button>
                            </div>
                        </div>
                    </div>
                `;
            });

            schedulesList.innerHTML = html;
        } catch (error) {
            console.error('Failed to load custom schedules:', error);
            document.getElementById('schedulesList').innerHTML =
                '<p class="text-danger small">Fehler beim Laden der Zeitpläne.</p>';
        }
    }

    // Form field change handlers for preview
    ['scheduleWeekday', 'scheduleStartDate', 'scheduleEndDate', 'scheduleInterval'].forEach(id => {
        document.getElementById(id).addEventListener('change', updatePreview);
        if (id === 'scheduleInterval') {
            document.getElementById(id).addEventListener('input', updatePreview);
        }
    });

    function updatePreview() {
        const weekday = parseInt(document.getElementById('scheduleWeekday').value);
        const startDate = document.getElementById('scheduleStartDate').value;
        const endDate = document.getElementById('scheduleEndDate').value;
        const interval = parseInt(document.getElementById('scheduleInterval').value) || 1;

        if (isNaN(weekday) || !startDate || interval < 1) {
            document.getElementById('schedulePreview').style.display = 'none';
            return;
        }

        const weekdayNames = ['Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag', 'Sonntag'];
        const start = new Date(startDate);
        const end = endDate ? new Date(endDate) : null;

        // Find next occurrences
        const dates = [];
        let currentDate = new Date(start);

        // Adjust to first occurrence
        const targetWeekday = weekday;
        const currentWeekday = currentDate.getDay() === 0 ? 6 : currentDate.getDay() - 1; // Convert Sunday=0 to Sunday=6

        let daysUntilTarget = targetWeekday - currentWeekday;
        if (daysUntilTarget < 0) {
            daysUntilTarget += 7;
        }
        currentDate.setDate(currentDate.getDate() + daysUntilTarget);

        // Generate next 10 dates
        for (let i = 0; i < 10 && (!end || currentDate <= end); i++) {
            dates.push(new Date(currentDate));

            // Use the custom interval (minimum 1 week)
            currentDate.setDate(currentDate.getDate() + (interval * 7));
        }

        if (dates.length > 0) {
            const dateStrings = dates.map(date => date.toLocaleDateString('de-DE')).join(', ');
            document.getElementById('previewDates').textContent = dateStrings;
            document.getElementById('schedulePreview').style.display = 'block';
        } else {
            document.getElementById('schedulePreview').style.display = 'none';
        }
    }

    // This will be overridden later for companion card refresh

    // Delete custom schedule
    window.deleteCustomSchedule = async function(scheduleId) {
        if (!currentCompanionId || !confirm('Individuellen Zeitplan wirklich löschen?')) {
            return;
        }

        try {
            await fetchWithAuth(`/api/companions/${currentCompanionId}/custom-schedules/${scheduleId}`, {
                method: 'DELETE'
            });

            // Reload existing schedules
            await loadExistingCustomSchedules(currentCompanionId);

            // Refresh schedule overview
            loadScheduleOverview();
        } catch (error) {
            console.error('Failed to delete custom schedule:', error);
            alert('Fehler beim Löschen des Zeitplans.');
        }
    };

    // ========================================
    // HELPER FUNCTIONS FOR SUBSTITUTE HANDLING
    // ========================================

    async function hasCompanionCustomSchedules(companionId) {
        try {
            const response = await fetchWithAuth(`/api/companions/${companionId}/custom-schedules`);
            const schedules = await response.json();
            return schedules.length > 0;
        } catch (error) {
            console.error('Error checking custom schedules:', error);
            return false;
        }
    }

    async function deleteAllCustomSchedulesForCompanion(companionId) {
        try {
            const response = await fetchWithAuth(`/api/companions/${companionId}/custom-schedules`);
            const schedules = await response.json();

            // Delete all custom schedules
            for (const schedule of schedules) {
                await fetchWithAuth(`/api/companions/${companionId}/custom-schedules/${schedule.id}`, {
                    method: 'DELETE'
                });
            }
        } catch (error) {
            console.error('Error deleting custom schedules:', error);
            throw error;
        }
    }

    // ========================================
    // SCHEDULE MODE SWITCHING
    // ========================================

    async function loadCompanionCustomSchedules(companionId, companionElement) {
        const response = await fetchWithAuth(`/api/companions/${companionId}/custom-schedules`);
        if (!response.ok) throw new Error('Zeitpläne konnten nicht geladen werden');
        const schedules = await response.json();
        const companion = companions.find(c => c.id === companionId);
        if (!companion) return;
        companion.customSchedules = schedules;
        renderCustomSchedules(companion, companionElement);
        return schedules;
    }

    function renderCustomSchedules(companion, element) {
        const schedules = companion.customSchedules || [];
        const custom = schedules.length > 0;
        const list = element.querySelector('.custom-schedules-list');
        element.querySelector('.custom-schedules-display').style.display = custom ? 'block' : 'none';
        element.querySelector('.switch-to-weekly-btn').style.display = custom ? 'inline-block' : 'none';
        toggleDaysVisibility(element, companion.is_substitute || custom);
        displayCustomSchedules(schedules, list);
    }

    function displayCustomSchedules(schedules, container) {
        const weekdayNames = ['Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag', 'Sonntag'];

        let html = '';
        schedules.forEach(schedule => {
            const patternDesc = `alle ${schedule.interval_weeks} Wochen`;

            html += `
                <div class="custom-schedule-item mb-2 p-2 bg-light rounded">
                    <div class="d-flex justify-content-between align-items-center">
                        <div>
                            <strong>${weekdayNames[schedule.weekday]}</strong> - ${patternDesc}
                        </div>
                        <button class="btn btn-outline-danger btn-sm"
                                onclick="deleteCustomScheduleFromCard(this, ${schedule.id})"
                                title="Löschen">
                            <i class="fas fa-trash"></i>
                        </button>
                    </div>
                </div>
            `;
        });

        container.innerHTML = html;
    }

    async function switchToWeeklySchedule(companionId, companionElement) {
        if (!confirm('Wirklich zu wöchentlichem Zeitplan wechseln? Alle individuellen Zeitpläne werden gelöscht.')) {
            return;
        }

        try {
            // Get all custom schedules for this companion
            const response = await fetchWithAuth(`/api/companions/${companionId}/custom-schedules`);
            const schedules = await response.json();

            // Delete all custom schedules
            for (const schedule of schedules) {
                await fetchWithAuth(`/api/companions/${companionId}/custom-schedules/${schedule.id}`, {
                    method: 'DELETE'
                });
            }

            // Reload the companion display
            await loadCompanionCustomSchedules(companionId, companionElement);

            // Refresh schedule overview
            loadScheduleOverview();

        } catch (error) {
            console.error('Failed to switch to weekly schedule:', error);
            alert('Fehler beim Wechseln zu wöchentlichem Zeitplan.');
        }
    }

    // Delete custom schedule from companion card
    window.deleteCustomScheduleFromCard = async function(button, scheduleId) {
        if (!confirm('Individuellen Zeitplan wirklich löschen?')) {
            return;
        }

        try {
            const companionElement = button.closest('.companion-card');
            const companionId = Number(companionElement.dataset.companionId);
            await fetchWithAuth(`/api/companions/${companionId}/custom-schedules/${scheduleId}`, {
                method: 'DELETE'
            });

            // Reload the companion display
            await loadCompanionCustomSchedules(companionId, companionElement);

            // Refresh schedule overview
            loadScheduleOverview();

        } catch (error) {
            console.error('Failed to delete custom schedule:', error);
            alert('Fehler beim Löschen des Zeitplans.');
        }
    };

    // Set up save custom schedule handler

    document.getElementById('saveCustomSchedule').addEventListener('click', async function() {
        if (!currentCompanionId) {
            return;
        }

        const formData = {
            pattern_type: 'custom', // Always custom for multi-weekly schedules
            weekday: parseInt(document.getElementById('scheduleWeekday').value),
            start_date: document.getElementById('scheduleStartDate').value,
            end_date: document.getElementById('scheduleEndDate').value || null,
            interval_weeks: parseInt(document.getElementById('scheduleInterval').value) || 2
        };

        // Validate required fields
        if (isNaN(formData.weekday) || !formData.start_date) {
            alert('Bitte füllen Sie alle Pflichtfelder aus.');
            return;
        }

        try {
            const response = await fetchWithAuth(`/api/companions/${currentCompanionId}/custom-schedules`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(formData)
            });

            if (!response.ok) {
                const error = await response.json();
                throw new Error(error.error || 'Fehler beim Speichern');
            }

            // Reset form
            document.getElementById('customScheduleForm').reset();
            document.getElementById('schedulePreview').style.display = 'none';

            // Reload existing schedules in modal
            await loadExistingCustomSchedules(currentCompanionId);

            // Refresh schedule overview
            loadScheduleOverview();

            alert('Individueller Zeitplan wurde erfolgreich gespeichert.');
        } catch (error) {
            console.error('Failed to save custom schedule:', error);
            alert('Fehler beim Speichern: ' + error.message);
        }
    });
});
