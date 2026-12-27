"""Begleiterverwaltung, Dienstplan und individuelle Zeitpläne."""

from datetime import datetime, timedelta

from flask import jsonify, render_template, request

from .. import WEEKDAY_MAPPING, get_current_date, get_current_time
from ..auth import require_auth
from ..models import (
    Companion, CompanionCustomSchedule, CompanionSchedule, SchoolHoliday, WalkingBus,
    WalkingBusOverride, WalkingBusSchedule, db,
)
from ..services.cleanup_service import week_start

from . import bp
from .calendar import check_walking_bus_day, day_status
from .common import commit_bus_change, get_current_walking_bus_id, lock_roster, valid_ids


@bp.route("/companions")
def companions():
    return render_template("companions.html")


def companion_plans(bus_id, start, end):
    companions = Companion.query.filter_by(walking_bus_id=bus_id).all()
    custom = {}
    plans = CompanionCustomSchedule.query.filter_by(walking_bus_id=bus_id, is_active=True)
    for plan in plans.order_by(CompanionCustomSchedule.created_at.desc(), CompanionCustomSchedule.id.desc()):
        custom.setdefault(plan.companion_id, []).append(plan)
    entries = CompanionSchedule.query.filter_by(walking_bus_id=bus_id).filter(
        CompanionSchedule.date.between(start, end))
    return companions, custom, {(a.date, a.companion_id): a for a in entries}


def regular_ids(date, companions, custom):
    """Regelbesetzung vor Anwendung der Ausnahmen für diesen Tag."""
    weekday = WEEKDAY_MAPPING[date.weekday()]
    return {p.id for p in companions
            if (getattr(p, weekday) and not p.is_substitute)
            or any(plan.is_date_scheduled(date) for plan in custom.get(p.id, ()))}


def scheduled_companions(date, companions, custom, assignments, planned=None):
    if planned is None:
        planned = regular_ids(date, companions, custom)
    scheduled = []
    for person in companions:
        assignment = assignments.get((date, person.id))
        include = assignment.is_scheduled if assignment else person.id in planned
        if include:
            scheduled.append(dict(id=person.id, name=person.name, is_substitute=person.is_substitute,
                                  is_cover=person.id not in planned,
                                  is_manual=bool(assignment and assignment.is_manual_override)))
    return scheduled


def companion_data(person):
    return dict(id=person.id, name=person.name, position=person.position,
                is_substitute=person.is_substitute,
                **{day: getattr(person, day) for day in WEEKDAY_MAPPING.values()})


def companion_profile(person, plans, today):
    return dict(companion_data(person), customSchedules=[
        dict(id=p.id, weekday=p.weekday, interval_weeks=p.interval_weeks, pattern_type=p.pattern_type,
             start_date=p.start_date.isoformat(), end_date=p.end_date.isoformat() if p.end_date else None)
        for p in plans if p.end_date is None or p.end_date >= today
    ])


def parse_rule(rule, today):
    weekday, interval = rule.get('weekday'), rule.get('interval_weeks')
    if type(weekday) is not int or weekday not in WEEKDAY_MAPPING:
        raise ValueError
    if type(interval) is not int or not 1 <= interval <= 12:
        raise ValueError
    start = datetime.strptime(rule.get('start_date'), '%Y-%m-%d').date()
    end = datetime.strptime(rule['end_date'], '%Y-%m-%d').date() if rule.get('end_date') else None
    if end and (end < today or end < start or (end - start).days < (weekday - start.weekday()) % 7):
        raise ValueError
    return dict(weekday=weekday, interval_weeks=interval, start_date=start, end_date=end,
                pattern_type={1: 'weekly', 2: 'biweekly'}.get(interval, 'custom'))


