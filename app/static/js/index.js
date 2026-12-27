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
    ACTIVE: 'ACTIVE',
    HOLIDAY: 'HOLIDAY',
    WEEKEND: 'WEEKEND',
    TIME_PASSED: 'TIME_PASSED',
    MANUAL_OVERRIDE: 'MANUAL_OVERRIDE',
    INACTIVE_WEEKDAY: 'INACTIVE_WEEKDAY',
    NO_SCHEDULE: 'NO_SCHEDULE'
};


const isCurrentDay = date => date === live.snapshot?.today;
const checkTimePassed = end => Boolean(end && serverTime > end + ':00');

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

function createReasonMap(stateReason, holidayData, isWalkingBusDay, scheduleData, reason) {
    const validatedWalkingBusDay = isWalkingBusDay ?? false;

    if (stateReason === REASON_TYPES.HOLIDAY && holidayData) {
        return `Heute findet kein Walking Bus statt.\n${holidayData.name}`;
    }

    if (stateReason === REASON_TYPES.MANUAL_OVERRIDE) {
        if (validatedWalkingBusDay) {
            return `Heute findet der Walking Bus statt.\n${reason}`;
        } else {
            return `Heute findet kein Walking Bus statt.\n${reason}`;
        }
    }

    console.log('[REASON] Creating reason map with:', {
        stateReason,
        isWalkingBusDay: validatedWalkingBusDay,
        timePassed: scheduleData ? checkTimePassed(scheduleData.end) : false
    });

    if (stateReason === REASON_TYPES.TIME_PASSED ||
        (validatedWalkingBusDay && scheduleData && checkTimePassed(scheduleData.end))) {
        return 'Der Walking Bus hat heute bereits stattgefunden.';
    }

    const reasonMap = {
        [REASON_TYPES.ACTIVE]: '',
        [REASON_TYPES.HOLIDAY]: 'Es sind Ferien.',
        [REASON_TYPES.WEEKEND]: 'Am Wochenende findet kein Walking Bus statt.',
        [REASON_TYPES.TIME_PASSED]: 'Der Walking Bus hat heute bereits stattgefunden.',
        [REASON_TYPES.MANUAL_OVERRIDE]: 'Manuell deaktiviert.',
        [REASON_TYPES.INACTIVE_WEEKDAY]: 'An diesem Tag findet kein Walking Bus statt.',
        [REASON_TYPES.NO_SCHEDULE]: 'Keine Planung angelegt.'
    };

    return reasonMap[stateReason] || 'Kein Walking Bus';
}


let calendarRequest = 0;
let openDays;
let pwaInitialized = false;
let serverTime;

