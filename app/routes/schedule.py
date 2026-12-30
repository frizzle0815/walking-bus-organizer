"""Fahrplan und Scheduler-Übersicht."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import current_app, jsonify, render_template, request
from redis.exceptions import RedisError

from .. import WEEKDAY_MAPPING, redis_client
from ..auth import require_auth
from ..models import SchedulerJob, WalkingBus, WalkingBusSchedule, db
from ..services.scheduler_status import MAINTENANCE, read_status
from ..services.weather_service import WeatherService

from . import bp
from .management import require_admin
from .common import commit_bus_change, get_current_walking_bus_id, lock_roster, parse_clock


BERLIN = ZoneInfo('Europe/Berlin')
DAY_NAMES = ('Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag', 'Sonntag')


@bp.route("/scheduler")
@require_admin
def scheduler_view():
    snapshot = read_status(redis_client)
    jobs = snapshot['jobs'] if snapshot else {}
    names = dict(db.session.query(WalkingBus.id, WalkingBus.name).all())
    saved = {row.job_id: row for row in SchedulerJob.query.all()}
    groups = {}
    system = {**MAINTENANCE, 'schedule-sync': ('Fahrpläne abgleichen', 'arrow-repeat', 'Minütlich und bei Änderungen')}
    days = {day: index for index, day in WEEKDAY_MAPPING.items()}

    # Der Worker kennt den aktuellen Folgetermin nach jeder Ausführung.
    # Die DB enthält nur die beim Anlegen gespeicherte erste Ausführung.
    for key in (jobs if snapshot else saved):
        if key in system:
            continue
        row = saved.get(key)
        day = key.rsplit('_', 1)[-1]
        if not row or day not in days:
            system[key] = (key, 'clock', 'Weitere Aufgabe')
            continue
        groups.setdefault(row.walking_bus_id, []).append(dict(
            id=key, type=row.job_type, day=DAY_NAMES[days[day]], order=days[day]))
    for group in groups.values():
        group.sort(key=lambda job: job['order'])

    def berlin(timestamp, compact=False):
        local = datetime.fromtimestamp(timestamp, BERLIN)
        if compact and local.date() == datetime.fromtimestamp(snapshot['at'], BERLIN).date():
            return local.strftime('%H:%M:%S')
        return local.strftime('%d.%m.%Y · %H:%M:%S')

    return render_template('scheduler.html', snapshot=snapshot, system=system, jobs=jobs, groups=groups,
                           names=names, berlin=berlin)


def schedule_days(schedule):
    return {
        day: dict(active=getattr(schedule, day),
                  start=getattr(schedule, f'{day}_start').strftime('%H:%M'),
                  end=getattr(schedule, f'{day}_end').strftime('%H:%M'))
        for day in WEEKDAY_MAPPING.values()
    }


@bp.route("/api/walking-bus-schedule", methods=["GET"])
@require_auth
def get_schedule():
    bus_id = get_current_walking_bus_id()
    if not bus_id:
        return jsonify(error="No walking bus selected", redirect=True), 401

    query = WalkingBusSchedule.query.filter_by(walking_bus_id=bus_id)
    schedule = query.first()
    if not schedule:
        # Zwei gleichzeitig geöffnete Ansichten dürfen nur einen Fahrplan anlegen.
        lock_roster(bus_id)
        schedule = query.first()
        if not schedule:
            schedule = WalkingBusSchedule(walking_bus_id=bus_id)
            db.session.add(schedule)
            db.session.commit()
    return jsonify(schedule_days(schedule))


@bp.route("/api/walking-bus-schedule", methods=["PUT"])
@require_auth
def update_schedule():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()

    current_app.logger.info(f"[SCHEDULE] Starting schedule update for bus {walking_bus_id}")

    if not isinstance(data, dict):
        return jsonify(error="Ungültiger Fahrplan"), 400
    previous = data.get('previous')
    updates = {}
    for day in WEEKDAY_MAPPING.values():
        settings = data.get(day)
        if not isinstance(settings, dict) or type(settings.get('active')) is not bool:
            return jsonify(error="Der Fahrplan muss alle sieben Tage enthalten."), 400
        start = parse_clock(settings.get('start'))
        end = parse_clock(settings.get('end'))
        if not start or not end or start >= end:
            return jsonify(error="Die Startzeit muss vor der Endzeit liegen."), 400
        if isinstance(previous, dict) and settings != previous.get(day):
            updates[day] = (settings['active'], start, end)

    if not isinstance(previous, dict) or not all(isinstance(previous.get(day), dict)
                                                 for day in WEEKDAY_MAPPING.values()):
        return jsonify(error="Bitte den Fahrplan neu laden und erneut bearbeiten."), 409

    lock_roster(walking_bus_id)
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).populate_existing().first()
    if not schedule:
        return jsonify(error="Der Fahrplan fehlt. Bitte neu laden."), 409

    # Nur bearbeitete Wochentage vergleichen. Bei Konflikten bleibt der gesamte Plan unverändert.
    current = schedule_days(schedule)
    for index, day in WEEKDAY_MAPPING.items():
        if day in updates and current[day] not in (previous[day], data[day]):
            return jsonify(error=f"Der {DAY_NAMES[index]} wurde inzwischen geändert. "
                                 "Nichts gespeichert. Bitte den aktuellen Fahrplan prüfen."), 409
    for day, (active, start, end) in updates.items():
        setattr(schedule, day, active)
        setattr(schedule, f'{day}_start', start)
        setattr(schedule, f'{day}_end', end)
    db.session.flush()
    changed_times = {
        day for day in updates if any(current[day][key] != data[day][key] for key in ('start', 'end'))
    }
    WeatherService().update_weather_calculations(schedule, changed_times=changed_times)
    commit_bus_change(walking_bus_id)
    current_app.logger.info(f"[SCHEDULE] Schedule update completed for bus {walking_bus_id}")

    # The committed schedule is authoritative. Redis only speeds up the
    # scheduler's regular reconciliation with the database.
    try:
        listeners = redis_client.publish('schedule_updates', json.dumps({'bus_id': walking_bus_id}))
    except (RedisError, OSError):
        listeners = 0
    if not listeners:
        current_app.logger.warning("Fahrplan gespeichert, Scheduler-Abgleich steht aus")
    return jsonify(success=True, scheduler_pending=not listeners)
