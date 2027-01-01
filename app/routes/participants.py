"""Teilnehmerverwaltung, Teilnahme, Anwesenheit und Teilnehmerkalender."""

from datetime import datetime, timedelta

from flask import current_app, jsonify, request

from .. import WEEKDAY_MAPPING, get_current_date, get_current_time
from ..auth import require_auth
from ..models import (
    CalendarStatus, Participant, SchoolHoliday, Station, WalkingBus, WalkingBusOverride,
    WalkingBusSchedule, db,
)

from ..services.bus_days import day_status
from ..services.holiday_service import HolidayService
from . import bp
from .common import (
    commit_bus_change, get_current_walking_bus_id, lock_roster, publish_change, valid_ids,
)


@bp.route("/api/participants/order", methods=["PUT"])
@require_auth
def update_participants_order():
    """Apply one drag, including both stations, as one transaction."""
    bus_id = get_current_walking_bus_id()
    changes = request.get_json()
    if not isinstance(changes, list) or not 1 <= len(changes) <= 2:
        return jsonify(error="Ungültige Stationsliste"), 400
    groups = {}
    for change in changes:
        if (not isinstance(change, dict) or 'id' not in change
                or (change['id'] is not None and type(change['id']) is not int)
                or change['id'] in groups or not valid_ids(change.get('before'))
                or not valid_ids(change.get('after'))):
            return jsonify(error="Ungültige Reihenfolge"), 400
        groups[change['id']] = change

    lock_roster(bus_id)
    station_ids = set(groups) - {None}
    stations = Station.query.filter_by(walking_bus_id=bus_id).filter(Station.id.in_(station_ids)).all()
    if len(stations) != len(station_ids):
        return jsonify(error="Station nicht gefunden"), 404

    # Compare the exact previous lists so a stale tab cannot overwrite another user's edits.
    condition = Participant.station_id.in_(station_ids)
    if None in groups:
        condition |= Participant.station_id.is_(None)
    current = {key: [] for key in groups}
    people = {}
    for person in Participant.query.filter_by(walking_bus_id=bus_id).filter(condition).order_by(
            Participant.position, Participant.id):
        current[person.station_id].append(person.id)
        people[person.id] = person
    if any(change['before'] != current[key] for key, change in groups.items()):
        return jsonify(error="Teilnehmer wurden inzwischen geändert"), 409
    after = [pid for change in changes for pid in change['after']]
    if len(after) != len(people) or set(after) != people.keys():
        return jsonify(error="Unvollständige Teilnehmerliste"), 400
    # Nur beim Löschen einer Station dürfen Kinder in die Auffanggruppe wechseln.
    if None in groups and not set(groups[None]['after']).issubset(current[None]):
        return jsonify(error="Bitte eine Station auswählen."), 400

    for station_id, change in groups.items():
        for position, pid in enumerate(change['after']):
            people[pid].station_id = station_id
            people[pid].position = position
    commit_bus_change(bus_id)
    return jsonify(success=True)


def next_participant_position(bus_id, station_id):
    # Deletions can leave gaps, so the participant count is not a safe position.
    last = db.session.query(db.func.max(Participant.position)).filter_by(
        walking_bus_id=bus_id, station_id=station_id).scalar()
    return last + 1 if last is not None else 0


def valid_participant(data):
    if not isinstance(data, dict):
        return False
    name = data.get('name', '')
    return (isinstance(name, str) and 1 <= len(name.strip()) <= 100
            and all(type(data[k]) is bool for k in WEEKDAY_MAPPING.values() if k in data))