def save_companion(bus_id, person, data):
    """Stammdaten und Regeln gemeinsam speichern. Ältere Clients senden nur einzelne Felder."""
    if not isinstance(data, dict):
        return jsonify(error='Ungültige Eingabe.'), 400
    name = data.get('name', person.name)
    fields = [*WEEKDAY_MAPPING.values(), 'is_substitute']
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        return jsonify(error="Bitte einen Namen mit höchstens 100 Zeichen eingeben."), 400
    if any(type(data[field]) is not bool for field in fields if field in data):
        return jsonify(error="Ungültige Wochentage."), 400

    if 'customSchedules' in data:
        today = get_current_date()
        existing = []
        if person.id:
            existing = CompanionCustomSchedule.query.filter_by(
                walking_bus_id=bus_id, companion_id=person.id, is_active=True
            ).order_by(CompanionCustomSchedule.created_at.desc(), CompanionCustomSchedule.id.desc()).all()
            if data.get('previous') != companion_profile(person, existing, today):
                return jsonify(error="Der Begleiter wurde inzwischen geändert. Bitte erneut öffnen."), 409

        # Abgelaufene Regeln bleiben bis zur wöchentlichen Bereinigung sichtbar.
        current = {p.id: p for p in existing if not p.end_date or p.end_date >= today}
        rules = data['customSchedules']
        if not isinstance(rules, list) or not all(isinstance(r, dict) for r in rules):
            return jsonify(error="Ungültiger Dienstplan."), 400
        if data.get('is_substitute') and (rules or any(data.get(k) for k in WEEKDAY_MAPPING.values())):
            return jsonify(error="Springer haben keine festen Dienste."), 400
        try:
            parsed = [(rule.get('id'), parse_rule(rule, today)) for rule in rules]
            ids = [key for key, _ in parsed if key is not None]
            if not valid_ids(ids) or not set(ids) <= current.keys():
                raise ValueError
        except (ValueError, TypeError):
            return jsonify(error="Bitte Wochentag, Zeitraum und Rhythmus prüfen."), 400

        for key, values in parsed:
            if key is None:
                db.session.add(CompanionCustomSchedule(walking_bus_id=bus_id, companion=person, **values))
            else:
                plan = current.pop(key)
                for field, value in values.items():
                    setattr(plan, field, value)
        for removed in current.values():
            db.session.delete(removed)

    person.name = name.strip()
    for field in fields:
        if field in data:
            setattr(person, field, data[field])
    db.session.add(person)
    commit_bus_change(bus_id)
    return jsonify(companion_data(person))


@bp.route("/api/companions", methods=["POST"])
@require_auth
def create_companion():
    bus_id = get_current_walking_bus_id()
    lock_roster(bus_id)
    data = request.get_json()
    if not isinstance(data, dict):
        return jsonify(error='Ungültige Eingabe.'), 400
    last = db.session.query(db.func.max(Companion.position)).filter_by(walking_bus_id=bus_id).scalar() or 0
    person = Companion(walking_bus_id=bus_id, name='Neuer Begleiter', position=data.get('position', last + 1))
    return save_companion(bus_id, person, data)


@bp.route("/api/companions/<int:companion_id>", methods=["PUT"])
@require_auth
def update_companion(companion_id):
    bus_id = get_current_walking_bus_id()
    lock_roster(bus_id)
    person = Companion.query.filter_by(id=companion_id, walking_bus_id=bus_id).first()
    if not person:
        return jsonify(error="Begleiter nicht gefunden"), 404
    return save_companion(bus_id, person, request.get_json())


@bp.route("/api/companions/<int:companion_id>", methods=["DELETE"])
@require_auth
def delete_companion(companion_id):
    """Delete a companion"""
    walking_bus_id = get_current_walking_bus_id()
    lock_roster(walking_bus_id)
    companion = Companion.query.filter_by(id=companion_id, walking_bus_id=walking_bus_id).first()

    if not companion:
        return jsonify({"error": "Begleiter nicht gefunden"}), 404

    # Delete associated schedules
    CompanionSchedule.query.filter_by(companion_id=companion_id).delete()
    CompanionCustomSchedule.query.filter_by(companion_id=companion_id).delete()

    db.session.delete(companion)
    commit_bus_change(walking_bus_id)

    return jsonify({"success": True})


