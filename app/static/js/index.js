    let currentParticipantId = null;
    let globalDailyStatus = null;
    const WEEKDAY_MAPPING = {
        0: 'monday',
        1: 'tuesday',
        2: 'wednesday',
        3: 'thursday',
        4: 'friday',
        5: 'saturday',
        6: 'sunday'
    };

// Gemeinsame Kontursymbole der Startseite.
const dashboardIcons = {
    group: '<circle cx="9" cy="8" r="3.3"/><path d="M2 20v-1a6 5 0 0 1 6-5h2a6 5 0 0 1 6 5v1M16 5a3 3 0 0 1 0 6m2 3a5 5 0 0 1 4 5v1"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6.7V12l3.5 2"/>',
    snow: '<path d="M12 2v20M3.3 7l17.4 10M3.3 17 20.7 7M9 4l3 3 3-3M9 20l3-3 3 3M3.5 10.5l4-1-1-4M17.5 18.5l-1-4 4-1M3.5 13.5l4 1-1 4M17.5 5.5l-1 4 4 1"/>',
    sleet: '<path d="M6 4c-1 3-5 7-5 10a5 5 0 0 0 10 0c0-3-4-7-5-10ZM17 5v14M11.5 9l11 6M11.5 15l11-6M15 6l2 2 2-2M15 18l2-2 2 2"/>',
    drop: '<path d="M12 2c-2 4-7 9-7 13a7 7 0 0 0 14 0c0-4-5-9-7-13Z"/>',
    person: '<circle cx="13.8" cy="4" r="2" fill="currentColor"/><path d="m6 13 1.7-4L12 7l4 4 3 1M12 7l-2 7 4 2 1.5 5M10 14l-2 4-4 3" stroke-width="2.45"/>',
    user: '<circle cx="12" cy="5" r="2.6" fill="currentColor"/><path d="M6 15v-4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v4M10 11v10m4-10v10" stroke-width="2.5"/>',
};

function dashboardIcon(name) {
    return `<svg class="route-icon route-${name}" viewBox="0 0 24 24" aria-hidden="true">${dashboardIcons[name]}</svg>`;
}

const PARTICIPANT_STATES = {
    ACTIVE: 'active',
    INACTIVE: 'inactive',
    DISABLED: 'disabled',
    ATTENDING: 'attending'
};

const WALKING_BUS_STATES = {
    SCHEDULED: 'scheduled',
    HOLIDAY: 'holiday',
    OVERRIDE: 'override',
    TIME_PASSED: 'time_passed'
};

const REASON_TYPES = {
    HOLIDAY: 'HOLIDAY',
    WEEKEND: 'WEEKEND',
    TIME_PASSED: 'TIME_PASSED',
    MANUAL_OVERRIDE: 'MANUAL_OVERRIDE',
    NO_SCHEDULE: 'NO_SCHEDULE'
};


const isCurrentDay = date => date === live.snapshot?.today;
const checkTimePassed = end => Boolean(end && serverTime >= end + ':00');

function createParticipantMap(stations) {
    const map = new Map();
    stations.forEach(station => {
        station.participants.forEach(participant => {
            map.set(participant.id, {
                id: participant.id,
                name: participant.name,
                stationId: station.id
            });
        });
    });
    return map;
}

function busNotice(day) {
    const today = isCurrentDay(day.currentDate);
    if (day.stateReason === REASON_TYPES.TIME_PASSED ||
        (today && day.isWalkingBusDay && checkTimePassed(day.schedule?.end))) {
        return 'Der Walking Bus hat heute bereits stattgefunden.';
    }

    const when = today ? 'Heute' : 'Am ' + new Date(day.currentDate).toLocaleDateString(
        'de-DE', {weekday: 'long', timeZone: 'UTC'});
    const noBus = `${when} findet kein Walking Bus statt.`;
    switch (day.stateReason) {
        case REASON_TYPES.MANUAL_OVERRIDE: {
            const message = day.isWalkingBusDay ? `${when} findet der Walking Bus statt.` : noBus;
            return [message, day.reason].filter(Boolean).join('\n');
        }
        case REASON_TYPES.HOLIDAY:
            return [noBus, day.holidayData?.name].filter(Boolean).join('\n');
        case REASON_TYPES.WEEKEND:
            return 'Am Wochenende findet kein Walking Bus statt.';
        case REASON_TYPES.NO_SCHEDULE:
            return 'Keine Planung angelegt.';
        default:
            return day.isWalkingBusDay ? '' : noBus;
    }
}

let calendarRequest = 0;
let openDays;
let pwaInitialized = false;
let serverTime;
let manualDay;

function storeToday(snapshot) {
    // The offline page only needs today's visible list, never tokens or notes.
    try {
        const day = snapshot.days[snapshot.today];
        const runsToday = day.isWalkingBusDay || day.stateReason === REASON_TYPES.TIME_PASSED;
        localStorage.setItem('walkingBusToday', JSON.stringify({
            owner: snapshot.owner, date: snapshot.today, timezone: snapshot.timezone,
            runsToday, notice: busNotice(day),
            time: new Date().toLocaleTimeString('de-DE', {
                timeZone: snapshot.timezone, hour: '2-digit', minute: '2-digit'
            }),
            stations: snapshot.stations.map(station => ({
                name: station.name, arrival: station.arrival_time,
                people: station.participants.map(p => ({
                    name: p.name, active: day.participantStates[p.id],
                    present: day.participantAttendance[p.id]
                }))
            }))
        }));
    } catch (error) {
        console.warn(error);
    }
}

function updateRowLock(row) {
    const id = Number(row.dataset.participantId);
    const locked = !live.writable(id);
    const pending = live.pending.get(id);
    const action = pending?.date === globalDailyStatus.currentDate ? pending?.action : null;
    const button = row.querySelector('.status-button');
    row.classList.toggle('read-only', locked);
    button.disabled = locked || row.classList.contains('participant-status-disabled');
    button.setAttribute('aria-busy', action === 'participation');
    const arrival = row.querySelector('.participant-name');
    arrival.disabled = locked || !isCurrentDay(globalDailyStatus.currentDate) ||
        !(row.classList.contains('participant-status-active') || row.classList.contains('participant-status-attending'));
    row.querySelector('.traffic-light').setAttribute('aria-busy', action === 'attendance');
    row.querySelector('.calendar-btn').disabled = !live.connection?.loaded;
}

function updateLocks(participantId) {
    if (participantId === undefined) {
        document.querySelectorAll('#stations .participant-item').forEach(updateRowLock);
    } else {
        const row = document.querySelector(`.participant-item[data-participant-id="${participantId}"]`);
        if (row) updateRowLock(row);
    }
    if (participantId === undefined || participantId === currentParticipantId) updateCalendarLock();
}

