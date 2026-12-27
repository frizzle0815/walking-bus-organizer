 document.addEventListener('DOMContentLoaded', async () => {
    const toggleOrderModeBtn = document.getElementById('toggleOrderMode');
    let sortableInstances = [];
    let globalSchedule = null;
     const stationsContainer = document.getElementById('stationsContainer');
     const stationTemplate = document.querySelector('.station-template');
     const participantTemplate = document.querySelector('.participant-template');

    const addStationBtn = document.getElementById('addStationBtn');
    let orderMode = false;
    let pendingEdits = Promise.resolve();

    async function request(url, method = 'GET', data) {
        const response = await fetchWithAuth(url, {
            method, cache: 'no-store',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(data)
        });
        if (!response.ok) {
            const error = new Error('HTTP ' + response.status);
            error.status = response.status;
            throw error;
        }
        return response.json();
    }

    // Only switch views or accept another drag once the previous change is saved.
    async function changeRoster(action, indicator = toggleOrderModeBtn) {
        if (toggleOrderModeBtn.disabled) return;
        toggleOrderModeBtn.disabled = addStationBtn.disabled = true;
        stationsContainer.inert = true;
        stationsContainer.setAttribute('aria-busy', 'true');
        const spinner = document.createElement('span');
        spinner.className = 'spinner-border spinner-border-sm me-2';
        spinner.setAttribute('role', 'status');
        spinner.setAttribute('aria-label', 'Bitte warten');
        indicator.prepend(spinner);
        try {
            await pendingEdits;
            await action();
        } catch (error) {
            console.error('Teilnehmerverwaltung', error);
            alert(error.status === 409
                ? 'Die Reihenfolge wurde zwischenzeitlich geändert. Die aktuelle Liste wird geladen.'
                : 'Die Änderung konnte nicht bestätigt werden. Die Liste wird neu geladen.');
            try {
                await loadStations(orderMode);
            } catch {
                location.reload();
            }
        } finally {
            spinner.remove();
            stationsContainer.inert = false;
            stationsContainer.removeAttribute('aria-busy');
            toggleOrderModeBtn.disabled = addStationBtn.disabled = false;
        }
    }

    stationsContainer.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (!button) return;
        const station = button.closest('.station-card');
        if (!station) return;
        const stationId = Number(station.dataset.stationId);
        if (button.classList.contains('add-participant')) {
            changeRoster(async () => {
                const person = await request('/api/participants', 'POST', {
                    name: 'Neuer Teilnehmer', station_id: stationId
                });
                station.querySelector('.participants-container').append(createParticipantCard(person));
            }, button);
        } else if (button.classList.contains('delete-participant')) {
            const person = button.closest('.participant-card');
            if (!confirm(`Teilnehmer "${person.querySelector('.participant-name').value}" wirklich löschen?`)) return;
            changeRoster(async () => {
                await request(`/api/participants/${person.dataset.participantId}`, 'DELETE');
                person.remove();
                if (station.classList.contains('unassigned-section') && !station.querySelector('.participant-card')) {
                    station.remove();
                }
            }, button);
        } else if (button.classList.contains('delete-station')) {
            if (!confirm(`Station "${station.querySelector('.station-name').value}" wirklich löschen?`)) return;
            changeRoster(async () => {
                await request(`/api/stations/${stationId}`, 'DELETE');
                await loadStations(false);
            }, button);
        }
    });

    // A name or weekday edit must never move a participant back to an old station.
    stationsContainer.addEventListener('change', event => {
        const input = event.target;
        if (!input.matches('input')) return; // Sortable also emits change events on the lists.
        const person = input.closest('.participant-card');
        const station = input.closest('.station-card');
        const field = person
            ? (input.matches('.participant-name') ? 'name' : Object.keys(globalSchedule).find(day => input.classList.contains(day)))
            : (input.matches('.station-name') ? 'name' : 'arrival_time');
        if (!field) return;
        const value = input.type === 'checkbox' ? input.checked : input.value;
        const id = person ? person.dataset.participantId : station.dataset.stationId;
        pendingEdits = pendingEdits.then(async () => {
            if (person && input.type === 'checkbox') {
                await request('/api/update-future-entries', 'PUT', {participant_id: Number(id), day: field, status: value});
            } else {
                await request(person ? `/api/participants/${id}` : `/api/stations/${id}`, 'PUT', {[field]: value});
            }
        }).catch(error => {
            console.error('Speichern fehlgeschlagen', error);
            alert('Die Änderung konnte nicht gespeichert werden. Bitte die Liste neu laden.');
        });
    });

    addStationBtn.addEventListener('click', () => changeRoster(async () => {
        const station = await request('/api/stations', 'POST', {name: 'Neue Station'});
        const first = stationsContainer.querySelector('.station-card:not(.unassigned-section)');
        stationsContainer.insertBefore(createStationCard(station), first);
    }, addStationBtn));

    toggleOrderModeBtn.addEventListener('click', () => changeRoster(() => loadStations(!orderMode)));

    try {
        toggleOrderModeBtn.disabled = addStationBtn.disabled = true;
        const [schedule, stations] = await Promise.all([
            request('/api/walking-bus-schedule'), request('/api/stations?admin=1')
        ]);
        globalSchedule = schedule;
        Object.entries(schedule).forEach(([day, settings]) => {
            document.getElementById(`schedule-${day}`).checked = settings.active;
            for (const key of ['start', 'end']) {
                const input = document.getElementById(`${day}-${key}`);
                input.dataset.savedValue = settings[key] || '';
                input.value = settings.active ? settings[key] : '';
                input.disabled = !settings.active;
            }
        });
        renderStations(stations, false);
        toggleOrderModeBtn.disabled = addStationBtn.disabled = false;
    } catch (error) {
        console.error('Laden fehlgeschlagen', error);
        stationsContainer.innerHTML = '<button type="button" class="btn btn-outline-primary">Liste erneut laden</button>';
        stationsContainer.firstElementChild.onclick = () => location.reload();
        return;
    }

     // Add event listeners to schedule checkboxes
     document.querySelectorAll('.schedule-day').forEach(checkbox => {
         checkbox.addEventListener('change', async () => {
             const day = checkbox.dataset.day;
             const startInput = document.getElementById(`${day}-start`);
             const endInput = document.getElementById(`${day}-end`);

             if (checkbox.checked) {
                 // Restore saved values and enable inputs
                 startInput.value = startInput.dataset.savedValue;
                 endInput.value = endInput.dataset.savedValue;
                 startInput.disabled = false;
                 endInput.disabled = false;

                 // Remove empty-time class since we're restoring valid values
                 startInput.classList.remove('empty-time');
                 endInput.classList.remove('empty-time');
             } else {
                 // Clear visible values but keep saved values, disable inputs
                 startInput.value = '';
                 endInput.value = '';
                 startInput.disabled = true;
                 endInput.disabled = true;

                 // Remove empty-time class since disabled fields don't need validation
                 startInput.classList.remove('empty-time');
                 endInput.classList.remove('empty-time');
             }

             // Update all participant checkboxes for this day
             document.querySelectorAll(`.participant-card .${day}`).forEach(participantCheckbox => {
                 participantCheckbox.disabled = !checkbox.checked;
                 // Update the label color
                 const label = participantCheckbox.nextElementSibling;
                 if (label) {
                     if (checkbox.checked) {
                         label.classList.remove('text-muted');
                     } else {
                         label.classList.add('text-muted');
                     }
                 }
             });

             // Rest of the update logic remains the same
             const newSchedule = {};
             document.querySelectorAll('.schedule-day').forEach(cb => {
                 const d = cb.dataset.day;
                 const start = document.getElementById(`${d}-start`);
                 const end = document.getElementById(`${d}-end`);
                 newSchedule[d] = {
                     active: cb.checked,
                     start: start.dataset.savedValue || start.value,
                     end: end.dataset.savedValue || end.value
                 };
             });

             try {
                 await fetchWithAuth('/api/walking-bus-schedule', {
                     method: 'PUT',
                     headers: { 'Content-Type': 'application/json' },
                     body: JSON.stringify(newSchedule)
                 });
                 globalSchedule = newSchedule;
             } catch (error) {
                 console.error('Failed to update schedule:', error);
                 alert('Failed to update schedule. Please try again.');
             }
         });
     });

     // Add event listeners to time inputs
     document.querySelectorAll('.time-input').forEach(timeInput => {
         // Check on blur (when input loses focus) instead of onChange
         timeInput.addEventListener('blur', async () => {
             const day = timeInput.dataset.day;
             const startTime = document.getElementById(`${day}-start`).value;
             const endTime = document.getElementById(`${day}-end`).value;

             // Only validate if both times are completely entered
             if (startTime && endTime && startTime >= endTime) {
                 alert('Die Startzeit muss vor der Endzeit liegen.');
                 timeInput.value = timeInput.dataset.savedValue || '';
                 return;
             }

             // Update schedule only after complete valid entry
             const newSchedule = {};
             document.querySelectorAll('.schedule-day').forEach(cb => {
                 const day = cb.dataset.day;
                 newSchedule[day] = {
                     active: cb.checked,
                     start: document.getElementById(`${day}-start`).value,
                     end: document.getElementById(`${day}-end`).value
                 };
             });

             try {
                 await fetchWithAuth('/api/walking-bus-schedule', {
                     method: 'PUT',
                     headers: { 'Content-Type': 'application/json' },
                     body: JSON.stringify(newSchedule)
                 });
             } catch (error) {
                 console.error('Failed to update schedule times:', error);
                 alert('Failed to update schedule times. Please try again.');
             }
         });
     });


    function createStationCard(station) {
        const newStation = stationTemplate.cloneNode(true);
        newStation.classList.remove('d-none', 'station-template');
        newStation.dataset.stationId = station.id;

        // Special handling for unassigned section
        if (station.id === "unassigned") {
            const header = newStation.querySelector('.card-header');
            header.querySelector('.delete-station').remove();
            newStation.querySelector('.card-footer').remove();

            const nameField = header.querySelector('.station-name');
            nameField.value = station.name;
            nameField.readOnly = true;

            // Remove time input for unassigned section
            header.querySelector('.station-time')?.remove();

            newStation.classList.add('unassigned-section');
        } else {
            newStation.querySelector('.station-name').value = station.name;
            // Set arrival time if it exists
            const timeInput = newStation.querySelector('.station-time');
            if (timeInput && station.arrival_time) {
                timeInput.value = station.arrival_time;
            }
        }

        const participantsContainer = newStation.querySelector('.participants-container');

        if (station.participants) {
            const fragment = document.createDocumentFragment();
            for (const participant of station.participants) {
                const participantCard = createParticipantCard(participant);
                fragment.appendChild(participantCard);
            }
            participantsContainer.appendChild(fragment);
        }

        return newStation;
    }


    function createParticipantCard(participant) {
         const schedule = globalSchedule;
         const newParticipant = participantTemplate.querySelector('.participant-card').cloneNode(true);
         newParticipant.dataset.participantId = participant.id;
         newParticipant.querySelector('.participant-name').value = participant.name;
         const daysContainer = newParticipant.querySelector('.days-container');

         const days = [
             { key: 'monday', label: 'Mo' },
             { key: 'tuesday', label: 'Di' },
             { key: 'wednesday', label: 'Mi' },
             { key: 'thursday', label: 'Do' },
             { key: 'friday', label: 'Fr' },
             { key: 'saturday', label: 'Sa' },
             { key: 'sunday', label: 'So' }
         ];

         days.forEach(({ key, label }) => {
             const dayCheck = document.createElement('div');
             dayCheck.className = 'form-check';
             // Check schedule enabled state
             const isEnabled = schedule[key] && schedule[key].active;
             // Check participant's actual schedule for this day
             const isScheduled = participant[key];

             dayCheck.innerHTML = `
                 <input type="checkbox" class="form-check-input ${key}"
                        id="${key}-${participant.id}"
                        ${isEnabled ? '' : 'disabled'}
                        ${isScheduled ? 'checked' : ''}>
                 <label class="form-check-label ${isEnabled ? '' : 'text-muted'}"
                        for="${key}-${participant.id}">${label}</label>
             `;
             daysContainer.appendChild(dayCheck);
         });

         return newParticipant;
     }



    async function loadStations(reorder) {
        const stations = await request('/api/stations?admin=1');
        renderStations(stations, reorder);
    }

    function renderStations(stations, reorder) {
        if (reorder && typeof Sortable === 'undefined') throw new Error('Sortable nicht verfügbar');
        const cards = stations.map(reorder ? createOrderCard : createStationCard);
        sortableInstances.forEach(instance => instance.destroy());
        sortableInstances = [];
        stationsContainer.replaceChildren(...cards);
        orderMode = reorder;
        stationsContainer.classList.toggle('reordering', reorder);
        addStationBtn.hidden = reorder;
        toggleOrderModeBtn.classList.toggle('btn-success', reorder);
        toggleOrderModeBtn.innerHTML = reorder
            ? '<i class="fas fa-check"></i> Fertig'
            : '<i class="fas fa-arrows-alt"></i> Reihenfolge ändern';
        if (reorder) initializeOrder(stations);
    }

    function createOrderCard(station) {
        const card = document.createElement('div');
        card.className = 'station-card card mb-3';
        card.dataset.stationId = station.id;
        card.innerHTML = `
            <div class="card-header d-flex align-items-center">
                <span class="drag-handle">⋮⋮</span><span class="station-name"></span>
            </div>
            <div class="card-body participants-container"></div>`;
        card.querySelector('.station-name').textContent = station.name;
        if (station.id === 'unassigned') {
            card.classList.add('unassigned-section');
            card.querySelector('.drag-handle').remove();
        } else {
            card.querySelector('.card-header').classList.add('station-header');
        }
        const list = card.querySelector('.participants-container');
        for (const participant of station.participants) {
            const row = document.createElement('div');
            row.className = 'participant-card border rounded d-flex align-items-center';
            row.dataset.participantId = participant.id;
            row.innerHTML = '<span class="drag-handle">⋮⋮</span><span class="participant-name"></span>';
            row.querySelector('.participant-name').textContent = participant.name;
            list.append(row);
        }
        return card;
    }

    function initializeOrder(stations) {
        const options = {animation: 150, delayOnTouchOnly: true, delay: 250, touchStartThreshold: 5};
        const lists = new Map();
        const stationCards = '.station-card:not(.unassigned-section)';
        let stationIds = stations.filter(s => s.id !== 'unassigned').map(s => s.id);

        sortableInstances.push(new Sortable(stationsContainer, {
            ...options, draggable: stationCards, handle: '.station-header',
            onMove: event => !event.related.classList.contains('unassigned-section'),
            onEnd(event) {
                if (event.oldIndex === event.newIndex) return;
                const after = Array.from(stationsContainer.querySelectorAll(stationCards), card => Number(card.dataset.stationId));
                changeRoster(async () => {
                    await request('/api/stations/order', 'PUT', {before: stationIds, after});
                    stationIds = after;
                }, event.item.querySelector('.station-header'));
            }
        }));

        function participantMoved(event) {
            if (event.from === event.to && event.oldIndex === event.newIndex) return;
            const affected = [...new Set([event.from, event.to])];
            const changes = affected.map(container => ({
                id: lists.get(container).id,
                before: lists.get(container).ids,
                after: Array.from(container.children, row => Number(row.dataset.participantId))
            }));
            changeRoster(async () => {
                await request('/api/participants/order', 'PUT', changes);
                affected.forEach((container, i) => lists.get(container).ids = changes[i].after);
            }, event.item);
        }

        stationsContainer.querySelectorAll('.participants-container').forEach((container, i) => {
            const station = stations[i];
            lists.set(container, {
                id: station.id === 'unassigned' ? null : station.id,
                ids: station.participants.map(p => p.id)
            });
            sortableInstances.push(new Sortable(container, {
                ...options, group: 'participants', draggable: '.participant-card', onEnd: participantMoved
            }));
        });
    }
});