@bp.route("/api/participants", methods=["POST"])
@require_auth
def create_participant():
    walking_bus_id = get_current_walking_bus_id()
    lock_roster(walking_bus_id)
    data = request.get_json()
    if not valid_participant(data) or type(data.get('station_id')) is not int:
        return jsonify(error="Ungültige Teilnehmerdaten"), 400
    today = get_current_date()
    weekday = WEEKDAY_MAPPING[today.weekday()]

    # Verify station belongs to current walking bus
    station = Station.query.filter_by(
        id=data['station_id'],
        walking_bus_id=walking_bus_id
    ).first_or_404()

    new_participant = Participant(
        name=data['name'].strip(),
        station_id=station.id,
        position=next_participant_position(walking_bus_id, station.id),
        walking_bus_id=walking_bus_id  # Add walking bus association
    )
    for key in WEEKDAY_MAPPING.values():
        if key in data:
            setattr(new_participant, key, data[key])
    db.session.add(new_participant)
    db.session.flush()

    calendar_entry = CalendarStatus(
        participant_id=new_participant.id,
        date=today,
        status=getattr(new_participant, weekday, True),
        is_manual_override=False,
        walking_bus_id=walking_bus_id  # Add walking bus association
    )
    db.session.add(calendar_entry)

    new_participant.status_today = calendar_entry.status
    commit_bus_change(walking_bus_id)
    current_app.logger.info("Neuer Teilnehmer erstellt")

    return jsonify({
        "id": new_participant.id,
        "name": new_participant.name,
        "position": new_participant.position,
        "monday": new_participant.monday,
        "tuesday": new_participant.tuesday,
        "wednesday": new_participant.wednesday,
        "thursday": new_participant.thursday,
        "friday": new_participant.friday,
        "saturday": new_participant.saturday,
        "sunday": new_participant.sunday,
        "status_today": new_participant.status_today
    })


@bp.route("/api/participants/<int:participant_id>", methods=["PUT"])
@require_auth
def update_participant(participant_id):
    bus_id = get_current_walking_bus_id()
    data = request.get_json()
    bus = lock_roster(bus_id)
    participant = Participant.query.filter_by(id=participant_id, walking_bus_id=bus_id).first_or_404()
    if not isinstance(data, dict) or not valid_participant({'name': participant.name, **data}):
        return jsonify(error="Ungültige Teilnehmerdaten"), 400
    if 'previous_station_id' in data and data['previous_station_id'] != participant.station_id:
        return jsonify(error="Die Station wurde inzwischen geändert."), 409

    # A single participant can also change stations without a full reorder.
    destination = data.get('station_id', participant.station_id)
    if type(destination) is not int:
        return jsonify(error="Bitte eine Station auswählen."), 400
    if destination != participant.station_id:
        Station.query.filter_by(id=destination, walking_bus_id=bus_id).first_or_404()
    if 'position' in data:
        position = data['position']
        if type(position) is not int or position < 0:
            return jsonify(error="Ungültige Position"), 400
        ordered = Participant.query.filter_by(station_id=destination, walking_bus_id=bus_id).filter(
            Participant.id != participant_id).order_by(Participant.position, Participant.id).all()
        ordered.insert(position, participant)
        for index, person in enumerate(ordered):
            person.position = index
    elif destination != participant.station_id:
        participant.position = next_participant_position(bus_id, destination)
    participant.station_id = destination

    if 'name' in data:
        participant.name = data['name'].strip()
    changes = {key: data[key] for key in WEEKDAY_MAPPING.values()
               if key in data and data[key] != getattr(participant, key)}
    if changes:
        apply_weekdays(bus, participant, changes)

    commit_bus_change(bus_id)
    return jsonify({"success": True})


@bp.route("/api/participants/<int:participant_id>", methods=["DELETE"])
@require_auth
def delete_participant(participant_id):
    try:
        walking_bus_id = get_current_walking_bus_id()
        lock_roster(walking_bus_id)

        # Delete calendar entries for this participant within the walking bus
        CalendarStatus.query.filter_by(
            participant_id=participant_id,
            walking_bus_id=walking_bus_id
        ).delete()

        # Get and verify participant belongs to current walking bus
        participant = Participant.query.filter_by(
            id=participant_id,
            walking_bus_id=walking_bus_id
        ).first_or_404()

        from ..registration_bridge import record_deletion
        record_deletion(participant)
        db.session.delete(participant)
        commit_bus_change(walking_bus_id)
        return jsonify({"success": True})

    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500