function updateCalendarLock() {
    const calendar = document.getElementById('calendar');
    const locked = !live.writable(currentParticipantId);
    calendar.classList.toggle('read-only', locked);
    const pending = live.pending.get(currentParticipantId);
    const savingDate = pending?.action === 'calendar' ? pending.date : null;
    calendar.querySelectorAll('.calendar-day').forEach(day => {
        day.disabled = locked || !day.hasAttribute('aria-pressed');
        day.setAttribute('aria-busy', day.dataset.date === savingDate);
    });
}

function showDay(date) {
    const {days, stations, week} = live.snapshot;
    const day = days[date];
    if (!day) return;
    globalDailyStatus = day;
    window.appState = {stations, participants: createParticipantMap(stations),
                       currentDate: date, weekOverview: week};
    renderFullView(stations, globalDailyStatus, week);
    updateLocks();
}

const live = new LiveState({
    unavailable: showLoadError,
    saveFailed(id, action, date, reason) {
        const name = window.appState?.participants.get(id)?.name;
        const day = formatServerDate(new Date(date));
        const field = action === 'attendance' ? 'Ankunft' : 'Teilnahme';
        const message = document.createElement('div');
        const title = document.createElement('strong');
        title.textContent = [name, day].filter(Boolean).join(' · ');
        const close = document.createElement('button');
        close.type = 'button';
        close.className = 'btn-close float-end p-2';
        close.setAttribute('aria-label', 'Hinweis schließen');
        close.onclick = () => message.remove();
        message.append(close, title, (reason || 'Speichern nicht bestätigt') + '. Bitte ' + field + ' prüfen.');
        document.getElementById('save-errors').append(message);
        setTimeout(() => message.remove(), 6500);
    },
    indicate(state, participantId) {
        const icon = document.querySelector('.connection-indicator');
        const spinner = state === 'saving' || (state === 'reconnecting' && live.snapshot);
        icon.className = 'fas connection-indicator ' + (spinner ? 'fa-spinner ' : 'fa-circle ') + state;
        updateLocks(participantId);
        if (participantId === undefined) updateStationProgress();
        if (state === 'disconnected') calendarRequest++;
    },
    render(snapshot) {
        if (!snapshot.days[manualDay]) manualDay = null;
        serverTime = snapshot.time;
        showDay(manualDay || snapshot.today);
        storeToday(snapshot);
        finishInitialLoad();
        if (!pwaInitialized) {
            pwaInitialized = true;
            window.revealMenuPage?.();
            window.PWAManager.check().catch(console.warn);
        }
    },
    change(snapshot, event) {
        if (event.date === snapshot.today) storeToday(snapshot);
        if (event.date !== globalDailyStatus.currentDate) return;
        const id = event.participant_id;
        const row = document.querySelector('[data-participant-id="' + id + '"]');
        if (row) {
            const wasRegistered = row.classList.contains('participant-status-active') ||
                                  row.classList.contains('participant-status-attending');
            const arrived = row.classList.contains('participant-status-attending');
            const state = calculateParticipantStatusState(id, globalDailyStatus);
            updateParticipantStatusUI(row, state);
            // Nur eine bestätigte Ankunft animieren, nie den Seitenaufbau.
            const newArrival = !arrived && state === PARTICIPANT_STATES.ATTENDING;
            if (newArrival) {
                row.classList.add('arrival-confirmed');
            }
            updateAttendanceCount();
            updateStationProgress(true, newArrival ? event.completed_station_id : null);
            updateRowLock(row);
            if (wasRegistered !== event.status_today) {
                updateStationStats(window.appState.participants.get(id).stationId);
                updateTotalStats();
            }
        }
    },
    clock(time, timestamp) {
        const previous = serverTime;
        serverTime = time;
        const weather = globalDailyStatus?.weather?.data;
        const wasStale = Boolean(weather?.stale);
        for (const day of Object.values(live.snapshot?.days || {})) {
            const data = day.weather?.data;
            if (!data) continue;
            // Auch ohne neuen Snapshot gilt ab Fahrtende der letzte Wetterstand.
            if (isCurrentDay(day.currentDate) && checkTimePassed(data.end)) data.stale = false;
            else if (timestamp >= data.expires_at) data.stale = true;
        }
        if (wasStale !== Boolean(weather?.stale) || (weather?.start && isCurrentDay(globalDailyStatus.currentDate) &&
            previous < weather.start && time >= weather.start)) {
            renderWeather(document.querySelector('.summary-header'), weather, globalDailyStatus.currentDate);
        }
        document.getElementById('current-time').textContent = time.slice(0, 5);
        if (globalDailyStatus) updateTimeIcons(globalDailyStatus);
    },
    weather() {
        updateWeatherDisplay();
    },
    refreshCalendar(event) {
        const modal = document.getElementById('calendarModal');
        if (modal.style.display !== 'block') return;
        if (!window.appState.participants.has(currentParticipantId)) {
            modal.style.display = 'none';
            return;
        }
        if (event && event.participant_id !== currentParticipantId) return;
        if (!event || !openDays) {
            openCalendar(currentParticipantId);
            return;
        }
        const day = openDays.find(d => d.date === event.date);
        if (day) {
            day.status = event.status_today;
            day.version = event.version;
            renderCalendar(openDays);
        }
    }
});

document.addEventListener('DOMContentLoaded', () => {
    // Den Datenabruf unabhängig von optionalen Bedienelementen starten.
    live.start();
    document.addEventListener('visibilitychange', returnToToday);
    window.addEventListener('focus', returnToToday);
    window.addEventListener('pageshow', event => {
        if (event.persisted) returnToToday();
    });
    retryLoad.onclick = () => {
        retryLoad.disabled = true;
        live.connect();
        setTimeout(() => { retryLoad.disabled = false; }, 1500);
    };
    setupModalHandling();
    setupGuide();
    initializeSizeControls();
});

function returnToToday() {
    if (document.hidden || !live.snapshot) return;
    manualDay = null;
    // Auch vor der Serverantwort schon den passenden Tag der gespeicherten
    // Woche zeigen. Der nächste Live-Stand bestimmt das Datum verbindlich.
    const {days, timezone, today} = live.snapshot;
    const date = new Date().toLocaleDateString('sv-SE', {timeZone: timezone});
    const current = days[date] ? date : today;
    if (current !== globalDailyStatus?.currentDate) showDay(current);
}

function selectDay(date) {
    manualDay = isCurrentDay(date) ? null : date;
    if (date !== globalDailyStatus?.currentDate) showDay(date);
}

function toggleAttendance(id) {
    const day = globalDailyStatus;
    if (!isCurrentDay(day.currentDate) || !day.participantStates[id]) return;
    live.save(id, 'attendance', {
        date: day.currentDate, attendance: !day.participantAttendance[id], version: day.versions[id]
    });
}

