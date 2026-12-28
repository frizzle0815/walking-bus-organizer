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


@bp.route("/api/walking-bus-schedule", methods=["GET"])
@require_auth
def get_schedule():
    current_app.logger.info("Starting get_schedule request")

    walking_bus_id = get_current_walking_bus_id()
    current_app.logger.debug(f"Current walking_bus_id: {walking_bus_id}")

    if not walking_bus_id:
        current_app.logger.error("No walking bus ID found in session")
        return jsonify({
            "error": "No walking bus selected",
            "redirect": True
        }), 401

    try:
        schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
        current_app.logger.debug(f"Found schedule: {schedule is not None}")

        if not schedule:
            current_app.logger.info(f"Creating new schedule for walking_bus_id: {walking_bus_id}")
            schedule = WalkingBusSchedule(
                walking_bus_id=walking_bus_id,
                monday_start=WalkingBusSchedule.DEFAULT_START,
                monday_end=WalkingBusSchedule.DEFAULT_END,
                tuesday_start=WalkingBusSchedule.DEFAULT_START,
                tuesday_end=WalkingBusSchedule.DEFAULT_END,
                wednesday_start=WalkingBusSchedule.DEFAULT_START,
                wednesday_end=WalkingBusSchedule.DEFAULT_END,
                thursday_start=WalkingBusSchedule.DEFAULT_START,
                thursday_end=WalkingBusSchedule.DEFAULT_END,
                friday_start=WalkingBusSchedule.DEFAULT_START,
                friday_end=WalkingBusSchedule.DEFAULT_END,
                saturday_start=WalkingBusSchedule.DEFAULT_START,
                saturday_end=WalkingBusSchedule.DEFAULT_END,
                sunday_start=WalkingBusSchedule.DEFAULT_START,
                sunday_end=WalkingBusSchedule.DEFAULT_END
            )
            db.session.add(schedule)
            db.session.commit()
            current_app.logger.info("New schedule created successfully")

        response_data = {
            "monday": {
                "active": schedule.monday,
                "start": schedule.monday_start.strftime("%H:%M") if schedule.monday_start else None,
                "end": schedule.monday_end.strftime("%H:%M") if schedule.monday_end else None
            },
            "tuesday": {
                "active": schedule.tuesday,
                "start": schedule.tuesday_start.strftime("%H:%M") if schedule.tuesday_start else None,
                "end": schedule.tuesday_end.strftime("%H:%M") if schedule.tuesday_end else None
            },
            "wednesday": {
                "active": schedule.wednesday,
                "start": schedule.wednesday_start.strftime("%H:%M") if schedule.wednesday_start else None,
                "end": schedule.wednesday_end.strftime("%H:%M") if schedule.wednesday_end else None
            },
            "thursday": {
                "active": schedule.thursday,
                "start": schedule.thursday_start.strftime("%H:%M") if schedule.thursday_start else None,
                "end": schedule.thursday_end.strftime("%H:%M") if schedule.thursday_end else None
            },
            "friday": {
                "active": schedule.friday,
                "start": schedule.friday_start.strftime("%H:%M") if schedule.friday_start else None,
                "end": schedule.friday_end.strftime("%H:%M") if schedule.friday_end else None
            },
            "saturday": {
                "active": schedule.saturday,
                "start": schedule.saturday_start.strftime("%H:%M") if schedule.saturday_start else None,
                "end": schedule.saturday_end.strftime("%H:%M") if schedule.saturday_end else None
            },
            "sunday": {
                "active": schedule.sunday,
                "start": schedule.sunday_start.strftime("%H:%M") if schedule.sunday_start else None,
                "end": schedule.sunday_end.strftime("%H:%M") if schedule.sunday_end else None
            }
        }
        current_app.logger.debug(f"Returning response data: {response_data}")
        return jsonify(response_data)

    except Exception as e:
        current_app.logger.error(f"Error in get_schedule: {str(e)}", exc_info=True)
        return jsonify({
            "error": "Internal server error",
            "details": str(e)
        }), 500


@bp.route("/api/walking-bus-schedule", methods=["PUT"])
@require_auth
def update_schedule():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()

    current_app.logger.info(f"[SCHEDULE] Starting schedule update for bus {walking_bus_id}")

    if not isinstance(data, dict):
        return jsonify(error="Ungültiger Fahrplan"), 400
    values = {}
    for day in WEEKDAY_MAPPING.values():
        settings = data.get(day)
        if not isinstance(settings, dict) or type(settings.get('active')) is not bool:
            return jsonify(error="Der Fahrplan muss alle sieben Tage enthalten."), 400
        values[day] = settings['active']
        start = parse_clock(settings.get('start'))
        end = parse_clock(settings.get('end'))
        if not values[day] and not (settings.get('start') or settings.get('end')):
            continue
        if not start or not end or start >= end:
            return jsonify(error="Die Startzeit muss vor der Endzeit liegen."), 400
        values[f'{day}_start'] = start
        values[f'{day}_end'] = end

    lock_roster(walking_bus_id)
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
    if not schedule:
        schedule = WalkingBusSchedule(walking_bus_id=walking_bus_id)
        db.session.add(schedule)
    for field, value in values.items():
        setattr(schedule, field, value)
    db.session.flush()
    WeatherService().update_weather_calculations(schedule)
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
