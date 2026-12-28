"""Betriebstage, Monatskalender, Ausnahmen und Notizen."""

from datetime import datetime, timedelta

from flask import jsonify, make_response, render_template, request

from .. import TIMEZONE, WEEKDAY_MAPPING, get_current_date
from ..auth import require_auth
from ..models import DailyNote, SchoolHoliday, WalkingBusOverride, WalkingBusSchedule, db
from ..services.holiday_service import HolidayService

from . import bp
from .common import commit_bus_change, get_current_walking_bus_id, lock_roster


@bp.route("/calendar")
def calendar_view():
    today = get_current_date()
    response = make_response(render_template("calendar.html", today=today.isoformat()))
    midnight = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=TIMEZONE)
    response.headers['X-WB-Expires'] = str(int(midnight.timestamp() * 1000))
    return response


def check_walking_bus_day_base(date, include_reason=False, walking_bus_id=None):
    """
    Helper function to determine base Walking Bus status (without overrides)
    """
    if walking_bus_id is None:
        walking_bus_id = get_current_walking_bus_id()

    # Check for school holidays
    holiday = SchoolHoliday.query\
        .filter(SchoolHoliday.start_date <= date)\
        .filter(SchoolHoliday.end_date >= date)\
        .first()

    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=walking_bus_id).first()
    return base_day_status(date, schedule, holiday, include_reason)


def day_status(date, schedule, override, holiday, *, finished=False):
    if override:
        status = override.is_active, override.reason, 'MANUAL_OVERRIDE'
    else:
        status = base_day_status(date, schedule, holiday, True)
    # Nur eine tatsächlich angesetzte Fahrt kann beendet sein.
    if finished and status[0]:
        return False, 'Der Walking Bus hat heute bereits stattgefunden.', 'TIME_PASSED'
    return status


def base_day_status(date, schedule, holiday, include_reason):
    if holiday:
        short_reason = holiday.name
        full_reason = f"Es sind {holiday.name}."
        return (False, {"short_reason": short_reason, "full_reason": full_reason}, "HOLIDAY") if include_reason else False

    if not schedule:
        return (False, "Achtung: Keine Planung angelegt!", "NO_SCHEDULE") if include_reason else False

    # Check weekday schedule
    weekday = date.weekday()
    weekday_names = ['Montags', 'Dienstags', 'Mittwochs', 'Donnerstags', 'Freitags', 'Samstags', 'Sonntags']
    if not getattr(schedule, WEEKDAY_MAPPING[weekday], False):
        if weekday < 5:
            return (False, f"{weekday_names[weekday]} findet kein Walking Bus statt.", "INACTIVE_WEEKDAY") if include_reason else False
        else:
            return (False, "Am Wochenende findet kein Walking Bus statt.", "WEEKEND") if include_reason else False

    # Base case: Walking Bus is active
    return (True, "Active", "ACTIVE") if include_reason else True


def check_walking_bus_day(date, include_reason=False, walking_bus_id=None):
    """
    Central function to determine if Walking Bus operates on a given date
    Args:
        date: The date to check
        include_reason: If True, returns tuple (is_active, reason, reason_type), otherwise just boolean
        walking_bus_id: ID of the walking bus to check. If None, gets current from session.
    Returns:
        bool or (bool, str, str) depending on include_reason parameter
    """
    if walking_bus_id is None:
        walking_bus_id = get_current_walking_bus_id()

    # Check for manual override first
    override = WalkingBusOverride.query.filter_by(
        date=date,
        walking_bus_id=walking_bus_id
    ).first()
    if override:
        return (override.is_active,
                override.reason,
                "MANUAL_OVERRIDE") if include_reason else override.is_active

    return check_walking_bus_day_base(date, include_reason, walking_bus_id)


def calendar_status(base, override):
    """Use the same short labels when loading and editing a calendar day."""
    active, reason, kind = base
    if kind == 'HOLIDAY':
        reason = reason['short_reason']
    else:
        reason = {'NO_SCHEDULE': 'Keine Planung', 'INACTIVE_WEEKDAY': 'Kein Bus',
                  'WEEKEND': 'Wochenende', 'ACTIVE': ''}.get(kind, reason)

    if override:
        return dict(is_active=override.is_active, reason=override.reason,
                    reason_type='MANUAL_OVERRIDE', original_reason=reason)
    return dict(is_active=active, reason=reason, reason_type=kind, original_reason=None)