@bp.route("/api/companions/schedule/<int:year>/<int:month>")
@require_auth
def get_companion_schedule(year, month):
    """Get companion schedule for specified month"""
    from datetime import date, timedelta

    walking_bus_id = get_current_walking_bus_id()

    # Calculate start and end date for the entire month
    start_date = date(year, month, 1)  # month is 1-indexed from frontend

    # Calculate end date (end of month)
    if month == 12:
        end_date = date(year + 1, 1, 1)
    else:
        end_date = date(year, month + 1, 1)

    # Get schedule and walking bus schedule
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
    if not schedule:
        return jsonify({"error": "Keine Walking Bus Planung gefunden"}), 404

    companions = Companion.query.filter_by(walking_bus_id=walking_bus_id).all()

    # Generate schedule data for the entire month
    schedule_data = []
    current_date = start_date

    while current_date < end_date:
        # Check if walking bus is active on this day
        is_active = check_walking_bus_day(current_date, walking_bus_id=walking_bus_id)

        if is_active:
            weekday = current_date.weekday()
            weekday_attr = WEEKDAY_MAPPING[weekday]

            # Get companions scheduled for this weekday
            scheduled_companions = []
            for companion in companions:
                # Check if companion is normally scheduled for this day
                # Springer are not automatically scheduled - only manually
                is_normally_scheduled = getattr(companion, weekday_attr, False) and not companion.is_substitute

                # Check for manual overrides
                schedule_entry = CompanionSchedule.query.filter_by(
                    companion_id=companion.id,
                    date=current_date
                ).first()

                is_scheduled = is_normally_scheduled
                is_manual = False

                if schedule_entry:
                    is_scheduled = schedule_entry.is_scheduled
                    is_manual = schedule_entry.is_manual_override

                if is_scheduled:
                    scheduled_companions.append({
                        'id': companion.id,
                        'name': companion.name,
                        'is_substitute': companion.is_substitute,
                        'is_manual': is_manual
                    })

            schedule_data.append({
                'date': current_date.isoformat(),
                'weekday': current_date.strftime('%A'),
                'companions': scheduled_companions
            })

        current_date += timedelta(days=1)

    return jsonify(schedule_data)


def companion_schedule_days(bus_id, start, weeks):
    """Read the entire interval in batches, including exceptional bus days."""
    end = start + timedelta(days=7 * weeks - 1)
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=bus_id).first()
    companions, custom, assignments = companion_plans(bus_id, start, end)
    overrides = {o.date: o for o in WalkingBusOverride.query.filter_by(walking_bus_id=bus_id)
                 .filter(WalkingBusOverride.date.between(start, end))}
    holidays = SchoolHoliday.query.filter(SchoolHoliday.start_date <= end,
                                          SchoolHoliday.end_date >= start).all()
    days = []
    for offset in range(7 * weeks):
        date = start + timedelta(days=offset)
        holiday = next((h for h in holidays if h.start_date <= date <= h.end_date), None)
        active, reason, kind = day_status(date, schedule, overrides.get(date), holiday)
        reason = {'NO_SCHEDULE': 'Keine Planung', 'INACTIVE_WEEKDAY': 'Kein Bus',
                  'WEEKEND': 'Wochenende'}.get(kind, reason)
        planned = regular_ids(date, companions, custom) if active else set()
        days.append(dict(
            date=date.isoformat(), weekday=date.strftime('%A'), isActive=active, reasonType=kind,
            reasonInfo=None if active else dict(reason=reason, reasonType=kind),
            plannedIds=sorted(planned),
            companions=scheduled_companions(date, companions, custom, assignments, planned) if active else []
        ))
    return days, schedule, companions, custom


@bp.route("/api/companions/roster")
@require_auth
def get_companion_roster():
    bus_id = get_current_walking_bus_id()
    today = get_current_date()
    start = week_start(today)
    try:
        weeks = int(request.args.get('weeks', 4))
        if 'start' in request.args:
            start = datetime.strptime(request.args['start'], '%Y-%m-%d').date()
        if not 1 <= weeks <= 12 or start.weekday() != 0:
            raise ValueError
        next_start = start + timedelta(weeks=weeks)
    except (ValueError, OverflowError):
        return jsonify(error="Bitte einen Montag und 1 bis 12 Wochen pro Abruf angeben."), 400

    days, schedule, companions, custom = companion_schedule_days(bus_id, start, weeks)
    result = dict(days=days, nextStart=next_start.isoformat(), today=today.isoformat())
    if 'start' not in request.args:
        # Only the initial page needs the settings and management cards.
        result.update(
            activeWeekdays=[name for name in WEEKDAY_MAPPING.values() if getattr(schedule, name, False)],
            minCompanions=db.session.get(WalkingBus, bus_id).min_companions or 0,
            companions=[companion_profile(c, custom.get(c.id, ()), today) for c in companions]
        )
    return jsonify(result)


