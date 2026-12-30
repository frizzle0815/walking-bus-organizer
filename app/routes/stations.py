"""Verwaltung der Stationen und Stationsübersicht."""

from datetime import datetime

from flask import current_app, jsonify, render_template, request
from sqlalchemy.orm import selectinload

from .. import WEEKDAY_MAPPING, get_current_date
from ..auth import require_auth
from ..models import CalendarStatus, Participant, Station, db

from ..services.companion_routes import reconcile_routes
from . import bp
from .calendar import check_walking_bus_day
from .common import commit_bus_change, get_current_walking_bus_id, lock_roster, parse_clock, valid_ids


@bp.route("/teilnehmer")
def admin():
    return render_template("admin.html")


def get_stations_data(walking_bus_id):
    """Helper function to get stations with participants"""
    stations = (Station.query.options(selectinload(Station.participants))
               .filter_by(walking_bus_id=walking_bus_id)
               .order_by(Station.position, Station.id)
               .all())

    return [{
        "id": station.id,
        "name": station.name,
        "position": station.position,
        "arrival_time": station.arrival_time.strftime("%H:%M") if station.arrival_time else None,
        "participants": [{
            "id": p.id,
            "name": p.name
        } for p in station.participants]
    } for station in stations]


@bp.route("/api/stations", methods=["GET"])
@require_auth
def get_stations():
    walking_bus_id = get_current_walking_bus_id()
    selected_date = request.args.get('date')
    is_admin = request.args.get('admin', '0') == '1'

    if selected_date:
        target_date = datetime.strptime(selected_date, '%Y-%m-%d').date()
    else:
        target_date = get_current_date()

    stations = ordered_stations(walking_bus_id)
    participants = Participant.query.filter_by(walking_bus_id=walking_bus_id)
    if not is_admin:
        participants = participants.filter(Participant.station_id.isnot(None))
    # Fetch the selected day's statuses once, including participants without a station.
    statuses = {entry.participant_id: entry.status for entry in CalendarStatus.query.filter_by(
        walking_bus_id=walking_bus_id, date=target_date).order_by(CalendarStatus.id.desc())}
    by_station = {}
    for person in participants.order_by(Participant.position, Participant.id):
        status = statuses.get(person.id, getattr(person, WEEKDAY_MAPPING[target_date.weekday()]))
        by_station.setdefault(person.station_id, []).append(create_participant_data(person, status, is_admin))

    result = []
    if is_admin and None in by_station:
        result.append(dict(id='unassigned', name='Nicht zugeordnete Teilnehmer',
                           position=-1, participants=by_station[None]))
    for station in stations:
        result.append({
            "id": station.id,
            "name": station.name,
            "position": station.position,
            "arrival_time": station.arrival_time.strftime("%H:%M") if station.arrival_time else None,
            "participants": by_station.get(station.id, [])
        })
    return jsonify(result)


def create_participant_data(participant, status, is_admin):
    # Base data for both views
    data = {
        "id": participant.id,
        "name": participant.name,
        "status": status
    }

    # Additional data for admin view
    if is_admin:
        data.update({
            "monday": participant.monday,
            "tuesday": participant.tuesday,
            "wednesday": participant.wednesday,
            "thursday": participant.thursday,
            "friday": participant.friday,
            "saturday": participant.saturday,
            "sunday": participant.sunday,
            "position": participant.position
        })

    return data


def ordered_stations(bus_id):
    return Station.query.filter_by(walking_bus_id=bus_id).order_by(Station.position, Station.id).all()


def station_times(stations):
    return [s.arrival_time.strftime('%H:%M') if s.arrival_time else None for s in stations]


def valid_times(times):
    return all(times) and all(a < b for a, b in zip(times, times[1:]))


def station_list_changed(data, stations):
    return (('before' in data and data['before'] != [s.id for s in stations])
            or ('beforeTimes' in data and data['beforeTimes'] != station_times(stations)))


@bp.route("/api/stations", methods=["POST"])
@require_auth
def create_station():
    bus_id = get_current_walking_bus_id()
    data = request.get_json()
    if not isinstance(data, dict):
        return jsonify(error="Ungültige Stationsdaten"), 400
    lock_roster(bus_id)
    stations = ordered_stations(bus_id)
    if station_list_changed(data, stations):
        return jsonify(error="Die Stationen wurden inzwischen geändert."), 409
    position = data.get('position', len(stations))
    if type(position) is not int or not 0 <= position <= len(stations):
        return jsonify(error="Ungültige Position"), 400
    name = data.get('name')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        return jsonify(error="Bitte gib einen Stationsnamen ein."), 400
    station = Station(name=name.strip(), walking_bus_id=bus_id, arrival_time=parse_clock(data.get('arrival_time')))
    stations.insert(position, station)
    if not valid_times([s.arrival_time for s in stations]):
        return jsonify(error="Jede Station benötigt eine spätere Uhrzeit als die vorherige."), 400
    for i, stop in enumerate(stations):
        stop.position = i
    db.session.add(station)
    commit_bus_change(bus_id)
    return jsonify(id=station.id, name=station.name, position=position,
                   arrival_time=station.arrival_time.strftime('%H:%M'), participants=[])


