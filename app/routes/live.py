"""Startseite, aktueller Datenstand und Ereignisstrom."""

import json
import time
from datetime import timedelta

from flask import Response, current_app, jsonify, render_template, session
from redis.exceptions import RedisError

from .. import TIMEZONE, WEEKDAY_MAPPING, get_current_time, redis_client
from ..auth import require_auth
from ..models import (
    CalendarStatus, DailyNote, Participant, SchoolHoliday, WalkingBus, WalkingBusOverride,
    WalkingBusSchedule, db,
)

from . import bp
from .calendar import day_status
from .common import get_current_walking_bus_id
from .companions import companion_plans, scheduled_companions
from .stations import get_stations_data
from .weather import weather_for_dates


@bp.route('/')
def index():
    return render_template('index.html')


def build_days(bus_id, dates, now):
    """Load the mobile six-day view with a fixed set of queries."""
    today = now.date()
    bus = db.session.get(WalkingBus, bus_id)
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=bus_id).first()
    participants = Participant.query.filter_by(walking_bus_id=bus_id).all()
    companions, custom, assignments = companion_plans(bus_id, min(dates), max(dates))

    def for_dates(model):
        return model.query.filter_by(walking_bus_id=bus_id).filter(model.date.in_(dates))

    holidays = SchoolHoliday.query.filter(SchoolHoliday.start_date <= max(dates),
                                          SchoolHoliday.end_date >= min(dates)).all()
    overrides = {o.date: o for o in for_dates(WalkingBusOverride)}
    notes = {n.date: n.note for n in for_dates(DailyNote)}
    entries = {(e.date, e.participant_id): e for e in for_dates(CalendarStatus).order_by(CalendarStatus.id.desc())}
    days, week = {}, []
    for date in dates:
        key = date.isoformat()
        weekday = WEEKDAY_MAPPING[date.weekday()]
        start = getattr(schedule, f'{weekday}_start', None)
        end = getattr(schedule, f'{weekday}_end', None)
        holiday = next((h for h in holidays if h.start_date <= date <= h.end_date), None)
        override = overrides.get(date)
        active, reason, kind = day_status(date, schedule, override, holiday)

        states, attendance, versions = {}, {}, {}
        for person in participants:
            entry = entries.get((date, person.id))
            states[person.id] = entry.status if entry else getattr(person, weekday)
            versions[person.id] = entry.revision if entry else 0
            if date == today:
                attendance[person.id] = bool(entry and entry.attendance)

        scheduled = scheduled_companions(date, companions, custom, assignments)
        minimum = bus.min_companions or 0
        days[key] = dict(
            currentDate=key, isWalkingBusDay=active, stateReason=kind, reason=reason,
            holidayData=dict(name=holiday.name, start_date=holiday.start_date.isoformat(),
                             end_date=holiday.end_date.isoformat()) if holiday else None,
            note=notes.get(date), schedule=dict(start=start and start.strftime('%H:%M'),
                                               end=end and end.strftime('%H:%M')) if schedule else None,
            participantStates=states, participantAttendance=attendance, versions=versions,
            companions=scheduled, minCompanions=minimum, companionsWarning=active and len(scheduled) < minimum)
        if date == today and end and now.time() > end:
            active, reason, kind = False, 'Der Walking Bus hat heute bereits stattgefunden.', 'TIME_PASSED'
        week.append(dict(
            date=key, is_active=active, is_schedule_day=schedule and getattr(schedule, weekday),
            reason=reason, reason_type=kind, is_today=date == today, has_override=bool(override),
            has_note=bool((notes.get(date) or '').strip()),
            total_confirmed=sum(bool(states[p.id]) for p in participants if p.station_id is not None) if active else 0,
            companions_count=len(scheduled) if active else 0, min_companions=minimum if active else 0,
            companions_warning=active and len(scheduled) < minimum))
    return days, week


@bp.route('/api/live-state')
@require_auth
def live_state():
    bus_id = get_current_walking_bus_id()
    # Read revision before data. Any concurrent write is covered by the stream.
    revision = db.session.query(WalkingBus.revision).filter_by(id=bus_id).scalar()
    now = get_current_time()
    dates = [now.date() + timedelta(days=i) for i in range(6)]
    days, week = build_days(bus_id, dates, now)
    for date, weather in weather_for_dates(bus_id, dates).items():
        days[date]['weather'] = weather
    response = jsonify(busId=bus_id, revision=revision, today=now.date().isoformat(),
                       owner=session.get('token_identifier'), timezone=str(TIMEZONE),
                       time=now.strftime('%H:%M:%S'), stations=get_stations_data(bus_id), days=days, week=week)
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.route('/stream')
@require_auth
def stream():
    bus_id = get_current_walking_bus_id()
    app = current_app._get_current_object()
    channel = f'walking_bus_{bus_id}_updates'

    def heartbeat(kind):
        # No open transaction or checked-out connection while waiting for Redis.
        with app.app_context():
            revision = db.session.query(WalkingBus.revision).filter_by(id=bus_id).scalar()
        now = get_current_time()
        data = dict(type=kind, revision=revision, date=now.date().isoformat(),
                    time=now.strftime('%H:%M:%S'), busId=bus_id)
        return f"data: {json.dumps(data)}\n\n"

    def event_stream():
        try:
            yield from redis_events()
        except (RedisError, OSError):
            # End the stream without a ready signal. The client keeps the
            # snapshot read-only and reconnects with backoff.
            app.logger.warning("Live-Verbindung zu Redis unterbrochen")
            yield "retry: 3000\n\n"

    def redis_events():
        with redis_client.pubsub() as pubsub:
            pubsub.subscribe(channel, 'weather_updates')
            # Only mark ready after Redis acknowledged both subscriptions.
            for count in (1, 2):
                response = pubsub.get_message(timeout=5)
                if not response or response['type'] != 'subscribe' or response['data'] != count:
                    return
            yield heartbeat('ready')
            deadline = time.monotonic() + 10
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    yield heartbeat('heartbeat')
                    deadline = time.monotonic() + 10
                    continue
                message = pubsub.get_message(timeout=remaining)
                if message and message['type'] == 'message':
                    yield f"data: {message['data'].decode()}\n\n"

    return Response(event_stream(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-store, no-transform', 'X-Accel-Buffering': 'no'
    })