function toggleParticipation(id) {
    const day = globalDailyStatus;
    live.save(id, 'participation', {
        date: day.currentDate, status: !day.participantStates[id], version: day.versions[id]
    });
}


function renderFullView(stations, dailyStatus, weekData, targetContainer = document.getElementById('stations')) {
    // Pre-calculate stats
    const totalParticipants = stations.reduce((sum, station) =>
        sum + station.participants.length, 0);
    const activeParticipants = stations.reduce((sum, station) =>
        sum + station.participants.filter(p =>
            dailyStatus.participantStates[p.id]).length, 0);

    // Create all elements
    const summaryCard = render_summaryCard(
        dailyStatus,
        `${activeParticipants} / ${totalParticipants}`
    );

    const weekOverview = render_WeekOverview(weekData, dailyStatus.currentDate);
    const weekContainer = summaryCard.querySelector('.week-container');

    const alertsContainer = render_alertsContainer(dailyStatus);
    const stationCards = stations.map(station =>
        render_stationCard(station, dailyStatus)
    );

    // Build complete view
    weekContainer.appendChild(weekOverview);

    // Clear and update target container
    targetContainer.innerHTML = '';
    targetContainer.appendChild(summaryCard);
    targetContainer.appendChild(alertsContainer);
    stationCards.forEach(card => targetContainer.appendChild(card));

    // Update UI elements
    updateTimeIcons(dailyStatus);
    updateHeaderAndAlerts(dailyStatus);
    window.appState.stations.forEach(station => {
        updateStationStats(station.id, dailyStatus);
    });
    updateTotalStats(dailyStatus);

    // Update companions display for the current date after the view is rendered
    updateCompanionsDisplay(dailyStatus);
    updateAttendanceCount();
    updateStationProgress();
}


function updateAttendanceCount() {
    const count = document.getElementById('attendance-count');
    if (!count) return;
    const arrived = document.querySelectorAll('#stations .participant-status-attending').length;
    count.textContent = `${arrived} im Bus`;
}

// Function to update companions display based on dailyStatus
function updateCompanionsDisplay(dailyStatus) {
    if (!dailyStatus?.isWalkingBusDay) {
        hideCompanions();
        return;
    }

    const companions = dailyStatus.companions || [];
    const minimum = dailyStatus.minCompanions || 0;
    const showAttendance = isCurrentDay(dailyStatus.currentDate) && !checkTimePassed(dailyStatus.schedule?.end);
    if (!companions.length && !minimum && !showAttendance) {
        hideCompanions();
        return;
    }
    displayCompanions(companions, minimum, showAttendance);
}

const companionNames = new Intl.Collator('de', { sensitivity: 'base', numeric: true });

function dashboardCompanions(companions, stations) {
    return companions.map(person => ({
        person, section: companionRouteLabel(person.route, stations),
    })).sort((a, b) => Number(!!a.section) - Number(!!b.section) ||
        companionNames.compare(a.person.name, b.person.name) || a.person.id - b.person.id);
}

function displayCompanions(companions, minCompanions, showAttendance) {
    const companionsDisplay = document.getElementById('companions-display');
    companionsDisplay.classList.add('has-companions');

    // Create companions info
    const companionsInfo = document.createElement('div');
    companionsInfo.className = 'companions-info';

    const icon = document.createElement('span');
    icon.className = 'companions-icon';
    icon.innerHTML = dashboardIcon('group');

    const companionsList = document.createElement('div');
    companionsList.className = 'companions-list';

    const sorted = dashboardCompanions(companions, window.appState.stations);
    sorted.forEach(({person: companion, section}, index) => {
        const companionSpan = document.createElement('span');
        companionSpan.className = 'companion-name';

        const name = document.createElement('span');
        name.textContent = companion.name;
        if (section) {
            const route = document.createElement('button');
            route.type = 'button';
            route.className = 'companion-route';
            const text = document.createElement('span');
            text.textContent = section;
            route.append('(', text, ')');
            route.title = section;
            route.setAttribute('aria-expanded', 'false');
            route.onclick = () => route.setAttribute('aria-expanded', String(route.getAttribute('aria-expanded') !== 'true'));
            name.append(' ', route);
        }

        // Ältere Offline-Daten enthalten noch keine tagesgenaue Vertretungsangabe.
        if (companion.is_cover ?? (companion.is_manual || companion.is_substitute)) {
            const badge = document.createElement('span');
            badge.className = 'companion-cover';
            badge.title = 'Vertretung';
            const arrows = document.createElement('i');
            arrows.className = 'fas fa-right-left';
            arrows.setAttribute('aria-hidden', 'true');
            const label = document.createElement('span');
            label.className = 'visually-hidden';
            label.textContent = 'Vertretung für diesen Tag: ';
            badge.append(arrows, label, name);
            companionSpan.append(badge);
        } else {
            companionSpan.append(name);
        }

        if (index < companions.length - 1 || (minCompanions > 0 && companions.length < minCompanions)) {
            companionSpan.append(', ');
        }

        companionsList.appendChild(companionSpan);
    });

    if (companions.length < minCompanions) {
        const warning = document.createElement('span');
        warning.className = 'companion-placeholder';
        warning.textContent = `Zu wenig Begleiter (${companions.length}/${minCompanions})`;
        companionsList.appendChild(warning);
    }

    if (companionsList.childElementCount) companionsInfo.append(icon, companionsList);
    if (showAttendance) {
        const count = document.createElement('span');
        count.id = 'attendance-count';
        companionsInfo.appendChild(count);
    }

    // Clear and update display
    companionsDisplay.innerHTML = '';
    companionsDisplay.appendChild(companionsInfo);
}

function hideCompanions() {
    const companionsDisplay = document.getElementById('companions-display');
    if (companionsDisplay) {
        companionsDisplay.classList.remove('has-companions');
        companionsDisplay.innerHTML = '';
    }
}

// Berechnung des Status
function calculateParticipantStatusState(participantId, dailyStatus) {

    if (!dailyStatus || !dailyStatus.participantStates) {
        return PARTICIPANT_STATES.DISABLED;
    }

    if (!dailyStatus.isWalkingBusDay) {
        return PARTICIPANT_STATES.DISABLED;
    }

    const participantState = dailyStatus.participantStates[participantId];
    const currentDay = isCurrentDay(dailyStatus.currentDate);
    const timePassed = checkTimePassed(dailyStatus.schedule?.end);
    const effectiveWalkingBusDay = dailyStatus.isWalkingBusDay && !(timePassed && currentDay);

    // Check if walking bus is effectively active
    if (!effectiveWalkingBusDay) {
        return PARTICIPANT_STATES.DISABLED;
    }

    if (!participantState) {
        const finalState = PARTICIPANT_STATES.INACTIVE;
        return finalState;
    }

    // Prüfe Anwesenheit nur für aktuellen Tag
    if (currentDay && dailyStatus.participantAttendance && dailyStatus.participantAttendance[participantId]) {
        const finalState = PARTICIPANT_STATES.ATTENDING;
        return finalState;
    }

    const finalState = PARTICIPANT_STATES.ACTIVE;
    return finalState;
}