function storeToday(snapshot) {
    // The offline page only needs today's visible list, never tokens or notes.
    try {
        const day = snapshot.days[snapshot.today];
        localStorage.setItem('walkingBusToday', JSON.stringify({
            owner: snapshot.owner, date: snapshot.today, timezone: snapshot.timezone,
            stations: snapshot.stations.map(station => ({
                name: station.name, arrival: station.arrival_time,
                people: station.participants.map(p => ({
                    name: p.name, active: day.isWalkingBusDay && day.participantStates[p.id],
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
        document.querySelectorAll('.participant-item').forEach(updateRowLock);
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
    globalDailyStatus = {
        ...day, reason_type: day.stateReason,
        reason: createReasonMap(day.stateReason, day.holidayData, day.isWalkingBusDay,
                                isCurrentDay(date) ? day.schedule : null, day.reason)
    };
    window.appState = {stations, participants: createParticipantMap(stations),
                       currentDate: date, weekOverview: week};
    renderFullView(stations, globalDailyStatus, week);
    updateLocks();
}

const live = new LiveState({
    unavailable: showLoadError,
    indicate(state, participantId) {
        const icon = document.querySelector('.connection-indicator');
        const spinner = state === 'saving' || state === 'reconnecting';
        icon.className = 'fas connection-indicator ' + (spinner ? 'fa-spinner ' : 'fa-circle ') + state;
        updateLocks(participantId);
        if (participantId === undefined) updateStationProgress();
        if (state === 'disconnected') calendarRequest++;
    },
    render(snapshot) {
        const previous = window.appState?.currentDate;
        const selected = snapshot.days[previous] ? previous : snapshot.today;
        serverTime = snapshot.time;
        showDay(selected);
        storeToday(snapshot);
        clearTimeout(initialLoadTimer);
        document.getElementById('load-error').hidden = true;
        document.getElementById('saved-today').replaceChildren();
        document.getElementById('loading-overlay').style.display = 'none';
        if (!pwaInitialized) {
            pwaInitialized = true;
            window.PWAManager.check().catch(console.warn);
            navigator.serviceWorker?.register('/offline-worker.js').catch(console.warn);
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
            if (!arrived && state === PARTICIPANT_STATES.ATTENDING) {
                row.classList.add('arrival-confirmed');
            }
            updateAttendanceCount();
            updateStationProgress(true);
            updateRowLock(row);
            if (wasRegistered !== event.status_today) {
                updateStationStats(window.appState.participants.get(id).stationId);
                updateTotalStats();
            }
        }
    },
    clock(time) {
        serverTime = time;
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
    initializeSizeControls();
    setupModalHandling();
    retryLoad.onclick = () => {
        retryLoad.disabled = true;
        live.connect();
        setTimeout(() => { retryLoad.disabled = false; }, 1500);
    };
    live.start();
});

function selectDay(date) {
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
    if (!dailyStatus) {
        hideCompanions();
        return;
    }

    // Check if Walking Bus is actually taking place on this day
    const reasonType = dailyStatus.reason_type || dailyStatus.stateReason;
    // Walking Bus is active if:
    // 1. Regular active day (ACTIVE)
    // 2. Manual override that activates the bus (MANUAL_OVERRIDE + isWalkingBusDay = true)
    const isWalkingBusActive = dailyStatus.isWalkingBusDay &&
        (reasonType === 'ACTIVE' || reasonType === 'MANUAL_OVERRIDE');

    if (!isWalkingBusActive) {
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

function displayCompanions(companions, minCompanions, showAttendance) {
    const companionsDisplay = document.getElementById('companions-display');
    companionsDisplay.classList.add('has-companions');

    // Create companions info
    const companionsInfo = document.createElement('div');
    companionsInfo.className = 'companions-info';

    const icon = document.createElement('i');
    icon.className = 'fas fa-user-tie companions-icon';

    const companionsList = document.createElement('div');
    companionsList.className = 'companions-list';

    // Add existing companions
    companions.forEach((companion, index) => {
        const companionSpan = document.createElement('span');
        companionSpan.className = 'companion-name';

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
            badge.append(arrows, label, companion.name);
            companionSpan.append(badge);
        } else {
            companionSpan.textContent = companion.name;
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
function updateParticipantStatusUI(participantElement, state) {

    const icon = participantElement.querySelector('.traffic-light');
    const button = participantElement.querySelector('.status-button');
    const arrival = participantElement.querySelector('.participant-name');
    const present = state === PARTICIPANT_STATES.ATTENDING;
    const registered = present || state === PARTICIPANT_STATES.ACTIVE;
    button.setAttribute('aria-label', `${arrival.textContent} ${registered ? 'abmelden' : 'anmelden'}`);
    arrival.setAttribute('aria-pressed', present);
    arrival.title = registered && isCurrentDay(globalDailyStatus.currentDate)
        ? (present ? 'Ankunft zurücknehmen' : 'Ankunft bestätigen') : arrival.textContent;
    if (!present) participantElement.classList.remove('arrival-confirmed');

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
            icon.className = present ? 'fas fa-check traffic-light icon-attending' : 'fas fa-walking traffic-light icon-active';
            button.className = 'btn btn-sm rounded-pill status-button btn-outline-success';
            button.innerHTML = '<i class="fas fa-check"></i>';
            button.disabled = false;
            break;

        case PARTICIPANT_STATES.INACTIVE:
            participantElement.classList.add('participant-status-inactive');
            icon.className = 'fas fa-person traffic-light icon-inactive';
            button.className = 'btn btn-sm rounded-pill status-button btn-outline-danger';
            button.innerHTML = '<i class="fas fa-times"></i>';
            button.disabled = false;
            break;

        case PARTICIPANT_STATES.DISABLED:
            participantElement.classList.add('participant-status-disabled');
            icon.className = 'fas fa-person traffic-light icon-disabled';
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
    updateAlerts(dailyStatus.isWalkingBusDay, dailyStatus);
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



function updateStationProgress(animate = false) {
    const day = globalDailyStatus;
    const active = live.state === 'connected' && day?.isWalkingBusDay &&
        isCurrentDay(day.currentDate) && !checkTimePassed(day.schedule?.end);

    // Nur Stationen mit mindestens einer Anmeldung können startklar sein.
    for (const card of document.querySelectorAll('#stations .station-card[data-station-id]')) {
        const waiting = active && card.querySelector('.participant-status-active');
        const ready = active && !waiting && card.querySelector('.participant-status-attending');

        const header = card.querySelector('.station-header');
        const progress = ready ? 'ready' : 'default';
        if (header.dataset.progress === progress) continue;

        header.dataset.progress = progress;
        header.classList.toggle('station-completed', animate && progress === 'ready');
        const icon = header.querySelector('.station-marker');
        icon.className = 'station-marker fas me-2 ' + (ready ? 'fa-check' : 'fa-bus-simple');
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
    const allParticipants = document.querySelectorAll('.participant-item');
    const totalParticipants = allParticipants.length;
    const activeParticipants = Array.from(allParticipants)
        .filter(p => p.classList.contains('participant-status-active') || p.classList.contains('participant-status-attending')).length;

    const totalStats = document.getElementById('stats-total');
    if (totalStats) {
        totalStats.textContent = `${activeParticipants} / ${totalParticipants}`;
    }
}


function render_summaryCard(dailyStatus, statsTotal) {
    const card = document.createElement('div');
    card.classList.add('station-card');
    card.id = 'summary-card';

    const header = document.createElement('div');
    header.classList.add('station-header', 'summary-header');

    // Update validation to match the WeatherCalculation model structure
    const hasValidWeather = dailyStatus.weather?.data?.icon &&
                           dailyStatus.weather.data.pop !== undefined &&
                           dailyStatus.weather.data.precipitation !== undefined;

    header.innerHTML = `
        <h5 class="d-flex justify-content-between align-items-center mb-0">
            <span>${formatServerDate(new Date(dailyStatus.currentDate))}</span>
            <div class="d-flex align-items-center gap-2">
                ${hasValidWeather ? `
                    <img src="/static/icons/weather/${dailyStatus.weather.data.icon}.svg"
                         alt="Weather icon"
                         class="weather-icon">
                    <span class="badge bg-light text-dark" id="weather-info">
                        <span>${Math.round(dailyStatus.weather.data.pop * 100)}%</span>
                        <span>${Number(dailyStatus.weather.data.precipitation).toFixed(2)}mm</span>
                    </span>
                ` : `
                    <img alt="" class="weather-icon" style="display:none">
                    <span class="badge bg-secondary text-light" id="weather-info">
                        Keine Wetter-Daten
                    </span>
                `}
                <span class="badge bg-light text-dark" id="stats-total">${statsTotal}</span>
            </div>
        </h5>
    `;

    const weekContainer = document.createElement('div');
    weekContainer.classList.add('week-container', 'list-group', 'list-group-flush', 'participants-list');

    card.appendChild(header);
    card.appendChild(weekContainer);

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
    const cancelled = dailyStatus.reason_type === REASON_TYPES.MANUAL_OVERRIDE && !dailyStatus.isWalkingBusDay;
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
                <i class="station-marker fas fa-bus-simple me-2" role="img" aria-label="Station"></i>
                <span class="station-name">${station.name}</span>
            </div>
            <div class="d-flex align-items-center gap-2">
                ${station.arrival_time ?
                    `<span class="badge bg-light text-dark time-badge" data-station-id="${station.id}">
                        <i class="fas fa-clock"></i>
                        <span class="ms-1">${station.arrival_time}</span>
                    </span>`
                    : ''}
                <span class="badge bg-light text-dark" id="stats-station-${station.id}">
                    ${activeParticipants} / ${totalParticipants}
                </span>
            </div>
        </h5>
    `;
    return header;
}


function render_participantItem(participant, dailyStatus) {
    const item = document.createElement('li');
    item.classList.add(
        'list-group-item',
        'py-1',
        'd-flex',
        'justify-content-between',
        'align-items-center',
        'participant-item'
    );
    item.dataset.participantId = participant.id;

    // Name with icon
    const nameSpan = document.createElement('button');
    nameSpan.type = 'button';
    nameSpan.onclick = () => toggleAttendance(participant.id);
    nameSpan.className = 'participant-name';

    const icon = document.createElement('i');
    icon.classList.add('fas', 'traffic-light');
    nameSpan.appendChild(icon);
    const label = document.createElement('span');
    label.className = 'text-truncate';
    label.textContent = participant.name;
    nameSpan.appendChild(label);

    // Buttons container
    const buttonContainer = document.createElement('div');
    buttonContainer.classList.add('d-flex', 'align-items-center');

    // Status button
    const statusButton = document.createElement('button');
    statusButton.classList.add('btn', 'btn-sm', 'rounded-pill', 'status-button');
    statusButton.onclick = (e) => {
        e.preventDefault();
        toggleParticipation(participant.id);
    };

    // Calendar button
    const calendarButton = document.createElement('button');
    calendarButton.classList.add('calendar-btn');
    calendarButton.setAttribute('aria-label', `Kalender für ${participant.name}`);
    calendarButton.innerHTML = '<i class="fas fa-calendar-alt"></i>';
    calendarButton.onclick = (e) => {
        e.stopPropagation();
        openCalendar(participant.id);
    };

    buttonContainer.appendChild(statusButton);
    buttonContainer.appendChild(calendarButton);

    item.appendChild(nameSpan);
    item.appendChild(buttonContainer);

    // Apply initial status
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
    const state = dayData.is_active ? 'Findet statt' : cancelled ? 'Abgesagt' : 'Kein Bus';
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
    if (dayData.has_override || dayData.reason_type === 'HOLIDAY') {
        const overrideIcon = document.createElement('i');
        overrideIcon.className = 'fa-solid fa-triangle-exclamation override-icon';
        overrideIcon.title = dayData.reason || 'Abweichender Fahrplan';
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
    const [hour, minute] = serverTime.split(':').map(Number);
    const currentTime = hour * 60 + minute;

    // Force comparison with actual today's date, regardless of selection
    const isToday = isCurrentDay(dailyStatus.currentDate);

    document.querySelectorAll('.time-badge').forEach(badge => {
        const timeText = badge.querySelector('span').textContent;
        const [hours, minutes] = timeText.split(':');
        const arrivalTime = parseInt(hours) * 60 + parseInt(minutes);
        const icon = badge.querySelector('i');

        // Only show walking animation if it's actually today
        if (isToday && dailyStatus.schedule?.end) {
            const [endHours, endMinutes] = dailyStatus.schedule.end.split(':');
            const scheduleEnd = parseInt(endHours) * 60 + parseInt(endMinutes);

            if (currentTime >= arrivalTime && currentTime < scheduleEnd) {
                icon.className = 'fas fa-person-walking fa-beat-fade';
            } else {
                icon.className = 'fas fa-clock';
            }
        } else {
            icon.className = 'fas fa-clock';
        }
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
function updateAlerts(isWalkingBusDay, dailyStatus) {
    const walkingbusAlert = document.getElementById('walkingbus-alert');
    const walkingbusReason = document.getElementById('walkingbus-reason');
    const noteAlert = document.getElementById('note-alert');
    const walkingbusNote = document.getElementById('walkingbus-note');

    const currentDay = isCurrentDay(dailyStatus.currentDate);
    const timePassed = checkTimePassed(dailyStatus.schedule?.end);
    const effectiveWalkingBusDay = isWalkingBusDay && !(timePassed && currentDay);

    if (walkingbusAlert && walkingbusReason) {
        walkingbusAlert.classList.toggle('d-none', effectiveWalkingBusDay);

        if (!effectiveWalkingBusDay) {
            walkingbusReason.textContent = dailyStatus.reason;
        }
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
        const stationsContainer = document.getElementById('stations');
        const COMPACT_THRESHOLD = 1.05; // Threshold for switching to compact view

        // Add debug logging
        console.log('Found slider:', slider);
        console.log('Found stations container:', stationsContainer);

        // Load saved scale
        const savedScale = localStorage.getItem('cardScale') || 1;
        document.documentElement.style.setProperty('--base-scale', savedScale);
        slider.value = savedScale;

        // Initial layout check
        checkLayoutMode(savedScale);

        // Add both 'input' and 'change' events for better response
        ['input', 'change'].forEach(eventType => {
            slider.addEventListener(eventType, (e) => {
                console.log('Slider value changed:', e.target.value); // Debug log
                const newScale = parseFloat(e.target.value);
                document.documentElement.style.setProperty('--base-scale', newScale);
                localStorage.setItem('cardScale', newScale);

                // Check if we need to switch layout
                checkLayoutMode(newScale);
            });
        });

        function checkLayoutMode(scale) {
            console.log('Checking layout mode. Scale:', scale); // Debug log
            if (scale <= COMPACT_THRESHOLD) {
                stationsContainer.classList.add('compact-view');
            } else {
                stationsContainer.classList.remove('compact-view');
            }
        }
    }

async function updateWeatherDisplay() {
    try {
        const snapshot = live.snapshot;
        const forecasts = await live.request('/api/weather/get-calculations');
        if (snapshot !== live.snapshot) return;
        for (const [date, day] of Object.entries(snapshot.days)) {
            day.weather = forecasts[date];
        }
        const data = forecasts[globalDailyStatus.currentDate];
        const weatherInfo = document.getElementById('weather-info');
        const weatherIcon = document.querySelector('.weather-icon');

        // Check if we have valid weather data in the response
        const hasValidWeather = data?.status === 'success' &&
                              data?.data?.icon &&
                              data?.data?.pop !== undefined &&
                              data?.data?.precipitation !== undefined;

        if (hasValidWeather) {
            // Show weather icon and data
            weatherIcon.style.display = 'block';
            weatherIcon.src = `/static/icons/weather/${data.data.icon}.svg`;

            weatherInfo.className = 'badge bg-light text-dark';
            weatherInfo.innerHTML = `
                <span>${Math.round(data.data.pop * 100)}%</span>
                <span>${Number(data.data.precipitation).toFixed(2)}mm</span>
            `;
        } else {
            // Show "keine Wetter-Daten" when no valid data
            weatherIcon.style.display = 'none';
            weatherInfo.className = 'badge bg-secondary text-light';
            weatherInfo.innerHTML = `
                <i class="fas fa-cloud-slash me-1"></i>
                Keine Wetter-Daten
            `;
        }
    } catch (error) {
        console.error('[WEATHER] Error:', error);
    }
}