@bp.route("/api/stations/<int:station_id>", methods=["PUT"])
@require_auth
def update_station(station_id):
    bus_id = get_current_walking_bus_id()
    data = request.get_json()
    if not isinstance(data, dict):
        return jsonify(error="Ungültige Stationsdaten"), 400
    lock_roster(bus_id)
    stations = ordered_stations(bus_id)
    if station_list_changed(data, stations):
        return jsonify(error="Die Stationen wurden inzwischen geändert."), 409
    station = next((s for s in stations if s.id == station_id), None)
    if not station:
        return jsonify(error="Station nicht gefunden"), 404
    name = data.get('name', station.name)
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        return jsonify(error="Bitte gib einen Stationsnamen ein."), 400
    if 'arrival_time' in data:
        arrival = parse_clock(data['arrival_time'])
        if not valid_times([arrival if s == station else s.arrival_time for s in stations]):
            return jsonify(error="Jede Station benötigt eine spätere Uhrzeit als die vorherige."), 400
        station.arrival_time = arrival
    station.name = name.strip()
    commit_bus_change(bus_id)
    return jsonify(status='success')


@bp.route("/api/stations/<int:station_id>", methods=["DELETE"])
@require_auth
def delete_station(station_id):
    walking_bus_id = get_current_walking_bus_id()
    lock_roster(walking_bus_id)
    station = Station.query.filter_by(id=station_id, walking_bus_id=walking_bus_id).first_or_404()

    reconcile_routes(walking_bus_id, [s.id for s in ordered_stations(walking_bus_id) if s.id != station_id])
    db.session.delete(station)
    commit_bus_change(walking_bus_id)
    return jsonify({"success": True})


@bp.route("/api/stations/<int:station_id>/stats")
@require_auth
def get_station_stats(station_id):
    try:
        walking_bus_id = get_current_walking_bus_id()
        station = Station.query.filter_by(id=station_id, walking_bus_id=walking_bus_id).first_or_404()
        total = len(station.participants)
        today = get_current_date()

        # Use a different variable name to avoid conflict with function name
        is_active_day = check_walking_bus_day(today)

        active = sum(1 for p in station.participants if p.status_today) if is_active_day else 0

        return jsonify({
            "total": total,
            "active": active
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@bp.route("/api/stations/stats/total")
@require_auth
def get_stations_total_stats():
    try:
        walking_bus_id = get_current_walking_bus_id()
        # Get all stations for current walking bus
        stations = Station.query.filter_by(walking_bus_id=walking_bus_id).all()

        # Sum up all participants across stations
        total = sum(len(station.participants) for station in stations)

        today = get_current_date()
        is_active_day = check_walking_bus_day(today)

        # Sum up active participants across all stations
        active = sum(sum(1 for p in station.participants if p.status_today)
                    for station in stations) if is_active_day else 0

        return jsonify({
            "total": total,
            "active": active
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@bp.route("/api/stations/order", methods=["PUT"])
@require_auth
def update_stations_order():
    bus_id = get_current_walking_bus_id()
    data = request.get_json()
    lock_roster(bus_id)
    stations = ordered_stations(bus_id)
    current = [station.id for station in stations]
    if isinstance(data, list):
        # Older clients send one {id, position} per station, including the hidden template.
        ordered = [item for item in data if isinstance(item, dict) and item.get('id') is not None]
        if any(type(item.get('position')) is not int for item in ordered):
            return jsonify(error="Ungültige Reihenfolge"), 400
        after = [item['id'] for item in sorted(ordered, key=lambda item: item['position'])]
    elif isinstance(data, dict) and valid_ids(data.get('before')):
        if station_list_changed(data, stations):
            return jsonify(error="Stationen wurden inzwischen geändert"), 409
        after = data.get('after')
    else:
        return jsonify(error="Ungültige Reihenfolge"), 400
    if not valid_ids(after) or set(after) != set(current):
        return jsonify(error="Ungültige Stationsliste"), 400
    # Die Zeiten bleiben an der Position, auch wenn Stationen den Platz tauschen.
    times = [s.arrival_time for s in stations]
    if isinstance(data, dict) and 'times' in data:
        # Alte Installationen können fehlende oder doppelte Zeiten gemeinsam korrigieren.
        if (after != current or not isinstance(data['times'], list)
                or len(data['times']) != len(stations)):
            return jsonify(error="Ungültige Stationszeiten"), 400
        times = [parse_clock(value) for value in data['times']]
    if not valid_times(times):
        return jsonify(error="Bitte korrigiere zuerst die Stationszeiten."), 400
    if after != current:
        reconcile_routes(bus_id, after)
    by_id = {s.id: s for s in stations}
    for position, station_id in enumerate(after):
        station = by_id[station_id]
        station.position = position
        station.arrival_time = times[position]
    commit_bus_change(bus_id)
    return jsonify(success=True)