def mark_station_complete(bus_id, station_id, date):
    """Nur die erste vollständige Ankunft unter der bestehenden Bussperre melden."""
    # Dieselben Tagesregeln wie im Live-Stand. Der neue Haken muss für die
    # Unterabfrage bereits sichtbar sein, auch bei der ersten Zuordnung.
    db.session.flush()
    regular = getattr(Participant, WEEKDAY_MAPPING[date.weekday()])
    waiting = (
        db.select(Participant.id)
        .outerjoin(CalendarStatus, db.and_(
            CalendarStatus.walking_bus_id == bus_id, CalendarStatus.date == date,
            CalendarStatus.participant_id == Participant.id))
        .where(Participant.walking_bus_id == bus_id, Participant.station_id == station_id,
               db.func.coalesce(CalendarStatus.status, regular).is_(True),
               CalendarStatus.attendance.is_not(True))
        .exists()
    )
    result = db.session.execute(
        db.update(Station).where(
            Station.id == station_id, Station.walking_bus_id == bus_id,
            Station.last_completed_on.is_distinct_from(date), ~waiting)
        .values(last_completed_on=date).execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def save_participant_status(participant_id, *, attendance=False):
    data = request.get_json(silent=True) or {}
    field = 'attendance' if attendance else 'status'
    if not isinstance(data, dict) or type(data.get(field)) is not bool:
        return jsonify(error="Ungültiger Status"), 400
    try:
        date = datetime.strptime(data['date'], '%Y-%m-%d').date()
    except (ValueError, KeyError, TypeError):
        return jsonify(error="Ungültiges Datum"), 400

    bus_id = get_current_walking_bus_id()
    # Serialize even the first write to an as yet missing calendar entry.
    bus = WalkingBus.query.filter_by(id=bus_id).populate_existing().with_for_update().first_or_404()
    # Read the entry *after* obtaining the bus lock so concurrent first
    # writes see each other's result. Fetch the day's rules in the same trip.
    participant, entry, schedule, override, holiday = (
        db.session.query(Participant, CalendarStatus, WalkingBusSchedule, WalkingBusOverride, SchoolHoliday)
        .select_from(Participant)
        .filter(Participant.id == participant_id, Participant.walking_bus_id == bus_id)
        .outerjoin(CalendarStatus, db.and_(
            CalendarStatus.participant_id == Participant.id,
            CalendarStatus.walking_bus_id == bus_id, CalendarStatus.date == date))
        .outerjoin(WalkingBusSchedule, WalkingBusSchedule.walking_bus_id == bus_id)
        .outerjoin(WalkingBusOverride, db.and_(
            WalkingBusOverride.walking_bus_id == bus_id, WalkingBusOverride.date == date))
        .outerjoin(SchoolHoliday, db.and_(SchoolHoliday.start_date <= date, SchoolHoliday.end_date >= date))
        .order_by(CalendarStatus.id).first_or_404()
    )
    today = get_current_date()
    # Existing notification actions can also be used before a schedule is set.
    active, _, reason = day_status(date, schedule, override, holiday)
    legacy_action = not attendance and 'version' not in data and reason == 'NO_SCHEDULE'
    if date < today or (attendance and date != today) or not (active or legacy_action):
        return jsonify(error="Tag nicht verfügbar"), 409
    if date == today:
        end = getattr(schedule, f"{WEEKDAY_MAPPING[date.weekday()]}_end", None)
        if end and get_current_time().time() >= end:
            return jsonify(error="Fahrt beendet"), 409

    status = entry.status if entry else getattr(participant, WEEKDAY_MAPPING[date.weekday()])
    present = bool(entry and entry.attendance)
    version = entry.revision if entry else 0
    if attendance and not status:
        return jsonify(error="Teilnehmer ist abgemeldet"), 409

    changed = data[field] != (present if attendance else status)
    if changed and data.get('version', version) != version:
        return jsonify(error="Status wurde bereits geändert"), 409
    if changed:
        if not entry:
            entry = CalendarStatus(participant_id=participant_id, date=date, walking_bus_id=bus_id,
                                   status=status, attendance=False, is_manual_override=False)
            db.session.add(entry)
        if attendance:
            entry.attendance = data[field]
        else:
            entry.status = data[field]
            entry.is_manual_override = True
            entry.attendance = False
            if date == today:
                participant.status_today = entry.status
        bus.revision += 1
        entry.revision = bus.revision

    result = dict(success=True, type='change', participant_id=participant_id, date=date.isoformat(),
                  status_today=entry.status if entry else status,
                  attendance=bool(entry and entry.attendance),
                  version=entry.revision if entry else 0, revision=bus.revision)
    if (changed and attendance and entry.attendance and participant.station_id is not None
            and mark_station_complete(bus_id, participant.station_id, date)):
        result['completed_station_id'] = participant.station_id
    db.session.commit()
    if changed:
        publish_change(bus_id, result)
    return jsonify(result)


@bp.route("/api/participation/<int:participant_id>", methods=["PATCH"])
@require_auth
def toggle_participation(participant_id):
    return save_participant_status(participant_id)


@bp.route("/api/participant/<int:participant_id>/weekday-status/<string:weekday>")
@require_auth
def get_participant_weekday_status(participant_id, weekday):
    walking_bus_id = get_current_walking_bus_id()

    participant = Participant.query.filter_by(
        id=participant_id,
        walking_bus_id=walking_bus_id
    ).first_or_404()

    status = getattr(participant, weekday, True)
    return jsonify({"status": status})


@bp.route("/api/attendance/<int:participant_id>", methods=["PATCH"])
@require_auth
def toggle_attendance(participant_id):
    return save_participant_status(participant_id, attendance=True)


@bp.route("/api/participation/<int:participant_id>/status")
@require_auth
def get_participant_current_status(participant_id):
    date = request.args.get('date')
    walking_bus_id = get_current_walking_bus_id()

    target_date = datetime.strptime(date, '%Y-%m-%d').date() if date else get_current_date()
    participant = Participant.query.filter_by(id=participant_id, walking_bus_id=walking_bus_id).first_or_404()
    entry = CalendarStatus.query.filter_by(
        participant_id=participant_id, date=target_date, walking_bus_id=walking_bus_id
    ).order_by(CalendarStatus.id).first()
    return jsonify(status=entry.status if entry else getattr(participant, WEEKDAY_MAPPING[target_date.weekday()]),
                   version=entry.revision if entry else 0)


@bp.route("/api/calendar-status", methods=["POST"])
@require_auth
def update_calendar_status():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or type(data.get('participant_id')) is not int:
        return jsonify(error="Ungültiger Teilnehmer"), 400
    return save_participant_status(data['participant_id'])


@bp.route("/api/calendar-status/<int:participant_id>", methods=["GET"])
@require_auth
def get_calendar_status(participant_id):
    walking_bus_id = get_current_walking_bus_id()

    entries = CalendarStatus.query.filter_by(
        participant_id=participant_id,
        walking_bus_id=walking_bus_id
    ).all()

    return jsonify([{
        'date': entry.date.isoformat(),
        'status': entry.status
    } for entry in entries])


@bp.route("/api/calendar-data/<int:participant_id>", methods=["GET"])
@require_auth
def get_calendar_data(participant_id):
    bus_id = get_current_walking_bus_id()
    person = Participant.query.filter_by(id=participant_id, walking_bus_id=bus_id).first_or_404()
    today = get_current_date()
    start = today - timedelta(days=today.weekday())
    end = start + timedelta(days=27)
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=bus_id).first()
    end_time = getattr(schedule, f"{WEEKDAY_MAPPING[today.weekday()]}_end", None)
    time_passed = end_time is not None and get_current_time().time() >= end_time

    # Load all four weeks in batches. For duplicate legacy rows use the same
    # (lowest) entry ID as the live view and the status update endpoint.
    entries = {e.date: e for e in CalendarStatus.query.filter_by(
        participant_id=participant_id, walking_bus_id=bus_id
    ).filter(CalendarStatus.date.between(start, end)).order_by(CalendarStatus.id.desc())}
    overrides = {o.date: o for o in WalkingBusOverride.query.filter_by(walking_bus_id=bus_id)
                 .filter(WalkingBusOverride.date.between(start, end))}
    holidays, cached = HolidayService.read_period(start, end)

    days = []
    for offset in range(28):
        date = start + timedelta(days=offset)
        weekday = WEEKDAY_MAPPING[date.weekday()]
        entry = entries.get(date)
        holiday = next((h for h in holidays if h.start_date <= date <= h.end_date), None)
        active, reason, kind = day_status(
            date, schedule, overrides.get(date), holiday, finished=date == today and time_passed)
        days.append(dict(
            date=date.isoformat(), weekday=weekday, is_schedule_day=active,
            reason=reason, reason_type=kind, is_past=date < today, is_today=date == today,
            status=entry.status if entry else getattr(person, weekday),
            version=entry.revision if entry else 0
        ))
    days[0]['holidayWarning'] = HolidayService.warning(cached, end, today)
    return jsonify(days)


