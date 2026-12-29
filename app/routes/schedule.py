"""Fahrplan und Scheduler-Übersicht."""

import json

from flask import current_app, jsonify, render_template, request
from redis.exceptions import RedisError

from .. import WEEKDAY_MAPPING, redis_client
from ..auth import require_auth
from ..models import SchedulerJob, WalkingBusSchedule, db
from ..services.weather_service import WeatherService

from . import bp
from .management import require_admin
from .common import commit_bus_change, get_current_walking_bus_id, lock_roster, parse_clock


@bp.route("/scheduler")
@require_admin
def scheduler_view():
    # Define day order mapping
    day_order = {
        'Monday': 0,
        'Tuesday': 1,
        'Wednesday': 2,
        'Thursday': 3,
        'Friday': 4,
        'Saturday': 5,
        'Sunday': 6
    }

    # Get all scheduler jobs from database
    jobs = SchedulerJob.query.order_by(SchedulerJob.next_run_time).all()

    # Group jobs by walking bus
    grouped_jobs = {}
    for job in jobs:
        if job.walking_bus_id not in grouped_jobs:
            grouped_jobs[job.walking_bus_id] = {
                'bus_name': job.walking_bus.name,
                'bus_id': job.walking_bus_id,
                'jobs': []
            }

        # Parse job_id to get day info (format: notify_bus_1_monday)
        day = job.job_id.split('_')[-1].capitalize()

        grouped_jobs[job.walking_bus_id]['jobs'].append({
            'id': job.job_id,
            'day': day,
            'day_order': day_order[day], # Add numeric order value
            'next_run': job.next_run_time,
            'type': job.job_type,
            'function_name': 'send_walking_bus_notifications',
            'function_description': 'Erinnerung 55 Minuten vor dem Start'
        })

        # Sort jobs by day_order
        grouped_jobs[job.walking_bus_id]['jobs'].sort(key=lambda x: x['day_order'])

    return render_template('scheduler.html', grouped_jobs=grouped_jobs)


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
    names = ('Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag', 'Sonntag')
    for index, day in WEEKDAY_MAPPING.items():
        if day in updates and current[day] not in (previous[day], data[day]):
            return jsonify(error=f"Der {names[index]} wurde inzwischen geändert. "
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