// UI Updates für einzelnen Participant
function updateParticipantStatusUI(participantElement, state, today = isCurrentDay(globalDailyStatus.currentDate)) {

    const icon = participantElement.querySelector('.traffic-light');
    const button = participantElement.querySelector('.status-button');
    const arrival = participantElement.querySelector('.participant-name');
    const present = state === PARTICIPANT_STATES.ATTENDING;
    const registered = present || state === PARTICIPANT_STATES.ACTIVE;
    button.setAttribute('aria-label', `${arrival.textContent} ${registered ? 'abmelden' : 'anmelden'}`);
    arrival.setAttribute('aria-pressed', present);
    arrival.title = registered && today
        ? (present ? 'Ankunft zurücknehmen' : 'Ankunft bestätigen') : arrival.textContent;
    if (!present) participantElement.classList.remove('arrival-confirmed');
    icon.className = present ? 'fas fa-check traffic-light icon-attending' : 'traffic-light';
    icon.innerHTML = present ? '' : dashboardIcon(registered ? 'person' : 'user');

    participantElement.classList.remove(
        'participant-status-active',
        'participant-status-inactive',
        'participant-status-disabled',
        'participant-status-attending'
    );

    switch(state) {
        case PARTICIPANT_STATES.ACTIVE:
        case PARTICIPANT_STATES.ATTENDING:
            participantElement.classList.add(present ? 'participant-status-attending' : 'participant-status-active');
            button.className = 'btn btn-sm rounded-pill status-button btn-outline-success';
            button.innerHTML = '<i class="fas fa-check"></i>';
            button.disabled = false;
            break;

        case PARTICIPANT_STATES.INACTIVE:
            participantElement.classList.add('participant-status-inactive');
            button.className = 'btn btn-sm rounded-pill status-button btn-outline-danger';
            button.innerHTML = '<i class="fas fa-times"></i>';
            button.disabled = false;
            break;

        case PARTICIPANT_STATES.DISABLED:
            participantElement.classList.add('participant-status-disabled');
            button.className = 'btn btn-sm rounded-pill status-button btn-outline-secondary';
            button.innerHTML = '<i class="fas fa-times"></i>';
            button.disabled = true;
            break;
    }
}

function setupModalHandling() {
    console.log('[MODAL] Setting up modal handlers');

    const modal = document.getElementById('calendarModal');
    modal.querySelector('.close').onclick = () => { modal.style.display = 'none'; };
    modal.addEventListener('click', event => {
        if (event.target === modal) modal.style.display = 'none';
    });
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape') modal.style.display = 'none';
    });
}

function updateHeaderAndAlerts(dailyStatus) {
    const summaryHeader = document.querySelector('.summary-header h5 span:first-child');
    if (summaryHeader) {
        summaryHeader.textContent = formatServerDate(new Date(dailyStatus.currentDate));
    }
    updateAlerts(dailyStatus);
}

async function openCalendar(participantId) {
    const requestId = ++calendarRequest;
    openDays = null;
    console.log('[CALENDAR] Opening calendar for participant:', participantId);
    currentParticipantId = participantId;
    const modal = document.getElementById('calendarModal');

    document.getElementById('calendar-name').textContent = window.appState.participants.get(participantId).name;
    document.getElementById('calendar-range').textContent = '';
    modal.style.display = 'block';
    document.getElementById('calendar').innerHTML = `
        <div class="d-flex justify-content-center align-items-center p-5">
            <div class="spinner-border text-primary" role="status">
                <span class="visually-hidden">Lade Kalender...</span>
            </div>
        </div>`;

    try {
        const calendarData = await live.request('/api/calendar-data/' + participantId);
        if (requestId !== calendarRequest) return;
        // Replace loading spinner with calendar content
        openDays = calendarData;
        renderCalendar(calendarData);

        console.log('[CALENDAR] Calendar loaded successfully');
    } catch (error) {
        console.error('[CALENDAR] Error loading calendar:', error);
        if (requestId !== calendarRequest) return;
        document.getElementById('calendar').innerHTML = `
            <div class="alert alert-danger m-3">
                <i class="fas fa-exclamation-triangle me-2"></i>
                Fehler beim Laden der Kalenderdaten
            </div>
        `;
    }
}



function updateStationProgress(animate = false, completedStationId = null) {
    const day = globalDailyStatus;
    const active = live.state === 'connected' && day?.isWalkingBusDay &&
        isCurrentDay(day.currentDate) && !checkTimePassed(day.schedule?.end);

    // Nur Stationen mit mindestens einer Anmeldung können startklar sein.
    for (const card of document.querySelectorAll('#stations .station-card[data-station-id]')) {
        const waiting = active && card.querySelector('.participant-status-active');
        const ready = active && !waiting && card.querySelector('.participant-status-attending');

        const header = card.querySelector('.station-header');
        const progress = ready ? 'ready' : 'default';
        if (card.dataset.progress === progress) continue;

        card.dataset.progress = progress;
        card.classList.toggle('station-completed', animate && progress === 'ready');
        // Nur das Live-Ereignis der letzten Ankunft trägt die Stations-ID.
        // Ein Snapshot oder eine Abmeldung darf keinen Kletterer starten.
        if (!ready) card.querySelector('.station-climber')?.remove();
        else if (animate && completedStationId != null && card.dataset.stationId === String(completedStationId)) {
            globalThis.walkingScene?.climb(card);
        }
        const icon = header.querySelector('.station-marker');
        icon.className = 'station-marker fas ' + (ready ? 'fa-check' : 'fa-bus-simple');
        icon.setAttribute('aria-label', ready ? 'Alle Angemeldeten sind da' : 'Station');
    }
}

function updateStationStats(stationId) {
    const stationElement = document.querySelector(`[data-station-id="${stationId}"]`);

    // Get all participants in this station
    const participants = stationElement.querySelectorAll('.participant-item');

    const totalParticipants = participants.length;
    const activeParticipants = Array.from(participants)
        .filter(p => p.classList.contains('participant-status-active') || p.classList.contains('participant-status-attending')).length;

    // Update station stats
    const statsElement = document.getElementById(`stats-station-${stationId}`);
    if (statsElement) {
        statsElement.textContent = `${activeParticipants} / ${totalParticipants}`;
    } else {
        console.log('[STATS] Stats element not found for station:', stationId);
    }


}


