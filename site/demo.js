// Only the live data source is simulated. The app renders its own rows,
// calendar, weather, arrival animations and guide inside the phone.
const localStorage = {getItem: () => null, setItem() {}};
const retryLoad = document.createElement('button');
function showLoadError() { announce('Bitte lade die Demo neu.'); }

const menu = document.getElementById('app-menu');
document.querySelector('.menu-trigger').onclick = () => menu.showModal();
// The original guide waits until the navigation drawer has closed.
const bootstrap = {Offcanvas: {getInstance: () => ({hide: () => menu.close()})}};
menu.onclose = () => menu.dispatchEvent(new Event('hidden.bs.offcanvas'));
document.getElementById('theme').onclick = event => {
  const root = document.documentElement;
  const dark = root.dataset.bsTheme === 'dark';
  root.dataset.bsTheme = dark ? 'light' : 'dark';
  event.target.textContent = dark ? 'Nachtmodus' : 'Tagmodus';
  menu.close();
};
document.getElementById('restart').onclick = () => location.reload();
document.querySelector('.navbar-brand').onclick = () => selectDay(live.snapshot.today);

let feedbackTimer;
function announce(text) {
  const message = document.getElementById('feedback');
  message.textContent = text;
  message.hidden = false;
  clearTimeout(feedbackTimer);
  feedbackTimer = setTimeout(() => { message.hidden = true; }, 2500);
}
document.getElementById('notification-status').onclick = event => {
  const bell = event.currentTarget;
  const enabled = bell.getAttribute('aria-pressed') !== 'true';
  bell.setAttribute('aria-pressed', String(enabled));
  bell.querySelector('svg').classList.toggle('disabled', !enabled);
  announce('Erinnerungen in der Demo ' + (enabled ? 'aktiviert' : 'deaktiviert'));
};

function demoSnapshot() {
  const stations = [
    {id: 1, name: 'An der Kastanie', arrival_time: '07:20', participants: ['Mia', 'Finn', 'Emma', 'Leo']},
    {id: 2, name: 'Brunnenplatz', arrival_time: '07:25', participants: ['Nina', 'Luca', 'Anna', 'Ben', 'Ida', 'Tom']}
  ];
  let id = 0;
  for (const stop of stations) stop.participants = stop.participants.map(name => ({id: ++id, name}));
  const schedule = {start: '07:20', end: '07:45'};
  const days = {};
  const week = [];
  // A fixed Monday morning keeps arrival confirmation available on weekends too.
  for (let i = 0; i < 28; i++) {
    const date = new Date(Date.UTC(2026, 4, 4 + i)).toISOString().slice(0, 10);
    const weekend = i % 7 >= 5;
    const active = !weekend && i !== 3;
    const reason = weekend ? 'WEEKEND' : i === 3 ? 'MANUAL_OVERRIDE' : null;
    const note = i === 1 ? 'Bitte heute die Regenjacke mitnehmen.' : '';
    const data = {
      ...schedule, icon: ['clear-day', 'rain', 'wind', 'partly-cloudy-day'][i % 4],
      precipitation: i % 4 === 1 ? 0.6 : 0, pop: i % 4 === 1 ? 0.85 : 0,
      temperature_c: 16, calculation_type: i === 0 ? 'minutely' : i === 1 ? '15min' : 'daily'
    };
    days[date] = {
      currentDate: date, schedule, isWalkingBusDay: active, stateReason: reason,
      reason: i === 3 ? 'Die Schule hat einen Studientag.' : '', note,
      participantStates: Object.fromEntries(Array.from({length: id}, (_, n) =>
        [n + 1, active && (n + i) % 4 !== 2])),
      participantAttendance: i === 0 ? {2: true} : {}, versions: {},
      companions: [{name: 'Lena'}, {name: i % 2 ? 'Jonas' : 'Tom S.'}],
      minCompanions: 2, weather: {data}
    };
    if (i < 6) week.push({
      date, is_active: active, is_today: i === 0, reason_type: reason,
      has_override: i === 3, reason: days[date].reason, has_note: Boolean(note)
    });
  }
  return {today: week[0].date, time: '07:20:00', timezone: 'Europe/Berlin', stations, days, week};
}

class LiveState {
  constructor(callbacks) {
    this.callbacks = callbacks;
    this.pending = new Map();
    this.connection = {loaded: true};
    this.state = 'connected';
    this.snapshot = demoSnapshot();
  }
  start() {
    serverTime = this.snapshot.time;
    showDay(this.snapshot.today);
  }
  writable() { return true; }
  async request(path) {
    const id = path.match(/^\/api\/calendar-data\/(\d+)$/)?.[1];
    if (!id) throw new Error('Diese Funktion ist in der Demo nicht verfügbar.');
    return Object.values(this.snapshot.days).map(day => ({
      date: day.currentDate, is_today: day.currentDate === this.snapshot.today,
      is_schedule_day: day.isWalkingBusDay, status: day.participantStates[id]
    }));
  }
  save(id, action, {date, attendance, status}) {
    const day = this.snapshot.days[date];
    if (!day?.isWalkingBusDay) return;
    if (action === 'attendance') day.participantAttendance[id] = attendance;
    else {
      day.participantStates[id] = status;
      if (!status) day.participantAttendance[id] = false;
    }
    const change = {
      date, participant_id: id, status_today: day.participantStates[id],
      completed_station_id: attendance ? window.appState.participants.get(id).stationId : null
    };
    this.callbacks.change(this.snapshot, change);
    if (action === 'calendar') {
      this.callbacks.refreshCalendar(change);
      document.querySelector('#calendar [data-date="' + date + '"]')?.focus({preventScroll: true});
    }
  }
}
