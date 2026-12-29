// A connection owns exactly one stream and one initial snapshot. A new
// connection invalidates all callbacks from the previous page lifecycle.
class LiveState {
    constructor(view) {
        this.view = view;
        this.pending = new Map();
        // Ein Verbindungswechsel leert die Anzeige, beendet aber keine laufenden PATCH/POST-Anfragen.
        this.savesInFlight = 0;
        this.retryDelay = 750;
        this.state = 'disconnected';
    }

    display(state, participantId) {
        this.state = state;
        this.view.indicate(state === 'connected' && this.pending.size ? 'saving' : state, participantId);
    }

    writable(id) {
        return this.state === 'connected' && !document.hidden &&
            this.connection?.source.readyState === EventSource.OPEN &&
            Date.now() - this.connection.lastSignal < 20000 && !this.pending.has(Number(id));
    }

    stop() {
        clearTimeout(this.retry);
        clearTimeout(this.watchdog);
        this.connection?.source?.close();
        this.connection = null;
        this.pending.clear();
        this.display('disconnected');
    }

    unavailable() {
        if (!this.snapshot && !document.hidden) this.view.unavailable();
    }

    retryLater(connection) {
        if (this.connection !== connection) return;
        this.stop();
        this.unavailable();
        if (!document.hidden) {
            // Der Browser kann auch bei erreichbarer Synology offline melden.
            const delay = navigator.onLine === false ? 15000 : this.retryDelay;
            this.retry = setTimeout(() => this.connect(), delay);
            this.retryDelay = Math.min(10000, this.retryDelay * 2);
        }
    }

    async request(url, options = {}) {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 12000);
        try {
            const response = await fetch(url, {...options, cache: 'no-store', signal: controller.signal});
            if (!response.ok) {
                const conflict = response.status === 409 ? await response.json().catch(() => null) : null;
                throw Object.assign(new Error('HTTP ' + response.status),
                    {status: response.status, reason: conflict?.error});
            }
            const data = await response.json();
            if (url === '/api/live-state') window.checkMenuUpdate?.(response.headers.get('X-WB-Version'));
            return data;
        } finally {
            clearTimeout(timer);
        }
    }

    watch(connection) {
        connection.lastSignal = Date.now();
        clearTimeout(this.watchdog);
        this.watchdog = setTimeout(() => this.retryLater(connection), 20000);
    }

    openStream(connection) {
        try {
            connection.source = new EventSource('/stream');
        } catch (error) {
            console.warn('Live-Verbindung nicht verfügbar', error);
            return;
        }
        const source = connection.source;
        source.onerror = () => {
            if (this.connection !== connection) return;
            // A 401 on the parallel GET can still restore the PWA cookie.
            if (connection.loaded) this.retryLater(connection);
            else this.display('disconnected');
        };
        source.onmessage = event => {
            if (this.connection !== connection) return;
            this.watch(connection);
            try {
                this.receive(connection, JSON.parse(event.data));
            } catch (error) {
                console.error(error);
                this.retryLater(connection);
            }
        };
    }

    async connect() {
        this.stop();
        if (document.hidden) return;
        this.display('reconnecting');
        const connection = {revision: 0};
        this.connection = connection;
        this.watch(connection);
        // Den aktuellen Stand auch ohne Ereignisstrom zum Lesen abrufen.
        this.openStream(connection);
        try {
            const snapshot = await this.request('/api/live-state');
            if (this.connection !== connection) return;
            this.snapshot = snapshot;
            this.view.render(snapshot);
            connection.loaded = true;
            if (!connection.source || connection.source.readyState === EventSource.CLOSED) return this.retryLater(connection);
            this.reconcile(connection);
        } catch (error) {
            if (this.connection !== connection) return;
            if (error.status === 401) {
                try {
                    const token = await tokenManager.getToken({force: true});
                    if (this.connection !== connection) return;
                    if (!token) {
                        this.stop();
                        localStorage.removeItem('walkingBusToday');
                        location.replace('/login');
                        return;
                    }
                    if (this.restored) return this.retryLater(connection);
                    this.restored = true;
                    return this.connect();
                } catch (networkError) {
                    console.warn(networkError);
                }
            }
            console.warn(error);
            this.retryLater(connection);
        }
    }

    reconcile(connection) {
        if (!connection.loaded || !connection.ready) return;
        const {today, busId, revision, week, days} = this.snapshot;
        const end = days[today].schedule?.end;
        // A commit between the GET and Redis subscription is included in ready.
        if (busId !== connection.busId || today !== connection.date ||
            revision < connection.revision ||
            (week[0].is_active && end && connection.time >= end + ':00')) {
            this.connect();
            return;
        }
        if (this.state !== 'connected') {
            this.retryDelay = 750;
            this.restored = false;
            this.display('connected');
            this.view.refreshCalendar();
        }
    }

    receive(connection, event) {
        if (event.type === 'weather_update') {
            if (connection.loaded) this.view.weather();
            return;
        }
        connection.revision = Math.max(connection.revision, event.revision);
        if (event.type === 'ready' || event.type === 'heartbeat') {
            Object.assign(connection, {ready: true, busId: event.busId, date: event.date, time: event.time});
            this.view.clock(event.time, event.timestamp);
        } else if (event.type === 'change' && connection.loaded) {
            const snapshot = this.snapshot;
            if (event.revision <= snapshot.revision) return;
            // An idempotent response can reference a different, unseen write.
            if (event.revision !== snapshot.revision + 1 || event.version !== event.revision) {
                this.connect();
                return;
            }
            snapshot.revision = event.revision;
            const day = snapshot.days[event.date];
            const id = event.participant_id;
            if (day) {
                const summary = snapshot.week.find(d => d.date === event.date);
                if (summary.is_active) {
                    summary.total_confirmed += Number(event.status_today) - Number(day.participantStates[id]);
                }
                day.participantStates[id] = event.status_today;
                day.versions[id] = event.version;
                if (event.date === snapshot.today) day.participantAttendance[id] = event.attendance;
                this.view.change(snapshot, event);
            }
            this.view.refreshCalendar(event);
        }
        this.reconcile(connection);
    }

    async save(id, action, data) {
        id = Number(id);
        if (!this.writable(id)) return;
        const connection = this.connection;
        const busId = this.snapshot.busId;
        this.pending.set(id, {action, date: data.date});
        this.display('connected', id);
        this.savesInFlight++;
        try {
            const calendar = action === 'calendar';
            const url = calendar ? '/api/calendar-status' : `/api/${action}/${id}`;
            const result = await this.request(url, {
                method: calendar ? 'POST' : 'PATCH',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(calendar ? {...data, participant_id: id} : data)
            });
            if (this.connection === connection) this.receive(connection, result);
        } catch (error) {
            // Auch nach einem Netzabbruch kann der Schreibvorgang bereits angekommen sein.
            if (this.snapshot?.busId === busId) {
                this.view.saveFailed(id, action, data.date, error.reason);
            }
            if (this.connection === connection) this.connect();
        } finally {
            this.savesInFlight--;
            if (this.connection === connection) {
                this.pending.delete(id);
                this.display(this.state, id);
            }
        }
    }

    start() {
        document.addEventListener('visibilitychange', () => document.hidden ? this.stop() : this.connect());
        window.addEventListener('pagehide', () => this.stop());
        window.addEventListener('pageshow', event => {
            if (event.persisted && !this.connection) this.connect();
        });
        window.addEventListener('online', () => this.connect());
        window.addEventListener('offline', () => this.retryLater(this.connection));
        this.connect();
    }
}