function updateTotalStats() {
    const allParticipants = document.querySelectorAll('#stations .participant-item');
    const totalParticipants = allParticipants.length;
    const activeParticipants = Array.from(allParticipants)
        .filter(p => p.classList.contains('participant-status-active') || p.classList.contains('participant-status-attending')).length;

    const totalStats = document.getElementById('stats-total');
    if (totalStats) {
        totalStats.textContent = `${activeParticipants} / ${totalParticipants}`;
    }
}


function showHolidayWarning(container, text) {
    if (!text) return;
    const hint = document.createElement('p');
    hint.className = 'holiday-warning';
    hint.textContent = text;
    container.append(hint);
}

function render_summaryCard(dailyStatus, statsTotal) {
    const card = document.createElement('div');
    card.classList.add('station-card');
    card.id = 'summary-card';

    const header = document.createElement('div');
    header.classList.add('station-header', 'summary-header');

    header.innerHTML = `
        <h5 class="d-flex justify-content-between align-items-center mb-0">
            <span>${formatServerDate(new Date(dailyStatus.currentDate))}</span>
            <div class="d-flex align-items-center">
                <button type="button" id="weather-toggle" aria-controls="weather-detail" aria-expanded="false">
                    <img alt="" class="weather-icon" hidden>
                    <span class="badge info-badge" id="weather-info"></span>
                </button>
                <span class="badge info-badge">
                    ${dashboardIcon('group')}
                    <span id="stats-total">${statsTotal}</span>
                </span>
            </div>
        </h5>
        <div id="weather-detail" hidden></div>
    `;
    const toggle = header.querySelector('#weather-toggle');
    const detail = header.querySelector('#weather-detail');
    toggle.onclick = () => {
        detail.hidden = !detail.hidden;
        toggle.ariaExpanded = String(!detail.hidden);
    };
    renderWeather(header, dailyStatus.weather?.data, dailyStatus.currentDate);

    const weekContainer = document.createElement('div');
    weekContainer.classList.add('week-container', 'list-group', 'list-group-flush', 'participants-list');

    card.appendChild(header);
    card.appendChild(weekContainer);
    showHolidayWarning(card, dailyStatus.holidayWarning);

    // Add companions container after week container
    const companionsContainer = document.createElement('div');
    companionsContainer.classList.add('companions-display');
    companionsContainer.id = 'companions-display';
    card.appendChild(companionsContainer);

    return card;
}



function render_alertsContainer(dailyStatus) {
    const container = document.createElement('div');
    container.id = 'alerts-container';
    const cancelled = dailyStatus.stateReason === REASON_TYPES.MANUAL_OVERRIDE && !dailyStatus.isWalkingBusDay;
    container.innerHTML = `
        <div id="walkingbus-alert" class="alert ${cancelled ? 'alert-danger' : 'alert-info'}" role="status">
            <i class="fas ${cancelled ? 'fa-triangle-exclamation' : 'fa-info-circle'}"></i>
            <span id="walkingbus-reason"></span>
        </div>
        <div id="note-alert" class="alert alert-warning" role="status">
            <i class="fas fa-sticky-note"></i>
            <div><strong>Notiz für ${new Date(dailyStatus.currentDate).toLocaleDateString('de-DE', {weekday: 'long', timeZone: 'UTC'})}</strong>
            <div id="walkingbus-note"></div></div>
        </div>`;
    return container;
}


function render_stationCard(station, dailyStatus) {
    const isTimePassedForToday = isCurrentDay(dailyStatus.currentDate) &&
                                dailyStatus.schedule?.end &&
                                checkTimePassed(dailyStatus.schedule.end);

    const effectiveWalkingBusDay = dailyStatus.isWalkingBusDay && !isTimePassedForToday;

    const card = document.createElement('div');
    card.classList.add('station-card');
    card.dataset.stationId = station.id;

    // Station Header
    const header = render_stationHeader(station, dailyStatus);
    card.appendChild(header);

    // Participants List
    const participantsList = document.createElement('ul');
    participantsList.classList.add('list-group', 'list-group-flush', 'participants-list');
    participantsList.dataset.stationId = station.id;

    station.participants.forEach(participant => {
        const participantElement = render_participantItem(participant, dailyStatus, isTimePassedForToday);
        participantsList.appendChild(participantElement);
    });

    card.appendChild(participantsList);
    return card;
}



function render_stationHeader(station, dailyStatus) {
    const header = document.createElement('div');
    header.classList.add('station-header');

    // Calculate stats before rendering
    const participants = station.participants;
    const totalParticipants = participants.length;
    const activeParticipants = participants.filter(p => dailyStatus.participantStates[p.id]).length;

    header.innerHTML = `
        <h5 class="mb-0">
            <div class="station-title">
                <i class="station-marker fas fa-bus-simple" role="img" aria-label="Station"></i>
                <span class="station-name">${station.name}</span>
            </div>
            <div class="d-flex align-items-center">
                ${station.arrival_time ?
                    `<span class="badge info-badge time-badge" data-station-id="${station.id}">
                        ${dashboardIcon('clock')}
                        ${dashboardIcon('person')}
                        <span>${station.arrival_time}</span>
                    </span>`
                    : ''}
                <span class="badge info-badge" id="stats-station-${station.id}">
                    ${activeParticipants} / ${totalParticipants}
                </span>
            </div>
        </h5>
    `;
    return header;
}


// Die Anleitung bekommt dieselbe Zeile, aber keine Teilnehmer-ID und keine Live-Aktionen.
function createParticipantRow(name) {
    const item = document.createElement('li');
    item.classList.add(
        'list-group-item',
        'd-flex',
        'justify-content-between',
        'align-items-center',
        'participant-item'
    );

    // Name with icon
    const nameSpan = document.createElement('button');
    nameSpan.type = 'button';
    nameSpan.className = 'participant-name';

    const icon = document.createElement('i');
    icon.classList.add('traffic-light');
    nameSpan.appendChild(icon);
    const label = document.createElement('span');
    label.className = 'participant-label';
    label.textContent = name;
    nameSpan.appendChild(label);

    // Buttons container
    const buttonContainer = document.createElement('div');
    buttonContainer.classList.add('d-flex', 'align-items-center', 'flex-shrink-0');

    // Status button
    const statusButton = document.createElement('button');
    statusButton.classList.add('btn', 'btn-sm', 'rounded-pill', 'status-button');
    statusButton.type = 'button';

    // Calendar button
    const calendarButton = document.createElement('button');
    calendarButton.classList.add('calendar-btn');
    calendarButton.setAttribute('aria-label', `Kalender für ${name}`);
    calendarButton.innerHTML = `
        <svg viewBox="0 0 24 24" aria-hidden="true">
            <rect x="3" y="5" width="18" height="16" rx="3"/>
            <path d="M7.5 3v4m9-4v4M3 10h18m-13 4h.2m3.8 0h.2m3.8 0h.2M8 17.5h.2m3.8 0h.2"/>
        </svg>`;
    calendarButton.type = 'button';

    buttonContainer.appendChild(statusButton);
    buttonContainer.appendChild(calendarButton);

    item.appendChild(nameSpan);
    item.appendChild(buttonContainer);

    return {item, arrival: nameSpan, status: statusButton, calendar: calendarButton};
}