def calendar_days(bus_id, start, end):
    """Kalender und Dienstplan lesen denselben Zeitraum bis exklusiv end."""
    schedule = WalkingBusSchedule.query.filter_by(walking_bus_id=bus_id).first()
    holidays = SchoolHoliday.query.filter(SchoolHoliday.start_date < end,
                                          SchoolHoliday.end_date >= start).all()
    overrides = {o.date: o for o in WalkingBusOverride.query.filter_by(walking_bus_id=bus_id)
                 .filter(WalkingBusOverride.date >= start, WalkingBusOverride.date < end)}
    notes = {n.date: n.note for n in DailyNote.query.filter_by(walking_bus_id=bus_id)
             .filter(DailyNote.date >= start, DailyNote.date < end)}

    days = []
    for offset in range((end - start).days):
        date = start + timedelta(days=offset)
        holiday = next((h for h in holidays if h.start_date <= date <= h.end_date), None)
        base = base_day_status(date, schedule, holiday, True)
        days.append(dict(date=date, note=notes.get(date),
                         **calendar_status(base, overrides.get(date))))
    return days, schedule


@bp.route('/api/calendar/months/<int:year>/<int:month>/<int:count>')
@require_auth
def get_calendar_months(year, month, count):
    # The browser uses zero-based months. Stop at the first day after the requested range.
    if not 0 <= month < 12 or not 1 <= count <= 12:
        return jsonify(error="Ungültiger Kalenderzeitraum"), 400
    try:
        start = datetime(year, month + 1, 1).date()
        years, next_month = divmod(month + count, 12)
        end = datetime(year + years, next_month + 1, 1).date()
    except (ValueError, OverflowError):
        return jsonify(error="Ungültiger Kalenderzeitraum"), 400

    bus_id = get_current_walking_bus_id()
    days, _ = calendar_days(bus_id, start, end)
    for day in days:
        day['date'] = day['date'].isoformat()
    response = jsonify(days)
    if count == 1:
        # Einzelne Folgemonate können außerhalb des letzten Ferienabrufs liegen.
        cached = db.session.query(db.func.max(SchoolHoliday.last_update)).scalar()
        if not cached or end - timedelta(days=1) > HolidayService.coverage_end(cached):
            response.headers['X-Holiday-Coverage'] = 'unknown'
    return response


@bp.route("/api/walking-bus-override", methods=["POST"])
@require_auth
def toggle_walking_bus_override():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    date = datetime.strptime(data['date'], '%Y-%m-%d').date()
    if date < get_current_date():
        return jsonify(error="Vergangene Tage können nicht mehr geändert werden"), 409
    lock_roster(walking_bus_id)
    base = check_walking_bus_day_base(date, include_reason=True, walking_bus_id=walking_bus_id)
    override = WalkingBusOverride.query.filter_by(date=date, walking_bus_id=walking_bus_id).first()
    # Eine zweite Absage aus einer älteren Ansicht darf die erste nicht zurücknehmen.
    if 'previous' in data and data['previous'] != calendar_status(base, override):
        return jsonify(error="Der Fahrplan wurde inzwischen geändert. Bitte neu laden."), 409
    if override:
        db.session.delete(override)
        override = None
    else:
        reason = data.get('reason')
        if not isinstance(reason, str) or not reason.strip():
            return jsonify({"error": "Begründung angeben"}), 400
        override = WalkingBusOverride(date=date, is_active=not base[0], reason=reason.strip(),
                                      walking_bus_id=walking_bus_id)
        db.session.add(override)

    result = calendar_status(base, override)
    commit_bus_change(walking_bus_id)
    return jsonify(result)


@bp.route("/api/daily-note", methods=["POST"])
@require_auth
def update_daily_note():
    walking_bus_id = get_current_walking_bus_id()
    data = request.get_json()
    date = datetime.strptime(data['date'], '%Y-%m-%d').date()
    if date < get_current_date():
        return jsonify(error="Vergangene Tage können nicht mehr geändert werden"), 409
    note = data.get('note', '').strip()

    lock_roster(walking_bus_id)
    daily_note = DailyNote.query.filter_by(
        date=date,
        walking_bus_id=walking_bus_id
    ).first()

    if 'previous' in data and data['previous'] != (daily_note.note if daily_note else None):
        return jsonify(error="Die Notiz wurde inzwischen geändert. Bitte neu laden."), 409
    if note:
        if daily_note:
            daily_note.note = note
        else:
            daily_note = DailyNote(
                date=date,
                note=note,
                walking_bus_id=walking_bus_id
            )
            db.session.add(daily_note)
    else:
        if daily_note:
            db.session.delete(daily_note)

    commit_bus_change(walking_bus_id)

    return jsonify({
        "date": date.isoformat(),
        "note": note if note else None
    })