@bp.route("/api/update-future-entries", methods=["PUT"])
@require_auth
def update_future_entries():
    walking_bus_id = get_current_walking_bus_id()
    bus = WalkingBus.query.filter_by(id=walking_bus_id).populate_existing().with_for_update().first_or_404()
    data = request.get_json()
    participant_id = data['participant_id']
    day = data['day']
    status = data['status']

    # Verify participant belongs to current walking bus
    participant = Participant.query.filter_by(
        id=participant_id,
        walking_bus_id=walking_bus_id
    ).first_or_404()

    if day not in WEEKDAY_MAPPING.values() or type(status) is not bool:
        return jsonify(error="Ungültiger Wochentag oder Status"), 400

    apply_weekdays(bus, participant, {day: status})
    commit_bus_change(walking_bus_id)
    return jsonify({"success": True})


def apply_weekdays(bus, participant, changes):
    """Wochenplan und die nächsten 90 Tage zusammen aktualisieren."""
    walking_bus_id = bus.id
    participant_id = participant.id
    today = get_current_date()
    today_key = WEEKDAY_MAPPING[today.weekday()]
    old_status = getattr(participant, today_key)
    finished = False
    if today_key in changes:
        schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
        end = getattr(schedule, f'{today_key}_end', None)
        finished = end is not None and get_current_time().time() >= end

    for day, status in changes.items():
        setattr(participant, day, status)
    future_dates = [today + timedelta(days=i) for i in range(90)
                    if WEEKDAY_MAPPING[(today.weekday() + i) % 7] in changes]
    entries = {entry.date: entry for entry in CalendarStatus.query.filter_by(
        participant_id=participant_id, walking_bus_id=walking_bus_id
    ).filter(CalendarStatus.date.in_(future_dates)).order_by(CalendarStatus.id.desc())}
    for date in future_dates:
        entry = entries.get(date)
        if entry and (entry.is_manual_override or (date == today and finished)):
            continue
        # Ohne Tagesdatensatz würde der neue Wochenplan die abgeschlossene Fahrt ändern.
        status = old_status if date == today and finished else changes[WEEKDAY_MAPPING[date.weekday()]]
        if not entry:
            entry = CalendarStatus(participant_id=participant_id, walking_bus_id=walking_bus_id,
                                   date=date, is_manual_override=False)
            db.session.add(entry)
        entry.status = status
        entry.revision = bus.revision + 1
        if not status:
            entry.attendance = False