function render_participantItem(participant, dailyStatus) {
    const {item, arrival, status, calendar} = createParticipantRow(participant.name);
    item.dataset.participantId = participant.id;
    arrival.onclick = () => toggleAttendance(participant.id);
    status.onclick = () => toggleParticipation(participant.id);
    calendar.onclick = (event) => {
        event.stopPropagation();
        openCalendar(participant.id);
    };

    const state = calculateParticipantStatusState(participant.id, dailyStatus);
    updateParticipantStatusUI(item, state);

    return item;
}


function render_WeekOverview(weekData, selectedDate) {
    // Create main week element
    const weekElement = document.createElement('div');
    weekElement.className = 'week d-flex justify-content-between';

    // Ensure valid selectedDate
    const currentSelectedDate = selectedDate || live.snapshot.today;

    // Render each day
    weekData.forEach(dayData => {
        const dayElement = render_WeekDay(dayData, currentSelectedDate);
        weekElement.appendChild(dayElement);
    });

    // Add click handling
    weekElement.addEventListener('click', render_handleDayClick);

    // Return the DOM node instead of handling insertion
    return weekElement;
}

function render_WeekDay(dayData, selectedDate) {
    const wrapper = document.createElement('div');
    wrapper.className = `calendar-day-wrapper ${dayData.date === selectedDate ? 'selected-day' : ''}`;

    const dayElement = document.createElement('button');
    dayElement.type = 'button';
    dayElement.setAttribute('aria-pressed', dayData.date === selectedDate);
    dayElement.className = 'calendar-day';
    dayElement.dataset.date = dayData.date;

    // Apply status classes
    render_applyDayStatus(dayElement, dayData);

    // Add indicators if needed
    render_addDayIndicators(dayElement, dayData);

    // Add day label
    const labelDiv = document.createElement('span');
    labelDiv.className = 'day-label';
    labelDiv.textContent = render_getDayLabel(dayData.date);
    dayElement.appendChild(labelDiv);
    const symbol = document.createElement('i');
    const cancelled = dayElement.classList.contains('day-red');
    symbol.className = 'day-state fas ' + (dayData.is_active ? 'fa-check' : cancelled ? 'fa-xmark' : 'fa-minus');
    const state = dayData.reason_type === REASON_TYPES.TIME_PASSED ? 'Fahrt beendet' :
        dayData.is_active ? 'Findet statt' : cancelled ? 'Abgesagt' : 'Kein Bus';
    const hints = Array.from(dayElement.querySelectorAll('[title]'), badge => badge.title);
    dayElement.setAttribute('aria-label', [labelDiv.textContent, state, ...hints].join(', '));
    dayElement.appendChild(symbol);

    wrapper.appendChild(dayElement);
    return wrapper;
}

function render_applyDayStatus(dayElement, dayData) {
    const baseClasses = ['calendar-day'];

    // Map state to visual class
    const stateClassMap = {
        [WALKING_BUS_STATES.SCHEDULED]: 'day-green',
        [WALKING_BUS_STATES.HOLIDAY]: 'day-gray',
        [WALKING_BUS_STATES.OVERRIDE]: 'day-red',
        [WALKING_BUS_STATES.TIME_PASSED]: 'day-gray'
    };

    // Determine current state
    let currentState;
    if (dayData.is_today && dayData.reason_type === 'TIME_PASSED') {
        currentState = WALKING_BUS_STATES.TIME_PASSED;
    } else if (dayData.reason_type === 'HOLIDAY') {
        currentState = WALKING_BUS_STATES.HOLIDAY;
    } else if (dayData.reason_type === 'MANUAL_OVERRIDE') {
        // Manual override can be activating (green) or deactivating (red)
        currentState = dayData.is_active ? WALKING_BUS_STATES.SCHEDULED : WALKING_BUS_STATES.OVERRIDE;
    } else if (dayData.is_active) {
        currentState = WALKING_BUS_STATES.SCHEDULED;
    } else {
        currentState = WALKING_BUS_STATES.HOLIDAY; // Default to holiday style for inactive days
    }

    // Apply state class
    baseClasses.push(stateClassMap[currentState]);

    // Add today marker if applicable
    if (dayData.is_today) {
        baseClasses.push('day-today');
    }

    dayElement.className = baseClasses.join(' ');
}

function render_addDayIndicators(dayElement, dayData) {
    if ((dayData.has_override && dayData.reason_type !== REASON_TYPES.TIME_PASSED) ||
        dayData.reason_type === REASON_TYPES.HOLIDAY) {
        const overrideIcon = document.createElement('i');
        overrideIcon.className = 'fa-solid fa-triangle-exclamation override-icon';
        overrideIcon.title = dayData.reason?.short_reason || dayData.reason || 'Abweichender Fahrplan';
        dayElement.appendChild(overrideIcon);
    }

    if (dayData.has_note) {
        const noteIcon = document.createElement('i');
        noteIcon.className = 'fa-solid fa-note-sticky note-icon';
        noteIcon.title = 'Notiz vorhanden';
        dayElement.appendChild(noteIcon);
    }

    // Add companions warning icon if not enough companions (only if minCompanions > 0)
    if (dayData.companions_warning && dayData.min_companions > 0) {
        const warningIcon = document.createElement('i');
        warningIcon.className = 'fas fa-user-tie companions-warning-icon';
        warningIcon.title = `Zu wenig Begleiter (${dayData.companions_count}/${dayData.min_companions})`;
        dayElement.appendChild(warningIcon);
    }
}

function render_getDayLabel(dateStr) {
    const days = ['So', 'Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa'];
    const date = new Date(dateStr);
    return days[date.getUTCDay()];
}

function render_handleDayClick(event) {

    const wrapper = event.target.closest('.calendar-day-wrapper');
    if (!wrapper) return;

    const dateStr = wrapper.querySelector('.calendar-day').dataset.date;
    selectDay(dateStr);
}



function formatServerDate(date) {
    const day = String(date.getUTCDate()).padStart(2, '0');
    const month = String(date.getUTCMonth() + 1).padStart(2, '0');

    return `${day}.${month}.`;
}


