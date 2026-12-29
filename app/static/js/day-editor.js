function busStatusText(day) {
    if (day.is_active) return 'Walking Bus findet statt';
    return day.reason_type === 'MANUAL_OVERRIDE' ? 'Walking Bus abgesagt' : 'Kein Walking Bus';
}

// Gemeinsame Bearbeitung für Kalender und Dienstplan.
function createDayEditor(updateDay) {
    const dayFormat = new Intl.DateTimeFormat('de-DE', {dateStyle: 'full', timeZone: 'UTC'});
    const modal = document.getElementById('reasonModal');
    const editor = new bootstrap.Modal(modal);
    const reasonInput = document.getElementById('reasonInput');
    const noteInput = document.getElementById('noteInput');
    const dutyTab = document.getElementById('dutyTab');
    const statusTab = document.getElementById('statusTab');
    const noteTab = document.getElementById('noteTab');
    const toggle = document.getElementById('toggleWalkingBus');
    const saveNote = document.getElementById('saveNote');
    const deleteNote = document.getElementById('deleteNote');
    const removeNote = document.getElementById('removeNote');
    const back = document.getElementById('backToNote');
    const saveError = document.getElementById('saveError');
    const saveResult = document.getElementById('saveResult');
    let selected;
    let saving = false;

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
        const isDuty = panel === 'duty';
        if (dutyTab) {
            dutyTab.setAttribute('aria-pressed', String(isDuty));
            document.getElementById('dutyBody').hidden = !isDuty;
            document.getElementById('dutyFooter').hidden = !isDuty;
        }
        statusTab.setAttribute('aria-pressed', String(panel === 'status'));
        noteTab.setAttribute('aria-pressed', String(isNote || panel === 'delete'));
        modal.setAttribute('aria-describedby', isDuty ? 'status' : 'dayStatus');
        document.getElementById('busBody').hidden = isDuty;
        document.getElementById('busFooter').hidden = isDuty;
        document.getElementById('noteEditor').hidden = !isNote;
        document.getElementById('statusEditor').hidden = panel !== 'status';
        document.getElementById('deletePrompt').hidden = panel !== 'delete';
        document.getElementById('cancelDay').hidden = panel === 'delete';
        back.hidden = panel !== 'delete';
        saveNote.hidden = !isNote;
        toggle.hidden = panel !== 'status';
        deleteNote.hidden = panel !== 'delete';
        removeNote.hidden = !selected.day.note;
        updateInputs();
        document.getElementById('busBody').scrollTop = 0;
    }

    function renderEditor(day, panel) {
        const manual = day.reason_type === 'MANUAL_OVERRIDE';
        statusTab.textContent = day.is_active ? 'Absagen' : 'Aktivierung';
        noteTab.querySelector('i').hidden = !day.note;
        document.getElementById('dayStatus').dataset.state = day.is_active ? 'active' : manual ? 'cancelled' : 'off';
        document.getElementById('statusText').textContent = busStatusText(day);
        document.getElementById('currentReason').textContent = day.reason || '';
        document.getElementById('statusAction').textContent = day.is_active
            ? 'Der Walking Bus soll ausfallen.'
            : 'Der Walking Bus soll doch stattfinden.';
        toggle.textContent = day.is_active ? 'Bus absagen' : manual ? 'Absage aufheben' : 'Bus aktivieren';
        toggle.classList.toggle('danger', day.is_active);
        document.getElementById('reasonField').hidden = manual;
        document.getElementById('reasonLabel').textContent = day.is_active ? 'Grund für die Absage' : 'Grund für die Aktivierung';
        reasonInput.placeholder = day.is_active ? 'z. B. Sturmwarnung' : 'z. B. Schulfest';
        const hint = document.getElementById('restoreHint');
        hint.hidden = !manual;
        hint.textContent = day.original_reason
            ? `Danach gilt wieder der reguläre Fahrplan (${day.original_reason}).`
            : 'Danach gilt wieder der reguläre Fahrplan.';
        showPanel(panel);
    }

    function openDay(cell, day) {
        selected = {cell, day};
        document.getElementById('modalTitle').textContent = dayFormat.format(new Date(day.date));
        reasonInput.value = '';
        noteInput.value = day.note || '';
        const busPanel = day.note || statusTab.hidden ? 'note' : 'status';
        renderEditor(day, dutyTab && !dutyTab.hidden ? 'duty' : busPanel);
        editor.show();
    }

    dutyTab?.addEventListener('click', () => showPanel('duty'));
    statusTab.addEventListener('click', () => showPanel('status'));
    noteTab.addEventListener('click', () => showPanel('note'));
    removeNote.addEventListener('click', () => {
        showPanel('delete');
        back.focus();
    });
    back.addEventListener('click', () => {
        showPanel('note');
        removeNote.focus();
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
        const {is_active, reason_type, original_reason} = day;
        const previous = statusChange
            ? {is_active, reason_type, reason: day.reason || '', original_reason: original_reason ?? null}
            : day.note ?? null;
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
                body: JSON.stringify({date: day.date, previous, ...(statusChange ? {reason} : {note})})
            });
            if (response.status === 409) {
                saveError.textContent = (await response.json()).error;
                saveError.hidden = false;
                saveError.scrollIntoView({block: 'nearest'});
                return;
            }
            if (!response.ok) throw new Error('HTTP ' + response.status);
            Object.assign(day, await response.json());
            selected.cell = updateDay(cell, day, statusChange) || cell;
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
        renderEditor(day, 'note');
        saveResult.textContent = statusChange ? 'Fahrplan geändert. Deine Notiz ist noch nicht gespeichert.' :
            day.note ? 'Notiz gespeichert.' : 'Notiz gelöscht.';
        saveResult.scrollIntoView({block: 'nearest'});
    }

    for (const button of [toggle, saveNote, deleteNote]) {
        button.addEventListener('click', () => saveDay(button));
    }

    return openDay;
}