@bp.route("/api/companions/roster/<date_str>", methods=["PUT"])
@require_auth
def save_roster_day(date_str):
    """Alle Änderungen eines Tages atomar als Abweichungen vom Regelplan speichern."""
    bus_id = get_current_walking_bus_id()
    data = request.get_json()
    try:
        date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify(error="Ungültiges Datum."), 400
    keys = ('ids', 'previousIds', 'plannedIds')
    if not isinstance(data, dict) or not all(valid_ids(data.get(k)) for k in keys):
        return jsonify(error="Ungültige Auswahl."), 400
    selected, previous, expected = (set(data[k]) for k in keys)
    lock_roster(bus_id)
    if date < get_current_date() or not check_walking_bus_day(date, walking_bus_id=bus_id):
        return jsonify(error="Dieser Tag kann nicht mehr geändert werden."), 409

    people, custom, assignments = companion_plans(bus_id, date, date)
    planned = regular_ids(date, people, custom)
    actual = scheduled_companions(date, people, custom, assignments, planned)
    if expected != planned or previous != {p['id'] for p in actual}:
        return jsonify(error="Die Einteilung wurde inzwischen geändert. Bitte erneut öffnen."), 409
    if not selected <= {p.id for p in people}:
        return jsonify(error="Unbekannter Begleiter."), 400

    for person in people:
        entry = assignments.get((date, person.id))
        included = person.id in selected
        if included == (person.id in planned):
            if entry:
                db.session.delete(entry)
        else:
            if not entry:
                entry = CompanionSchedule(walking_bus_id=bus_id, companion_id=person.id, date=date)
                db.session.add(entry)
            entry.is_scheduled = included
            entry.is_manual_override = True
    commit_bus_change(bus_id)
    return jsonify(success=True)


@bp.route("/api/companions/schedule", methods=["POST"])
@require_auth
def update_companion_schedule():
    """Add or remove companion from a specific date"""
    from datetime import datetime

    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()

    companion_id = data.get('companion_id')
    date_str = data.get('date')
    action = data.get('action')  # 'add' or 'remove'

    if not all([companion_id, date_str, action]):
        return jsonify({"error": "Fehlende Parameter"}), 400

    try:
        schedule_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({"error": "Ungültiges Datum"}), 400

    if schedule_date < get_current_date():
        return jsonify(error="Vergangene Tage können nicht mehr geändert werden"), 409

    lock_roster(walking_bus_id)
    # Check if companion exists and belongs to current walking bus
    companion = Companion.query.filter_by(id=companion_id, walking_bus_id=walking_bus_id).first()
    if not companion:
        return jsonify({"error": "Begleiter nicht gefunden"}), 404

    # Find or create schedule entry
    schedule_entry = CompanionSchedule.query.filter_by(
        companion_id=companion_id,
        date=schedule_date
    ).first()

    if action == 'add':
        if schedule_entry:
            schedule_entry.is_scheduled = True
            schedule_entry.is_manual_override = True
        else:
            schedule_entry = CompanionSchedule(
                walking_bus_id=walking_bus_id,
                companion_id=companion_id,
                date=schedule_date,
                is_scheduled=True,
                is_manual_override=True
            )
            db.session.add(schedule_entry)

    elif action == 'remove':
        if schedule_entry:
            schedule_entry.is_scheduled = False
            schedule_entry.is_manual_override = True
        else:
            schedule_entry = CompanionSchedule(
                walking_bus_id=walking_bus_id,
                companion_id=companion_id,
                date=schedule_date,
                is_scheduled=False,
                is_manual_override=True
            )
            db.session.add(schedule_entry)

    else:
        return jsonify({"error": "Ungültige Aktion"}), 400

    commit_bus_change(walking_bus_id)

    return jsonify({"success": True})


@bp.route("/api/companions/for-date/<date_str>")
@require_auth
def get_companions_for_date(date_str):
    """Get companions scheduled for a specific date"""
    from datetime import datetime

    walking_bus_id = get_current_walking_bus_id()

    try:
        target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({"error": "Ungültiges Datum"}), 400

    # Get weekday (Monday = 0, Sunday = 6)
    weekday = target_date.weekday()
    weekday_mapping = {
        0: 'monday', 1: 'tuesday', 2: 'wednesday', 3: 'thursday',
        4: 'friday', 5: 'saturday', 6: 'sunday'
    }
    weekday_attr = weekday_mapping[weekday]

    # Get all companions for this walking bus
    companions = Companion.query.filter_by(walking_bus_id=walking_bus_id).all()

    scheduled_companions = []

    for companion in companions:
        # Check if companion is normally scheduled for this day
        # Springer are not automatically scheduled - only manually
        is_normally_scheduled = getattr(companion, weekday_attr, False) and not companion.is_substitute

        # Check custom schedules
        custom_schedules = CompanionCustomSchedule.query.filter_by(
            companion_id=companion.id,
            walking_bus_id=walking_bus_id,
            is_active=True
        ).all()

        for custom_schedule in custom_schedules:
            if custom_schedule.is_date_scheduled(target_date):
                is_normally_scheduled = True
                break

        # Check for manual overrides
        schedule_entry = CompanionSchedule.query.filter_by(
            companion_id=companion.id,
            date=target_date
        ).first()

        is_scheduled = is_normally_scheduled
        is_manual = False

        if schedule_entry:
            is_scheduled = schedule_entry.is_scheduled
            is_manual = schedule_entry.is_manual_override

        if is_scheduled:
            scheduled_companions.append({
                'id': companion.id,
                'name': companion.name,
                'is_substitute': companion.is_substitute,
                'is_manual': is_manual
            })

    return jsonify({
        'date': date_str,
        'weekday': target_date.strftime('%A'),
        'companions': scheduled_companions
    })