function updateTimeIcons(dailyStatus) {
    // Serverzeit, Stationszeit und Fahrtende werden als HH:MM verglichen.
    const now = serverTime.slice(0, 5);
    const end = dailyStatus.schedule?.end;
    const underway = isCurrentDay(dailyStatus.currentDate) && end && now < end;
    document.querySelectorAll('.time-badge').forEach(badge => {
        const arrival = badge.querySelector('span').textContent;
        badge.classList.toggle('walking', Boolean(underway && now >= arrival));
    });
}

function renderCalendar(calendarData) {
    console.log('[CALENDAR] Starting calendar render');

    if (!calendarData?.length) {
        console.error('[CALENDAR] No calendar data available');
        return;
    }

    const calendar = document.getElementById('calendar');
    calendar.innerHTML = '';

    // Build calendar structure
    showHolidayWarning(calendar, calendarData[0].holidayWarning);
    calendar_renderHeader(calendar);

    const calendarBounds = new Date(calendarData[0].date);
    const range = new Intl.DateTimeFormat('de-DE', {day: 'numeric', month: 'short', timeZone: 'UTC'});
    document.getElementById('calendar-range').textContent =
        range.format(calendarBounds) + ' – ' + range.format(new Date(calendarData[calendarData.length - 1].date));

    calendar_renderContent(calendar, calendarBounds, {
        calendarData,
        currentParticipantId
    });
    updateCalendarLock();
}

function calendar_renderHeader(calendar) {
    const weekdayHeader = document.createElement('div');
    weekdayHeader.className = 'week';

    ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'].forEach(day => {
        const dayHeader = document.createElement('div');
        dayHeader.className = 'calendar-day-header';
        dayHeader.textContent = day;
        weekdayHeader.appendChild(dayHeader);
    });

    calendar.appendChild(weekdayHeader);
}

function calendar_renderContent(calendar, startOfWeek, config) {


    for (let weekIndex = 0; weekIndex < 4; weekIndex++) {
        const weekDiv = document.createElement('div');
        weekDiv.className = 'week';

        calendar_renderWeek(weekDiv, weekIndex, startOfWeek, config);
        calendar.appendChild(weekDiv);
    }
}

function calendar_renderWeek(weekDiv, weekIndex, startOfWeek, config) {
    const { calendarData, currentParticipantId } = config;

    for (let dayIndex = 0; dayIndex < 7; dayIndex++) {
        const currentDate = new Date(startOfWeek);
        currentDate.setUTCDate(startOfWeek.getUTCDate() + (weekIndex * 7) + dayIndex);
        const dateStr = currentDate.toISOString().split('T')[0];

        const dayDiv = calendar_createDayElement(
            dateStr,
            currentDate,
            calendarData,
            currentParticipantId
        );

        weekDiv.appendChild(dayDiv);
    }
}

function calendar_createDayElement(dateStr, currentDate, calendarData, currentParticipantId) {
    const dayDiv = document.createElement('button');
    dayDiv.type = 'button';
    dayDiv.className = 'calendar-day';
    dayDiv.dataset.date = dateStr;
    dayDiv.textContent = currentDate.getUTCDate();

    const dayData = calendarData.find(d => d.date === dateStr);
    if (!dayData) {
        dayDiv.disabled = true;
        return dayDiv;
    }
    calendar_applyDayStyles(dayDiv, dayData, dateStr, currentParticipantId);
    return dayDiv;
}

function calendar_applyDayStyles(dayDiv, dayData, dateStr, currentParticipantId) {
    const shouldDisableDay = !dayData.is_schedule_day || dayData.is_past;

    dayDiv.disabled = shouldDisableDay;
    dayDiv.setAttribute('aria-label', dateStr.split('-').reverse().join('.'));
    if (shouldDisableDay) {
        dayDiv.classList.add('day-gray');
    } else {
        dayDiv.setAttribute('aria-pressed', dayData.status);
        dayDiv.classList.add(dayData.status ? 'day-green' : 'day-red');
        dayDiv.onclick = () => live.save(currentParticipantId, 'calendar', {
            date: dateStr, status: !dayData.status, version: dayData.version
        });
    }

    if (dayData.is_today) {
        dayDiv.classList.add('day-today');
    }
}


// Helper function for alerts update
function updateAlerts(dailyStatus) {
    const walkingbusAlert = document.getElementById('walkingbus-alert');
    const walkingbusReason = document.getElementById('walkingbus-reason');
    const noteAlert = document.getElementById('note-alert');
    const walkingbusNote = document.getElementById('walkingbus-note');

    if (walkingbusAlert && walkingbusReason) {
        const notice = busNotice(dailyStatus);
        walkingbusReason.textContent = notice;
        walkingbusAlert.classList.toggle('d-none', !notice);
    }

    if (noteAlert && walkingbusNote) {
        const hasNote = dailyStatus.note && dailyStatus.note.trim() !== '';
        noteAlert.classList.toggle('d-none', !hasNote);
        if (hasNote) {
            walkingbusNote.textContent = dailyStatus.note;
        }
    }
}



function initializeSizeControls() {
    const slider = document.getElementById('fontSizeSlider');
    const stations = document.getElementById('stations');
    if (!slider) return;

    function applyScale() {
        const scale = slider.valueAsNumber;
        document.documentElement.style.setProperty('--base-scale', scale);
        stations.classList.toggle('compact-view', scale <= 1.05);
        slider.setAttribute('aria-valuetext', Math.round(scale * 100) + ' Prozent');
        const fill = (scale - slider.min) / (slider.max - slider.min);
        slider.style.setProperty('--fill', fill * 100 + '%');
    }

    slider.value = localStorage.getItem('cardScale') || 1;
    applyScale();
    function saveScale() {
        applyScale();
        localStorage.setItem('cardScale', slider.value);
    }
    slider.addEventListener('input', saveScale);
    slider.addEventListener('change', saveScale);
}

function weatherAmount(value) {
    return value > 0 && value < .01 ? '<0,01' : value.toFixed(2).replace('.', ',');
}

// Erstansicht und Live-Aktualisierung verwenden dieselbe Darstellung.
function renderWeather(header, data, date) {
    globalThis.walkingScene?.render(date, data);
    const toggle = header.querySelector('#weather-toggle');
    const info = header.querySelector('#weather-info');
    const image = header.querySelector('.weather-icon');
    const detail = header.querySelector('#weather-detail');
    if (!data?.icon || data.precipitation == null) {
        image.hidden = true;
        info.textContent = 'Keine Wetterdaten';
        toggle.disabled = true;
        toggle.ariaLabel = 'Keine Wetterdaten';
        toggle.ariaExpanded = 'false';
        detail.hidden = true;
        return;
    }
    const {precipitation, snow, start, end, calculation_type: source} = data;
    const updated = data.last_updated && new Date(data.last_updated).toLocaleString('de-DE', {
        day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', timeZone: live.snapshot?.timezone
    });
    if (data.stale) {
        image.hidden = true;
        toggle.disabled = false;
        info.textContent = 'Wetter veraltet';
        toggle.ariaLabel = 'Wetter veraltet. Wetterdetails';
        detail.textContent = updated ? 'Letzter Wetterstand vom ' + updated + ' Uhr.' : 'Zeitpunkt der Wetterdaten unbekannt.';
        return;
    }
    const started = isCurrentDay(date) && start && serverTime.slice(0, 5) >= start;
    const pop = started ? Number(precipitation > 0) : data.pop;
    const percent = pop == null ? '–' : Math.round(pop * 100) + '%';
    const kind = data.precipitation_type || 'rain';
    const symbol = {snow: 'snow', mixed: 'sleet'}[kind] || 'drop';
    const label = {snow: 'Schnee', mixed: 'Regen und Schnee'}[kind] || 'Regen';
    const amount = weatherAmount(precipitation);
    image.src = `/static/icons/weather/${data.icon}.svg`;
    image.hidden = false;
    toggle.disabled = false;
    info.innerHTML = `
        ${dashboardIcon(symbol)}
        <span>${percent}</span>
        <span>${source?.includes('daily') ? '≈' : ''}${amount}mm</span>
    `;
    toggle.ariaLabel = `${label}, ${percent}, ${amount} mm. Wetterdetails`;
    const resolution = {
        minutely: 'Minutenprognose',
        '15min': '15-Minuten-Prognose, anteilig',
        hourly: 'Stundenprognose, anteilig',
        combined: 'Kombinierte Prognose',
        'combined-daily': 'Prognose mit anteiligen Tageswerten',
        daily: 'Grobe Schätzung aus dem Tageswert'
    }[source] || 'Prognose';
    const lines = [start && end ? `${start}–${end} Uhr · ${resolution}` : resolution];
    if (kind === 'mixed' && snow != null) {
        lines.push(`Regen ${weatherAmount(precipitation - snow)} mm · Schnee ${weatherAmount(snow)} mm`);
    } else {
        lines.push(`${label} ${amount} mm`);
    }
    if (kind !== 'rain') {
        lines.push('Schneemenge als Wasseräquivalent.');
        if (source === 'minutely' || source === 'combined') {
            lines.push('Schneeanteil aus der Wetterprognose geschätzt.');
        }
    }
    if (started || (source === 'minutely' && isCurrentDay(date))) {
        lines.push(precipitation > 0 ? 'Niederschlag vorhergesagt.' : 'Kein Niederschlag vorhergesagt.');
    } else if (source === 'daily') {
        lines.push('Die Wahrscheinlichkeit gilt für den ganzen Tag.');
    } else {
        lines.push('Höchstes Niederschlagsrisiko im Zeitfenster.');
    }
    if (updated) lines.push('Stand ' + updated);
    detail.textContent = lines.join('\n');
}

async function updateWeatherDisplay() {
    try {
        const snapshot = live.snapshot;
        const forecasts = await live.request('/api/weather/get-calculations');
        if (snapshot !== live.snapshot) return;
        for (const [date, day] of Object.entries(snapshot.days)) {
            day.weather = forecasts[date];
        }
        const forecast = forecasts[globalDailyStatus.currentDate];
        renderWeather(document.querySelector('.summary-header'), forecast?.data, globalDailyStatus.currentDate);
    } catch (error) {
        console.error('[WEATHER] Error:', error);
    }
}

function setupGuide() {
    const guide = document.getElementById('guide');
    const menu = document.getElementById('app-menu');
    const back = document.getElementById('guide-back');
    const next = document.getElementById('guide-next');
    const steps = [
        {
            state: PARTICIPANT_STATES.ACTIVE,
            title: 'Grün heißt angemeldet',
            text: 'Mia läuft am ausgewählten Tag mit. Tippe auf den Haken rechts, um sie abzumelden.'
        },
        {
            state: PARTICIPANT_STATES.INACTIVE,
            title: 'Rot heißt abgemeldet',
            text: 'Mia läuft nicht mit. Tippe auf das Kreuz rechts, um sie wieder anzumelden.'
        },
        {
            state: PARTICIPANT_STATES.ACTIVE,
            title: 'Ankunft bestätigen',
            text: 'Als Begleiter tippst du auf das Männchen oder den Namen, sobald Mia da ist. Das geht nur für heute.'
        },
        {
            state: PARTICIPANT_STATES.ATTENDING,
            title: 'Blau heißt angekommen',
            text: 'Der blaue Haken und der Rahmen zeigen, dass Mia in den Bus „eingestiegen“ ist. Ein weiterer Tipp auf ihren Namen macht das rückgängig.'
        }
    ];
    let step;
    const {item, arrival, status, calendar} = createParticipantRow('Mia');
    calendar.disabled = true;
    status.onclick = () => showStep(step + 1);
    arrival.onclick = () => showStep(step === 2 ? 3 : 2);

    function showStep(index) {
        step = index;
        const {state, title, text} = steps[index];
        const done = index === steps.length - 1;
        updateParticipantStatusUI(item, state, true);
        item.classList.toggle('arrival-confirmed', done);
        status.disabled = index >= 2;
        arrival.disabled = !status.disabled;
        arrival.setAttribute('aria-label', done ? 'Mias Ankunft zurücknehmen' : 'Mias Ankunft bestätigen');
        document.getElementById('guide-progress').textContent = (index + 1) + ' von ' + steps.length;
        document.getElementById('guide-heading').textContent = title;
        document.getElementById('guide-instruction').textContent = text;
        back.disabled = index === 0;
        next.textContent = done ? 'Fertig' : 'Weiter';
        if (guide.open) (done ? next : status.disabled ? arrival : status).focus({preventScroll: true});
    }

    function start() {
        if (guide.open) return;
        document.getElementById('guide-example').replaceChildren(item);
        showStep(0);
        guide.showModal();
    }

    document.getElementById('guide-close').onclick = () => guide.close();
    back.onclick = () => showStep(step - 1);
    next.onclick = () => step === steps.length - 1 ? guide.close() : showStep(step + 1);
    guide.addEventListener('close', () => {
        item.remove();
        document.querySelector('.menu-trigger').focus({preventScroll: true});
    });
    document.getElementById('open-guide').addEventListener('click', event => {
        if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
        event.preventDefault();
        menu.addEventListener('hidden.bs.offcanvas', start, {once: true});
        bootstrap.Offcanvas.getInstance(menu).hide();
    });
    // Von einer Unterseite aus nur beim angeforderten Aufruf starten.
    if (location.hash === '#anleitung') {
        history.replaceState(history.state, '', location.pathname + location.search);
        start();
    }
}