@bp.route("/api/companions/<int:companion_id>/custom-schedules", methods=["GET"])
@require_auth
def get_companion_custom_schedules(companion_id):
    """Get current and future schedules for the management view."""
    walking_bus_id = get_current_walking_bus_id()

    # Verify companion belongs to this walking bus
    companion = Companion.query.filter_by(id=companion_id, walking_bus_id=walking_bus_id).first()
    if not companion:
        return jsonify({"error": "Begleiter nicht gefunden"}), 404

    custom_schedules = CompanionCustomSchedule.query.filter_by(
        companion_id=companion_id,
        walking_bus_id=walking_bus_id,
        is_active=True
    ).filter(db.or_(CompanionCustomSchedule.end_date.is_(None),
                    CompanionCustomSchedule.end_date >= get_current_date())
    ).order_by(CompanionCustomSchedule.created_at.desc()).all()

    return jsonify([{
        'id': cs.id,
        'pattern_type': cs.pattern_type,
        'weekday': cs.weekday,
        'interval_weeks': cs.interval_weeks,
        'start_date': cs.start_date.isoformat(),
        'end_date': cs.end_date.isoformat() if cs.end_date else None,
        'is_active': cs.is_active,
        'created_at': cs.created_at.isoformat(),
        'updated_at': cs.updated_at.isoformat()
    } for cs in custom_schedules])


@bp.route("/api/companions/<int:companion_id>/custom-schedules", methods=["POST"])
@require_auth
def create_companion_custom_schedule(companion_id):
    """Create a new custom schedule for a companion"""
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()

    # Verify companion belongs to this walking bus
    companion = Companion.query.filter_by(id=companion_id, walking_bus_id=walking_bus_id).first()
    if not companion:
        return jsonify({"error": "Begleiter nicht gefunden"}), 404

    # Validate required fields
    required_fields = ['pattern_type', 'weekday', 'start_date']
    for field in required_fields:
        if field not in data:
            return jsonify({"error": f"Feld '{field}' fehlt"}), 400

    try:
        start_date = datetime.strptime(data['start_date'], '%Y-%m-%d').date()
        end_date = None
        if data.get('end_date'):
            end_date = datetime.strptime(data['end_date'], '%Y-%m-%d').date()
            if end_date <= start_date:
                return jsonify({"error": "Enddatum muss nach Startdatum liegen"}), 400
    except ValueError:
        return jsonify({"error": "Ungültiges Datumsformat"}), 400

    if end_date and end_date < get_current_date():
        return jsonify(error="Der Dienstplan ist bereits abgelaufen"), 409

    # Validate pattern_type
    valid_patterns = ['weekly', 'biweekly', 'custom']
    if data['pattern_type'] not in valid_patterns:
        return jsonify({"error": f"Ungültiger Pattern-Typ. Erlaubt: {valid_patterns}"}), 400

    # Validate weekday (0=Monday, 6=Sunday)
    if not (0 <= data['weekday'] <= 6):
        return jsonify({"error": "Wochentag muss zwischen 0 (Montag) und 6 (Sonntag) liegen"}), 400

    custom_schedule = CompanionCustomSchedule(
        companion_id=companion_id,
        walking_bus_id=walking_bus_id,
        pattern_type=data['pattern_type'],
        weekday=data['weekday'],
        interval_weeks=data.get('interval_weeks', 1),
        start_date=start_date,
        end_date=end_date
    )

    db.session.add(custom_schedule)
    commit_bus_change(walking_bus_id)

    return jsonify({
        'id': custom_schedule.id,
        'pattern_type': custom_schedule.pattern_type,
        'weekday': custom_schedule.weekday,
        'interval_weeks': custom_schedule.interval_weeks,
        'start_date': custom_schedule.start_date.isoformat(),
        'end_date': custom_schedule.end_date.isoformat() if custom_schedule.end_date else None,
        'is_active': custom_schedule.is_active,
        'created_at': custom_schedule.created_at.isoformat(),
        'updated_at': custom_schedule.updated_at.isoformat()
    })


@bp.route("/api/companions/<int:companion_id>/custom-schedules/<int:schedule_id>", methods=["PUT"])
@require_auth
def update_companion_custom_schedule(companion_id, schedule_id):
    """Update a custom schedule"""
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()

    # Verify companion and schedule belong to this walking bus
    custom_schedule = CompanionCustomSchedule.query.filter_by(
        id=schedule_id,
        companion_id=companion_id,
        walking_bus_id=walking_bus_id
    ).first()

    if not custom_schedule:
        return jsonify({"error": "Individueller Zeitplan nicht gefunden"}), 404

    # Update fields if provided
    if 'pattern_type' in data:
        if data['pattern_type'] not in ['weekly', 'biweekly', 'custom']:
            return jsonify({"error": "Ungültiger Pattern-Typ"}), 400
        custom_schedule.pattern_type = data['pattern_type']

    if 'weekday' in data:
        if not (0 <= data['weekday'] <= 6):
            return jsonify({"error": "Ungültiger Wochentag"}), 400
        custom_schedule.weekday = data['weekday']

    if 'interval_weeks' in data:
        custom_schedule.interval_weeks = data['interval_weeks']

    if 'start_date' in data:
        try:
            start_date = datetime.strptime(data['start_date'], '%Y-%m-%d').date()
            custom_schedule.start_date = start_date
        except ValueError:
            return jsonify({"error": "Ungültiges Startdatum"}), 400

    if 'end_date' in data:
        if data['end_date']:
            try:
                end_date = datetime.strptime(data['end_date'], '%Y-%m-%d').date()
                if end_date <= custom_schedule.start_date:
                    return jsonify({"error": "Enddatum muss nach Startdatum liegen"}), 400
                custom_schedule.end_date = end_date
            except ValueError:
                return jsonify({"error": "Ungültiges Enddatum"}), 400
        else:
            custom_schedule.end_date = None

    if 'is_active' in data:
        custom_schedule.is_active = bool(data['is_active'])

    if custom_schedule.end_date and custom_schedule.end_date < get_current_date():
        return jsonify(error="Der Dienstplan ist bereits abgelaufen"), 409

    custom_schedule.updated_at = get_current_time()
    commit_bus_change(walking_bus_id)

    return jsonify({
        'id': custom_schedule.id,
        'pattern_type': custom_schedule.pattern_type,
        'weekday': custom_schedule.weekday,
        'interval_weeks': custom_schedule.interval_weeks,
        'start_date': custom_schedule.start_date.isoformat(),
        'end_date': custom_schedule.end_date.isoformat() if custom_schedule.end_date else None,
        'is_active': custom_schedule.is_active,
        'created_at': custom_schedule.created_at.isoformat(),
        'updated_at': custom_schedule.updated_at.isoformat()
    })


@bp.route("/api/companions/<int:companion_id>/custom-schedules/<int:schedule_id>", methods=["DELETE"])
@require_auth
def delete_companion_custom_schedule(companion_id, schedule_id):
    """Delete a custom schedule"""
    walking_bus_id = get_current_walking_bus_id()

    custom_schedule = CompanionCustomSchedule.query.filter_by(
        id=schedule_id,
        companion_id=companion_id,
        walking_bus_id=walking_bus_id
    ).first()

    if not custom_schedule:
        return jsonify({"error": "Individueller Zeitplan nicht gefunden"}), 404

    db.session.delete(custom_schedule)
    commit_bus_change(walking_bus_id)

    return jsonify({"success": True})


@bp.route("/api/walking-bus-settings", methods=["POST"])
@require_auth
def update_walking_bus_settings():
    """Update Walking Bus settings like min_companions"""
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()

    walking_bus = WalkingBus.query.filter_by(id=walking_bus_id).first()
    if not walking_bus:
        return jsonify({"error": "Walking Bus nicht gefunden"}), 404

    if 'min_companions' in data:
        min_companions = data['min_companions']
        if not isinstance(min_companions, int) or min_companions < 0 or min_companions > 5:
            return jsonify({"error": "min_companions muss zwischen 0 und 5 liegen"}), 400
        walking_bus.min_companions = min_companions

    commit_bus_change(walking_bus_id)

    return jsonify({"success": True})
